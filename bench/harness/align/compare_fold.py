"""
compare_fold.py - folding experiment: per-name truth for P's folded records from the same source built without ICF.

    python compare_fold.py --release 15.3 --folded P --unfolded noicf

Reads (read-only) both builds' align-msvc-v0.2.0 alignment_pairs + align-msvc-v0.1.0 oracle files, origin maps
and D_all_defs_lambdas oracle_ts functions.  Writes <truth>/<rel>/<folded>/fold-exp-<unfolded>-v0.1/:
  records.jsonl.gz   one line per P target (folded and, as control, unfolded) with the outcome
  summary.json       the tables of ALIGN_MSVC.md section 12

Name key across builds: the PDB oracle's function_id without its address part and ordinal
(pdb:<rva>:<key>[#n] -> key; key = decorated name, or undecorated@compiland when there is no public).
Source identity of a TS function: (path, line) of the first .i line of its span with an origin, the build
directory replaced by <build> (generated headers live there), plus the TS name.
Outcome for each P MATCH: the record with the same key in the unfolded build is
  missing | ambiguous (key on >1 records) | non_target (no line rows of its own; kind recorded) |
  not_match (AMBIGUOUS / NO_MATCH there) | match_same_source | match_other_source
"""
from __future__ import annotations

import argparse
import bisect
import collections
import gzip
import json
import re

from join_pdb_ts.analyze import iter_pairs
from oracle_ts_cpp.common import LAB, norm_path, out_dir
from join_pdb_ts.join_pdb_ts import iter_ts_functions

V2 = "align-msvc-v0.2.0"
VARIANT = "D_all_defs_lambdas"


def key_of(fid: str) -> str:
    return re.sub(r"#\d+$", "", fid.split(":", 2)[2])


def load_build(release, cfg):
    v1, v2 = out_dir(release, cfg), LAB / "truth" / release / cfg / V2
    pairs, nts = [], []
    with gzip.open(v2 / "alignment_pairs.json.gz", "rt", encoding="utf-8") as f:
        f.readline()
        part = "pairs"
        for line in f:
            s = line.rstrip("\n").rstrip(",")
            if s.startswith("], \"non_targets\""):
                part = "nt"
                continue
            if s.startswith("{"):
                (pairs if part == "pairs" else nts).append(json.loads(s))
    ora = {f["function_id"]: f for f in json.loads((v1 / "oracle_pdb_lines" / "oracle_functions.json").read_text(encoding="utf-8"))["functions"]}
    bdir = norm_path(str(LAB / "builds" / release / cfg)) + "\\"
    maps = {}
    with gzip.open(v1 / "origin_maps.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            paths = [norm_path(p).replace(bdir, "<build>\\") for p in r["paths"]]
            maps[r["tu_path"]] = ([s[0] for s in r["segments"]], r["segments"], paths)
    return {"pairs": pairs, "nts": nts, "ora": ora, "maps": maps, "v1": v1}


def idents(build, ids):
    """ts_func_id -> (path, line, name) for the ids asked for."""
    want = set(i for i in ids if i)
    out = {}
    for fn in iter_ts_functions(build["v1"] / VARIANT / "oracle_ts" / "oracle_ts_functions.json.gz"):
        if fn["ts_func_id"] not in want:
            continue
        tp = fn["ts_func_id"].rsplit(":", 3)[0]
        starts, segs, paths = build["maps"][tp]
        lo, hi = fn["start_line"], fn["end_line"]
        i = max(bisect.bisect_right(starts, lo) - 1, 0)
        o = None
        for k in range(i, len(segs)):
            s = segs[k]
            if s[0] > hi:
                break
            if s[1] >= lo:
                o = (paths[s[2]], s[3] + max(lo, s[0]) - s[0])
                break
        out[fn["ts_func_id"]] = (o[0] if o else None, o[1] if o else None, fn.get("name"))
    return out


def category(p):
    t = p["tags"]
    if t["is_funclet"]:
        return "funclet"
    return p["pdb_origin"] if p["pdb_origin"] in ("openttd", "vendored_3rdparty") else "other"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--folded", required=True)
    ap.add_argument("--unfolded", required=True)
    a = ap.parse_args(argv)
    F, U = load_build(a.release, a.folded), load_build(a.release, a.unfolded)
    u_by_key = collections.defaultdict(list)
    for p in U["pairs"]:
        u_by_key[key_of(p["dwarf_function_id"])].append(("target", p))
    for n in U["nts"]:
        u_by_key[key_of(n["dwarf_function_id"])].append(("non_target", n))
    f_ids = [p["best_ts_func_id"] for p in F["pairs"] if p["verdict"] == "MATCH"]
    u_ids = [p["best_ts_func_id"] for p in U["pairs"] if p["verdict"] == "MATCH"]
    fi, ui = idents(F, f_ids), idents(U, u_ids)
    U_groups = sum(1 for f in U["ora"].values() if f["pdb"]["folded_group_rva"] is not None)

    recs = []
    for p in F["pairs"]:
        folded = p["tags"]["folded_shared_line_evidence"]
        rec = {"function_id": p["dwarf_function_id"], "name": p["dwarf_function_name"], "folded": folded,
               "fold_group": p["tags"]["fold_group"], "category": category(p), "verdict": p["verdict"],
               "name_agrees": p["tags"]["name_agrees"], "kept_body_source": None, "outcome": None}
        if p["verdict"] != "MATCH":
            rec["outcome"] = "not_match_in_folded_build"
            recs.append(rec)
            continue
        ks = fi.get(p["best_ts_func_id"])
        rec["kept_body_source"] = ks
        hits = u_by_key.get(key_of(p["dwarf_function_id"]), [])
        flen = F["ora"][p["dwarf_function_id"]]["pdb"]["length"]
        if not hits:
            rec["outcome"] = "missing"
        elif len(hits) > 1:
            rec["outcome"] = "ambiguous_key"
        else:
            kind, q = hits[0]
            uo = U["ora"][q["dwarf_function_id"]]
            rec["unfolded_length"] = uo["pdb"]["length"]
            rec["length_equal"] = uo["pdb"]["length"] == flen
            if kind == "non_target":
                rec["outcome"] = "non_target"
                rec["unfolded_no_line_rows_kind"] = q["tags"]["no_line_rows_kind"]
            elif q["verdict"] != "MATCH":
                rec["outcome"] = "not_match"
                rec["unfolded_verdict"] = q["verdict"]
                rec["unfolded_reasons"] = q["reasons"]
            else:
                own = ui.get(q["best_ts_func_id"])
                rec["own_source"] = own
                same = own is not None and ks is not None and own[:2] == ks[:2]
                rec["outcome"] = "match_same_source" if same else "match_other_source"
                rec["own_source_name_agrees"] = q["tags"]["name_agrees"]
        recs.append(rec)

    def table(sel, key):
        t = collections.defaultdict(collections.Counter)
        for r in sel:
            t[key(r)][r["outcome"]] += 1
        return {str(k): dict(v) for k, v in sorted(t.items(), key=lambda kv: str(kv[0]))}

    fm = [r for r in recs if r["folded"]]
    um = [r for r in recs if not r["folded"]]
    resolved = [r for r in fm if r["outcome"] in ("match_same_source", "match_other_source")]
    confusion = collections.Counter(("name_agrees=%s" % r["name_agrees"], r["outcome"]) for r in resolved)
    # does the own source's name agree with the record's name in the unfolded build (per-name truth check)?
    own_agree = collections.Counter(("outcome=" + r["outcome"], "own_source_name_agrees=%s" % r.get("own_source_name_agrees")) for r in resolved)
    length = collections.Counter(("outcome=" + r["outcome"], "length_equal=%s" % r.get("length_equal")) for r in fm if "length_equal" in r)
    nt_kinds = collections.Counter(r.get("unfolded_no_line_rows_kind") for r in fm if r["outcome"] == "non_target")
    nm = collections.Counter(tuple(r.get("unfolded_reasons", [])[:2]) for r in fm if r["outcome"] == "not_match")
    examples = {o: [[r["name"][:90], r["kept_body_source"], r.get("own_source")] for r in fm if r["outcome"] == o][:12]
                for o in ("match_other_source", "missing", "ambiguous_key")}
    examples["name_disagrees_but_same_source"] = [[r["name"][:90], r["kept_body_source"]] for r in resolved
                                                  if r["name_agrees"] is False and r["outcome"] == "match_same_source"][:12]
    summary = {"folded_build": a.folded, "unfolded_build": a.unfolded,
               "unfolded_build_function_records_in_fold_groups": U_groups,
               "P_targets": len(recs), "P_folded_targets": len(fm),
               "folded_outcome_by_category": table(fm, lambda r: r["category"]),
               "folded_outcome_by_category_and_name_agrees": table(fm, lambda r: (r["category"], r["name_agrees"])),
               "control_unfolded_outcome_by_category": table(um, lambda r: r["category"]),
               "proxy_confusion_resolved_folded": {"%s / %s" % k: v for k, v in sorted(confusion.items())},
               "own_source_name_agrees_in_unfolded_build": {"%s / %s" % k: v for k, v in sorted(own_agree.items())},
               "length_equal_by_outcome": {"%s / %s" % k: v for k, v in sorted(length.items())},
               "non_target_kinds_in_unfolded_build": dict(nt_kinds),
               "not_match_reasons_in_unfolded_build": {" ".join(k): v for k, v in nm.items()},
               "examples": examples}
    odir = LAB / "truth" / a.release / a.folded / ("fold-exp-%s-v0.1" % a.unfolded)
    odir.mkdir(parents=True, exist_ok=True)
    with gzip.open(odir / "records.jsonl.gz", "wt", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (odir / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "examples"}, indent=1))


if __name__ == "__main__":
    main()
