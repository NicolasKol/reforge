"""
ambiguity_v3.py - why does a join v0.3 run leave records AMBIGUOUS?  Read-only on the run; no rule is changed.

    python -m bench.harness.align.ambiguity_v3 --project godot --release 4.7.2 --config P_editor
           --inputs <align dir> --out <dir> [--sample 60 --seed 20261204]

Part 1 (all AMBIGUOUS records, from alignment_pairs + replica_groups): the best candidate group and every
near-tie group (in the D4-D6 selection, overlap within epsilon of the best) are compared:
  same_span        same first and last origin (file, line): the same source text, kept apart only because the
                   groups' context_hash (hash of the normalised preprocessed function text) differs
  same_file        same file, different span (another definition in the same file sharing the line evidence)
  other_file       a definition in another file
A record is classed by its near ties: all same_span -> A; else any other_file -> C; else B.
Cross-tabs: template record (PDB name has '<'), folded record, lambda candidate, number of distinct texts.
Part 2 (sample of class A): the two TUs are preprocessed again (/P, the build's exact command, into scratch),
their tu_hash is checked against the run's, and the two function texts are diffed token by token; differing
tokens are classed (string literal with a path, number, identifier, other).
"""
from __future__ import annotations

import argparse
import collections
import difflib
import gzip
import json
import random
import re
import subprocess
import tempfile
from pathlib import Path

EPS = 0.02
TOK = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[A-Za-z_]\w*|\d[\w.]*|\S')


def tok_class(t):
    if t.startswith('"'):
        return "string_with_path" if ("\\" in t or "/" in t) and re.search(r"\.(h|hpp|inc|cpp|c)\b", t, re.I) else "string_other"
    if t[0].isdigit():
        return "number"
    if re.match(r"[A-Za-z_]", t):
        return "identifier"
    return "punct"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="godot")
    ap.add_argument("--release", default="4.7.2")
    ap.add_argument("--config", default="P_editor")
    ap.add_argument("--inputs", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--sample", type=int, default=60)
    ap.add_argument("--seed", type=int, default=20261204)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    doc = json.load(gzip.open(a.inputs / "join_v3" / "alignment_pairs.json.gz", "rt", encoding="utf-8"))
    amb = [p for p in doc["pairs"] if p["verdict"] == "AMBIGUOUS"]
    n_targets = len(doc["pairs"])
    origin_tot = collections.Counter(p["pdb_origin"] for p in doc["pairs"])
    del doc
    need = {c["replica_group"] for p in amb for c in p["candidates"] if c["in_selection"]}
    groups = {}
    with gzip.open(a.inputs / "join_v3" / "replica_groups.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            g = json.loads(line)
            if g["replica_group"] in need:
                groups[g["replica_group"]] = {"fo": tuple(g["first_origin"]) if g["first_origin"] else None,
                                              "lo": tuple(g["last_origin"]) if g["last_origin"] else None,
                                              "hash": g["context_hash"], "n": len(g["members"]),
                                              "tus": sorted({m["tu_path"] for m in g["members"]}),
                                              "rep": g["members"][0]["ts_func_id"]}
    cls = collections.Counter()
    by = collections.defaultdict(collections.Counter)
    examples = collections.defaultdict(list)
    class_a = []
    line_keys = collections.Counter()      # (file, line) of one-line class-A spans
    for p in amb:
        sel = [c for c in p["candidates"] if c["in_selection"]]
        best = next(c for c in sel if c["ts_func_id"] == p["best_ts_func_id"])
        near = [c for c in sel if c is not best and c["overlap_ratio"] >= best["overlap_ratio"] - EPS]
        gb = groups[best["replica_group"]]
        rel = []
        for c in near:
            g = groups[c["replica_group"]]
            if (g["fo"], g["lo"]) == (gb["fo"], gb["lo"]):
                rel.append("same_span")
            elif g["fo"] and gb["fo"] and g["fo"][0] == gb["fo"][0]:
                rel.append("same_file")
            else:
                rel.append("other_file")
        k = "A_same_span" if rel and all(r == "same_span" for r in rel) else ("C_other_file" if "other_file" in rel else "B_same_file")
        cls[k] += 1
        n0 = near[0]
        g0 = groups[n0["replica_group"]]
        by["span_lines"][(k, "one_line" if gb["fo"] and gb["lo"] and gb["fo"] == gb["lo"] else "multi_line")] += 1
        by["near_in_same_tu_as_best"][(k, n0["tu_path"] == best["tu_path"] or bool(set(g0["tus"]) & set(gb["tus"])))] += 1
        by["same_ts_name"][(k, (n0["function_name"] or "") == (best["function_name"] or ""))] += 1
        by["sub"][(k, ("one_line" if gb["fo"] == gb["lo"] else "multi_line") + "/" +
                   ("shared_tu" if set(g0["tus"]) & set(gb["tus"]) else "disjoint_tus") + "/" +
                   ("same_name" if (n0["function_name"] or "") == (best["function_name"] or "") else "diff_name"))] += 1
        if k == "C_other_file":
            by["c_pair_files"][(k, "%s -> %s" % ((gb["fo"] or ("?",))[0].split("\\p_editor\\")[-1],
                                                 (g0["fo"] or ("?",))[0].split("\\p_editor\\")[-1]))] += 1
            by["c_names"][(k, "%s -> %s" % (best["function_name"], n0["function_name"]))] += 1
        by["origin"][(k, p["pdb_origin"])] += 1
        by["template_record"][(k, "<" in (p["dwarf_function_name"] or ""))] += 1
        by["folded_record"][(k, p["pdb_folded_group_rva"] is not None)] += 1
        by["lambda_candidate"][(k, any(c["kind"] == "lambda_expression" for c in [best] + near))] += 1
        by["n_distinct_texts_tied"][(k, min(1 + len(near), 5))] += 1
        by["top_file"][(k, (gb["fo"] or ("?",))[0].split("\\p_editor\\")[-1])] += 1
        ex = {"pdb_name": p["dwarf_function_name"], "origin": p["pdb_origin"], "rva": hex(p["pdb_rva"]),
              "best": {"name": best["function_name"], "span": [gb["fo"], gb["lo"]], "n_members": best["n_members"],
                       "tu": best["tu_path"], "context_hash": best["context_hash"][:12]},
              "near": [{"name": c["function_name"], "span": [groups[c["replica_group"]]["fo"], groups[c["replica_group"]]["lo"]],
                        "n_members": c["n_members"], "tu": c["tu_path"], "context_hash": c["context_hash"][:12]} for c in near[:3]]}
        if len(examples[k]) < 400:
            examples[k].append(ex)
        if k == "A_same_span":
            sub = ("one_line" if gb["fo"] == gb["lo"] else "multi_line") + "/" + \
                  ("shared_tu" if set(g0["tus"]) & set(gb["tus"]) else "disjoint_tus")
            class_a.append((p, best, near[0], sub))
            if gb["fo"] == gb["lo"] and gb["fo"]:
                line_keys[(gb["fo"][0], gb["fo"][1])] += 1
    # ---- part 2: text diffs on a sample of class A
    from oracle_ts_cpp.project import get
    P = get(a.project)
    env, _info = P.env(a.release, a.config)
    tus, _u = P.load_tus(a.release, a.config)
    from oracle_ts_cpp.preprocess_ts import tu_stem
    stem_tu = {tu_stem(t) + ".i": t for t in tus}
    cwd = P.cwd(a.release, a.config, None)
    work_root = Path(a.out) / "p_tmp"
    work_root.mkdir(exist_ok=True)
    # the source line behind each one-line span: which macro (first identifier on the line) makes the functions
    macro = collections.Counter()
    line_text = {}
    for (fl, ln), n in line_keys.items():
        try:
            with open(fl, encoding="utf-8", errors="replace") as fh:
                for i, s in enumerate(fh, 1):
                    if i == ln:
                        line_text[(fl, ln)] = s.strip()
                        break
        except OSError:
            line_text[(fl, ln)] = None
        s = line_text[(fl, ln)]
        m = re.match(r"\s*([A-Za-z_]\w*)", s or "")
        macro[m.group(1) if m else "(unreadable)"] += n
    top_lines = sorted(line_keys.items(), key=lambda x: -x[1])[:15]
    by_sub = collections.defaultdict(list)
    for x in class_a:
        by_sub[x[3]].append(x)
    rnd = random.Random(a.seed)
    sample = []
    for sub, xs in sorted(by_sub.items()):    # stratified: up to a.sample per sub-class
        sample += rnd.sample(xs, min(a.sample, len(xs)))
    cache = {}
    from oracle_ts_cpp.common import SCRATCH
    tu_json_dir = SCRATCH / ("%s_%s_%s" % (a.project, a.release, a.config)) / "tu"

    def text_of(ts_func_id):
        tu_path, sb, eb, _h = ts_func_id.rsplit(":", 3)
        if tu_path not in cache:
            t = stem_tu[tu_path]
            ip = work_root / tu_path
            subprocess.run(P.p_command(t, ip), env=env, cwd=cwd, capture_output=True, text=True, errors="replace")
            src = ip.read_bytes()
            import hashlib
            rec = json.load(gzip.open(tu_json_dir / (tu_path[:-2] + ".json.gz"), "rt", encoding="utf-8"))
            cache[tu_path] = (src, hashlib.sha256(src).hexdigest() == rec["tu_hash"])
            ip.unlink()
        src, ok = cache[tu_path]
        return src[int(sb):int(eb)].decode("utf-8", "replace"), ok

    diffs = []
    tokc = collections.Counter()
    rec_kind = collections.Counter()
    for p, b, n, sub in sample:
        tb, okb = text_of(b["ts_func_id"])
        tn, okn = text_of(n["ts_func_id"])
        xa, xb = TOK.findall(tb), TOK.findall(tn)
        sm = difflib.SequenceMatcher(None, xa, xb, autojunk=False)
        changed = []
        kinds = collections.Counter()
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            for t in xa[i1:i2] + xb[j1:j2]:
                kinds[tok_class(t)] += 1
            changed.append({"op": op, "best": " ".join(xa[i1:i2])[:200], "near": " ".join(xb[j1:j2])[:200]})
        tokc.update(kinds)
        kind = "only_path_strings" if kinds and set(kinds) <= {"string_with_path"} else \
               ("path_strings_and_other" if kinds.get("string_with_path") else ("identical_text" if not kinds else "other_tokens"))
        rec_kind[(sub, kind)] += 1
        diffs.append({"sub": sub, "pdb_name": p["dwarf_function_name"], "best_tu": b["tu_path"], "near_tu": n["tu_path"],
                      "tu_hash_reproduced": okb and okn, "kind": kind, "token_classes": dict(kinds), "changes": changed[:6]})
    out = {"targets": n_targets, "ambiguous": len(amb), "targets_by_origin": dict(origin_tot), "classes": dict(cls),
           "cross_tabs": {k: {"%s | %s" % kk: v for kk, v in sorted(c.items(), key=lambda x: -x[1])[:40]} for k, c in by.items()},
           "sample_class_a": {"n": len(sample), "seed": a.seed, "record_kinds": {"%s | %s" % k: v for k, v in sorted(rec_kind.items())}, "macro_first_identifier_one_line": dict(macro.most_common(25)), "top_one_line_spans": [{"file": f.split("\\p_editor\\")[-1], "line": l, "records": n, "text": line_text.get((f, l))} for (f, l), n in top_lines], "token_classes": dict(tokc),
                              "tu_hash_reproduced_all": all(d["tu_hash_reproduced"] for d in diffs)}}
    (a.out / "ambiguity_summary.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    (a.out / "ambiguity_examples.json").write_text(json.dumps({k: v[:40] for k, v in examples.items()}, indent=1, default=str), encoding="utf-8")
    (a.out / "ambiguity_textdiff_sample.json").write_text(json.dumps(diffs, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
