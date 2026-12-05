"""
stage5_tiers_v4.py - stage 5 as stage5_tiers_v3.py, rebuilt for memory (Godot 4.7.2 P_editor: v3 measured >= 18 GB
before the first view's join had finished loading; estimated 27-36 GB in all).  The join
(join_oracles_to_ghidra_decompile, FuncTier_gcc) and the tier code are unchanged; only what the adapter hands them
and how it holds it changes:

  1. projected Ghidra inputs (<work>/ghidra_proj): every record of every file is kept, in order, with only the
     fields the join reads (function_table.build_ghidra_function_table):
       functions.jsonl  the 24 fields read for GhidraFunctionRow incl. c_raw (goto count)
       variables.jsonl  function_id, var_kind, type_str (per-function total / TEMP / placeholder-type counts)
       cfg.jsonl        function_id, bb_count, edge_count, cyclomatic, cfg_completeness, has_indirect_jumps
       calls.jsonl      empty: load_ghidra_outputs reads it, runner.py never uses it
       report.json      copied
  2. the three alignment views are written record by record while join v0.3's pairs are streamed from the .gz
     (v3 held the whole pairs document and all three views, ~131 M stand-ins in final_full, at once);
  3. each view's join runs in its own child process (`child` sub-command) that writes its joined_* outputs and one
     compact line per row (the per-view part of tiers_tagged plus the summary keys), sorted by dwarf_function_id;
     the parent merges the three sorted files into tiers_tagged.jsonl.

Acceptance (OpenTTD 15.3 P, --validate-against chain-msvc-v0.1.0/stage5): joined_functions.jsonl of all three views
and tiers_tagged.jsonl byte-identical to the reference.

    python -m bench.harness.align.stage5_tiers_v4 --align ... --ghidra-dir ... --inventory ... --receipt ...
           --exe-sha ... --tag ... --work ... [--config P] [--oracle-dir] [--join-dir] [--validate-against]
           [--keep-proj] [--slice-mod N --slice-keep K]   (probe only: keep oracle functions whose
                                                           int(sha256(function_id)) % N < K)
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from bench.harness.align.stage5_tiers_v3 import VIEWS, sha256_file, slim_oracle

VERSION = "stage5_tiers_v4 0.1.0"

PROJ = {
    "functions.jsonl": ("function_id", "entry_va", "entry_hex", "name", "namespace", "body_start_va", "body_end_va",
                        "size_bytes", "is_external_block", "is_thunk", "is_import", "is_plt_or_stub",
                        "is_init_fini_aux", "is_compiler_aux", "is_library_like", "decompile_status", "verdict",
                        "warnings", "c_raw", "c_line_count", "temp_var_count", "asm_insn_count", "insn_to_c_ratio",
                        "fat_function_flag"),
    "variables.jsonl": ("function_id", "var_kind", "type_str"),
    "cfg.jsonl": ("function_id", "bb_count", "edge_count", "cyclomatic", "cfg_completeness", "has_indirect_jumps"),
    "calls.jsonl": (),
}


def peak_ws_mb():
    from oracle_ts_cpp.preprocess_ts import peak_ws_mb as p
    return p()


def project_ghidra(src: Path, dst: Path):
    """Projected copies; returns per-file record counts (in, out) - they must be equal except calls (out 0)."""
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src / "report.json", dst / "report.json")
    counts = {}
    for name, keep in PROJ.items():
        n_in = n_out = 0
        with open(src / name, "r", encoding="utf-8") as fi, open(dst / name, "w", encoding="utf-8", newline="\n") as fo:
            for line in fi:
                s = line.strip()
                if not s:
                    continue
                n_in += 1
                if not keep:
                    continue
                d = json.loads(s)
                fo.write(json.dumps({k: d[k] for k in keep if k in d}, separators=(",", ":")) + "\n")
                n_out += 1
        counts[name] = (n_in, n_out)
    return counts


def iter_gz_array(path: Path, key: str, chunk=1 << 22, opener=gzip.open):
    """Elements of the top-level array `key` of a one-line JSON document (.gz, or plain with opener=open)."""
    dec = json.JSONDecoder()
    with opener(path, "rt", encoding="utf-8") as f:
        buf = ""
        markers = (json.dumps(key) + ":[", json.dumps(key) + ": [")
        while True:
            hit = [m for m in markers if m in buf]
            if hit:
                break
            more = f.read(chunk)
            if not more:
                raise ValueError("%s: no array %s" % (path, key))
            buf = buf[-16 - len(key):] + more
        pos = buf.index(hit[0]) + len(hit[0])
        while True:
            while True:
                while pos < len(buf) and buf[pos] in " ,\n\r\t":
                    pos += 1
                if pos < len(buf) and buf[pos] == "]":
                    return
                try:
                    obj, end = dec.raw_decode(buf, pos)
                    if end >= len(buf):        # a number/literal may continue in the next chunk
                        raise json.JSONDecodeError("at end", buf, pos)
                    break
                except json.JSONDecodeError:
                    more = f.read(chunk)
                    if not more:
                        obj, end = dec.raw_decode(buf, pos)
                        break
                    buf = buf[pos:] + more
                    pos = 0
            yield obj
            pos = end


def gz_scalar(path: Path, key: str, chunk=1 << 22):
    """The string value of top-level `key` (searched in the decompressed stream)."""
    dec = json.JSONDecoder()
    pats = (json.dumps(key) + ":",)
    with gzip.open(path, "rt", encoding="utf-8") as f:
        tail = ""
        while True:
            more = f.read(chunk)
            if not more:
                raise ValueError("%s: no %s" % (path, key))
            buf = tail + more
            for p in pats:
                i = buf.rfind(p)
                if i >= 0 and len(buf) - i > 200:
                    j = i + len(p)
                    while buf[j].isspace():
                        j += 1
                    return dec.raw_decode(buf, j)[0]
            tail = buf[-300:]


def write_views(pairs_gz: Path, groups_gz: Path, adirs: dict, exe_sha: str, keep=None):
    """v3's build_views, streamed: the same three records per pair, written as they are built."""
    root_members, group_of_root = {}, {}
    with gzip.open(groups_gz, "rt", encoding="utf-8") as f:
        for line in f:
            g = json.loads(line)
            roots = [m["ts_func_id"] for m in g["members"] if m["root_child"]]
            root_members[g["replica_group"]] = len(roots)
            for t in roots:
                group_of_root[t] = g["replica_group"]
    binary_sha = gz_scalar(pairs_gz, "binary_sha256")
    if binary_sha != exe_sha:
        raise SystemExit("alignment binary_sha256 %s != --exe-sha %s" % (binary_sha, exe_sha))
    outs = {v: open(adirs[v] / "alignment_pairs.json", "w", encoding="utf-8", newline="\n") for v in VIEWS}
    for v in VIEWS:
        outs[v].write('{"binary_sha256":%s,"pairs":[' % json.dumps(exe_sha))
    stats = collections.Counter()
    tags = {}
    first = True
    sep = (",", ":")
    for p in iter_gz_array(pairs_gz, "pairs"):
        if keep is not None and p["dwarf_function_id"] not in keep:
            continue
        base = {k: p[k] for k in ("dwarf_function_id", "dwarf_function_name", "dwarf_verdict", "decl_file", "decl_line",
                                  "decl_column", "comp_dir")}
        cands = p["candidates"]
        n_full = p["n_candidates"]
        if sum(c["n_members"] for c in cands) != n_full:
            stats["n_candidates != sum(n_members)"] += 1
        sel = [c for c in cands if c["in_selection"]]
        if len(sel) != p["n_candidates_selection"]:
            stats["len(selection) != n_candidates_selection"] += 1
        fin = {**base, "verdict": p["verdict"], "reasons": p["reasons"], "overlap_ratio": p["overlap_ratio"],
               "gap_count": p["gap_count"], "overlap_count": p["overlap_count"], "total_count": p["total_count"],
               "best_ts_func_id": p["best_ts_func_id"]}
        c = "" if first else ","
        outs["final_full"].write(c + json.dumps({**fin, "candidates": [0] * n_full}, separators=sep))
        outs["final_selection"].write(c + json.dumps({**fin, "candidates": [0] * len(sel)}, separators=sep))
        n_aw = sum(root_members.get(c_["replica_group"], 0) for c_ in cands)
        bid = p["best_ts_func_id_as_written"]
        if bid is not None:
            g = group_of_root.get(bid)
            gc = next((c_ for c_ in cands if c_["replica_group"] == g), None)
            if gc is None:
                stats["as-written best not among the candidates"] += 1
                ratio, gap, cnt = 0.0, p["total_count"], 0
            else:
                ratio, gap, cnt = gc["overlap_ratio"], gc["gap_count"], gc["overlap_count"]
        else:
            ratio, gap, cnt = 0.0, p["total_count"], 0
        outs["as_written"].write(c + json.dumps({**base, "verdict": p["verdict_as_written"], "reasons": p["reasons_as_written"],
                                                 "overlap_ratio": ratio, "gap_count": gap, "overlap_count": cnt,
                                                 "total_count": p["total_count"], "best_ts_func_id": bid,
                                                 "candidates": [0] * n_aw}, separators=sep))
        first = False
        stats["candidate stand-ins final_full"] += n_full
        stats["candidate stand-ins as_written"] += n_aw
        tags[p["dwarf_function_id"]] = {"tags": p["tags"], "changed_by": p["changed_by"]}
    for v in VIEWS:
        outs[v].write('],"non_targets":[')
    first = True
    for n in iter_gz_array(pairs_gz, "non_targets"):
        if keep is not None and n["dwarf_function_id"] not in keep:
            continue
        s = ("" if first else ",") + json.dumps({"dwarf_function_id": n["dwarf_function_id"],
                                                 "dwarf_reasons": n["dwarf_reasons"]}, separators=sep)
        for v in VIEWS:
            outs[v].write(s)
        first = False
    for v in VIEWS:
        outs[v].write("]}")
        outs[v].close()
    return tags, stats


def child(argv):
    """One view: run the unchanged join, write its outputs and the compact rows (sorted by dwarf_function_id)."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--view", required=True)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--exe-sha", required=True)
    ap.add_argument("--inventory", required=True)
    a = ap.parse_args(argv)
    from join_oracles_to_ghidra_decompile.runner import run_join_oracles_ghidra
    work, v = a.work, a.view
    t0 = time.time()
    rep, rows, _vars = run_join_oracles_ghidra(oracle_dir=work / "oracle_slim", alignment_dir=work / "alignment" / v,
                                               ghidra_dir=work / "ghidra_proj", receipt_path=work / "build_receipt.json",
                                               binary_sha256=a.exe_sha, output_dir=work / "join" / v)
    del _vars
    by_fid = {r.dwarf_function_id: r for r in rows}
    del rows
    inv = {}
    for line in open(a.inventory, encoding="utf-8"):
        d = json.loads(line)
        inv[d["function_id"]] = d["inventory_route"]
    with open(work / ("rows_%s.jsonl" % v), "w", encoding="utf-8", newline="\n") as f:
        for fid in sorted(by_fid):
            r = by_fid[fid]
            o = {"tier": r.confidence_tier, "hc": r.is_high_confidence, "hc_reject_reason": r.hc_reject_reason,
                 "match_kind": r.ghidra_match_kind, "align_verdict": r.align_verdict,
                 "align_n_candidates": r.align_n_candidates, "exclusion_reason": r.exclusion_reason,
                 "eligible_for_gold": r.eligible_for_gold,
                 "ghidra_inventory_route": inv.get(r.ghidra_func_id) if r.ghidra_func_id else None,
                 "noise": [k for k in ("is_aux_function", "is_import_proxy", "is_external_block", "is_thunk") if getattr(r, k)]}
            f.write(json.dumps({"fid": fid, "o": o}) + "\n")
    info = {"view": v, "rows": len(by_fid), "seconds": round(time.time() - t0, 1), "peak_ws_mb": peak_ws_mb(),
            "join_report_invariant_violations": len(getattr(rep, "invariant_violations", None) or [])}
    (work / ("child_%s.json" % v)).write_text(json.dumps(info), encoding="utf-8")
    print(json.dumps(info))


def merge_rows(work: Path, meta: dict, tags: dict, out_path: Path):
    """v3's tiers_tagged loop over sorted(final_full rows), with the three views read from their sorted row files."""
    files = {v: open(work / ("rows_%s.jsonl" % v), encoding="utf-8") for v in VIEWS}
    cur = {v: None for v in VIEWS}

    def advance(v):
        line = files[v].readline()
        cur[v] = json.loads(line) if line else None

    for v in VIEWS:
        advance(v)
    summ = {v: collections.defaultdict(collections.Counter) for v in VIEWS}
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        while cur["final_full"] is not None:
            fid = cur["final_full"]["fid"]
            m = meta.get(fid, {})
            tg = tags.get(fid, {})
            t = tg.get("tags", {})
            out = {"dwarf_function_id": fid, "origin": m.get("origin"), "oracle_verdict": m.get("verdict"),
                   "is_funclet": m.get("funclet"), "folded": m.get("folded"), "name_agrees": t.get("name_agrees"),
                   "align_changed_by": tg.get("changed_by")}
            for v in VIEWS:
                while cur[v] is not None and cur[v]["fid"] < fid:
                    advance(v)
                if cur[v] is None or cur[v]["fid"] != fid:
                    continue
                ov = cur[v]["o"]
                out[v] = ov
                s = summ[v]
                o = m.get("origin") or "?"
                s["tier"][(ov["tier"] or "(none)", o)] += 1
                s["hc_reject_reason"][(str(ov["hc_reject_reason"]), o)] += 1
                s["match_kind"][(ov["match_kind"], o)] += 1
                s["exclusion_reason"][(str(ov["exclusion_reason"]), o)] += 1
                for k in ov["noise"]:
                    s["noise"][(k, o)] += 1
                if ov["tier"]:
                    s["tier_by_inventory_route"][(ov["tier"], str(ov["ghidra_inventory_route"]))] += 1
                    s["tier_by_funclet_folded"][(ov["tier"], "funclet" if m.get("funclet") else "folded" if m.get("folded") else "plain")] += 1
            f.write(json.dumps(out, sort_keys=True) + "\n")
            advance("final_full")
    for v in VIEWS:
        files[v].close()
    return summ


def gz_sha(p: Path):
    h = hashlib.sha256()
    with gzip.open(p, "rb") as g:
        for chunk in iter(lambda: g.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "child":
        return child(argv[1:])
    if argv and argv[0] == "project":            # project <ghidra dir> <out dir>
        src, dst = Path(argv[1]), Path(argv[2])
        rec = {"version": VERSION, "source": str(src), "records": project_ghidra(src, dst),
               "source_sha256": {f: sha256_file(src / f) for f in ["report.json"] + list(PROJ)},
               "sha256": {f: sha256_file(dst / f) for f in ["report.json"] + list(PROJ)}, "peak_ws_mb": peak_ws_mb()}
        (dst / "projection.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
        print(json.dumps(rec, indent=1))
        return
    ap = argparse.ArgumentParser()
    ap.add_argument("--align", required=True, type=Path)
    ap.add_argument("--oracle-dir", type=Path, default=None)
    ap.add_argument("--join-dir", type=Path, default=None)
    ap.add_argument("--ghidra-dir", required=True, type=Path)
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--receipt", required=True)
    ap.add_argument("--exe-sha", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--config", default="P")
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--validate-against", type=Path, default=None)
    ap.add_argument("--keep-proj", action="store_true")
    ap.add_argument("--ghidra-projected", type=Path, default=None,
                    help="an existing <dir> written by `project` (same projection); used instead of projecting again")
    ap.add_argument("--slice-mod", type=int, default=0)
    ap.add_argument("--slice-keep", type=int, default=0)
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args(argv)
    t0 = time.time()
    work = a.work
    work.mkdir(parents=True, exist_ok=True)
    phases = {}
    r0 = json.loads(Path(a.receipt).read_text(encoding="utf-8"))
    receipt = {"job": {"job_id": a.tag, "name": a.tag.split("-")[0]}, "builder": r0.get("builder"),
               "builds": [{"optimization": a.config, "variant": "analyst_copy_no_pdb", "artifact": {"sha256": a.exe_sha}}],
               # text kept identical to v3's receipt, so the join sees the same receipt
               "note": "re-shaped from %s to the GCC builder's receipt layout (stage5_tiers_v3.py)" % a.receipt}
    (work / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    if a.ghidra_projected:
        gp = work / "ghidra_proj"
        if gp.exists():
            shutil.rmtree(gp)
        gp.mkdir(parents=True)
        for f in ["report.json"] + list(PROJ):
            os.link(a.ghidra_projected / f, gp / f)     # hard links: same volume, no copy
        proj_counts = json.loads((a.ghidra_projected / "projection.json").read_text(encoding="utf-8"))["records"]
    else:
        proj_counts = project_ghidra(a.ghidra_dir, work / "ghidra_proj")
    phases["project_ghidra"] = {"seconds": round(time.time() - t0, 1), "peak_ws_mb": peak_ws_mb(), "records": proj_counts}
    odir_src = a.oracle_dir or a.align / "oracle_pdb_lines"
    jdir = a.join_dir or a.align / "join_v3"
    meta, n_oracle = slim_oracle(odir_src, work / "oracle_slim")
    keep = None
    if a.slice_mod:
        keep = {fid for fid in meta if int(hashlib.sha256(fid.encode()).hexdigest(), 16) % a.slice_mod < a.slice_keep}
        src = work / "oracle_slim" / "oracle_functions.json"
        tmp = src.with_suffix(".full.json")
        src.replace(tmp)
        head = tmp.open(encoding="utf-8").read(4096)
        head = head[:head.index('"functions": [') + len('"functions": [')]
        n = 0
        with open(src, "w", encoding="utf-8", newline="\n") as out:
            out.write(head)
            for df in iter_gz_array(tmp, "functions", opener=open):
                if df["function_id"] in keep:
                    out.write(("," if n else "") + json.dumps(df, separators=(",", ":")))
                    n += 1
            out.write("]}")
        tmp.unlink()
        meta = {k: v for k, v in meta.items() if k in keep}
        n_oracle = n
    phases["slim_oracle"] = {"seconds": round(time.time() - t0, 1), "peak_ws_mb": peak_ws_mb(), "functions": n_oracle}
    adirs = {}
    for v in VIEWS:
        adirs[v] = work / "alignment" / v
        adirs[v].mkdir(parents=True, exist_ok=True)
        (adirs[v] / "alignment_report.json").write_text(json.dumps({"binary_sha256": a.exe_sha, "view": v,
                                                                    "source": str(jdir)}), encoding="utf-8")
    tags, vstats = write_views(jdir / "alignment_pairs.json.gz", jdir / "replica_groups.jsonl.gz", adirs, a.exe_sha, keep)
    phases["write_views"] = {"seconds": round(time.time() - t0, 1), "peak_ws_mb": peak_ws_mb()}
    children = {}
    for v in VIEWS:
        cmd = [a.python, "-m", "bench.harness.align.stage5_tiers_v4", "child", "--view", v, "--work", str(work),
               "--exe-sha", a.exe_sha, "--inventory", a.inventory]
        with open(work / ("child_%s.log" % v), "w", encoding="utf-8") as lg:
            rc = subprocess.run(cmd, stdout=lg, stderr=subprocess.STDOUT, env=dict(os.environ)).returncode
        if rc != 0:
            raise SystemExit("child %s failed rc=%s (see child_%s.log)" % (v, rc, v))
        children[v] = json.loads((work / ("child_%s.json" % v)).read_text(encoding="utf-8"))
        (adirs[v] / "alignment_pairs.json").unlink()
    (work / "oracle_slim" / "oracle_functions.json").unlink()
    summ = merge_rows(work, meta, tags, work / "tiers_tagged.jsonl")
    for v in VIEWS:
        (work / ("rows_%s.jsonl" % v)).unlink()
    if not a.keep_proj:
        shutil.rmtree(work / "ghidra_proj")       # with --ghidra-projected: removes the links only
    summary = {"tag": a.tag, "version": VERSION, "exe_sha256": a.exe_sha, "oracle_functions": n_oracle,
               "adapter_stats": dict(vstats), "peak_ws_mb_parent": peak_ws_mb(),
               "peak_ws_mb_children": {v: children[v]["peak_ws_mb"] for v in VIEWS},
               "phases": phases, "children": children, "seconds": round(time.time() - t0, 1),
               "slice": {"mod": a.slice_mod, "keep": a.slice_keep} if a.slice_mod else None, "views": {}}
    for v in VIEWS:
        summary["views"][v] = {k: {"%s | %s" % kk: n for kk, n in sorted(c.items())} for k, c in summ[v].items()}
        summary["views"][v]["join_report_invariant_violations"] = children[v]["join_report_invariant_violations"]
    if a.validate_against:
        val = {}
        for v in VIEWS:
            mine = sha256_file(work / "join" / v / "joined_functions.jsonl")
            ref = gz_sha(a.validate_against / "join" / v / "joined_functions.jsonl.gz")
            val[v] = {"mine": mine, "reference": ref, "equal": mine == ref}
        mine = sha256_file(work / "tiers_tagged.jsonl")
        ref = gz_sha(a.validate_against / "tiers_tagged.jsonl.gz")
        val["tiers_tagged"] = {"mine": mine, "reference": ref, "equal": mine == ref}
        summary["validation"] = val
    (work / "stage5_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({"peak_ws_mb_parent": summary["peak_ws_mb_parent"], "peak_ws_mb_children": summary["peak_ws_mb_children"],
                      "validation": summary.get("validation"), "seconds": summary["seconds"]}, indent=1))


if __name__ == "__main__":
    main()
