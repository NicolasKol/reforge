"""
stage5_tiers_v3.py - stage 5 (oracle <-> Ghidra join, high-confidence gate, GOLD/SILVER/BRONZE) on the grouped
output of join v0.3 (align-msvc-v0.3.0), with join_oracles_to_ghidra_decompile (FuncTier_gcc) unchanged.

    python -m bench.harness.align.stage5_tiers_v3 --align <align dir with oracle_pdb_lines/ and join_v3/>
           --ghidra-dir <stage 4 analyzer dir> --inventory <inventory_route.jsonl> --receipt <build_receipt.json>
           --exe-sha <sha256> --tag <job tag> --work <dir> [--config P]

Same three views as stage5_tiers_pe.py (OpenTTD, chain-msvc-v0.1.0), built from join v0.3's pairs:
  final_full       verdict / reasons / overlap_ratio / gap_count of the final (D6) view; `candidates` has
                   n_candidates entries, i.e. every scored TS function, replicas included, as v0.2.0 listed them
  final_selection  same, `candidates` = the candidate entries with in_selection (one per source definition)
  as_written       verdict_as_written / reasons_as_written; overlap_ratio and gap_count of the replica group that
                   holds best_ts_func_id_as_written; `candidates` has one entry per root-child (as-written) member
                   of every scored group
Adapter facts (the join itself is not edited):
  * the join reads only len(candidates) from a pair's candidate list (function_table.py), so the replica entries
    are written as stand-ins (0) - join v0.3 stores each replica group once, not once per pair;
  * the join loads oracle_functions.json whole; Godot's (3.8 GB, mostly line_rows) is written slim with the fields
    the join reads (function_id, ranges, name, linkage_name, decl_*, verdict, reasons) plus those this script
    tags with; oracle_report.json is copied;
  * the build receipt is re-shaped to the GCC builder's layout and alignment files are written uncompressed, as in
    stage5_tiers_pe.py.
Checked on OpenTTD 15.3 P (--validate-against): joined_functions.jsonl of all three views must equal the
chain-msvc-v0.1.0 stage-5 outputs byte for byte.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import shutil
from pathlib import Path

from join_pdb_ts.join_v3 import iter_json_array

VIEWS = ("final_full", "final_selection", "as_written")
ORACLE_KEEP = ("function_id", "ranges", "name", "linkage_name", "decl_file", "decl_line", "decl_column", "verdict",
               "reasons", "origin", "no_line_rows_kind")


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def slim_oracle(src: Path, dst: Path):
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src / "oracle_report.json", dst / "oracle_report.json")
    # header fields from the report (the functions file writes its keys sorted, so most come after the array)
    rep = json.loads((src / "oracle_report.json").read_text(encoding="utf-8"))
    head = {k: rep[k] for k in ("binary_sha256", "oracle_version", "schema_version", "profile_id", "package_name") if k in rep}
    meta = {}
    n = 0
    with open(dst / "oracle_functions.json", "w", encoding="utf-8", newline="\n") as out:
        out.write(json.dumps(head)[:-1] + (", " if head else "") + '"functions": [')
        for df in iter_json_array(src / "oracle_functions.json", "functions"):
            keep = {k: df[k] for k in ORACLE_KEEP if k in df}
            p = df.get("pdb", {})
            meta[df["function_id"]] = {"origin": df.get("origin"), "funclet": p.get("funclet_of") is not None,
                                       "folded": p.get("folded_group_rva") is not None, "verdict": df["verdict"],
                                       "no_line_rows_kind": df.get("no_line_rows_kind")}
            out.write(("," if n else "") + json.dumps(keep, separators=(",", ":")))
            n += 1
        out.write("]}")
    return meta, n


def build_views(pairs_gz: Path, groups_gz: Path):
    """The three alignment views from join v0.3's pairs + replica groups."""
    root_members, group_of_root = {}, {}
    with gzip.open(groups_gz, "rt", encoding="utf-8") as f:
        for line in f:
            g = json.loads(line)
            roots = [m["ts_func_id"] for m in g["members"] if m["root_child"]]
            root_members[g["replica_group"]] = len(roots)
            for t in roots:
                group_of_root[t] = g["replica_group"]
    doc = json.load(gzip.open(pairs_gz, "rt", encoding="utf-8"))
    views = {v: [] for v in VIEWS}
    stats = collections.Counter()
    for p in doc["pairs"]:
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
        views["final_full"].append({**fin, "candidates": [0] * n_full})
        views["final_selection"].append({**fin, "candidates": [0] * len(sel)})
        n_aw = sum(root_members.get(c["replica_group"], 0) for c in cands)
        bid = p["best_ts_func_id_as_written"]
        if bid is not None:
            g = group_of_root.get(bid)
            gc = next((c for c in cands if c["replica_group"] == g), None)
            if gc is None:
                stats["as-written best not among the candidates"] += 1
                ratio, gap, cnt = 0.0, p["total_count"], 0
            else:
                ratio, gap, cnt = gc["overlap_ratio"], gc["gap_count"], gc["overlap_count"]
        else:
            ratio, gap, cnt = 0.0, p["total_count"], 0
        reasons_aw = p["reasons_as_written"]
        views["as_written"].append({**base, "verdict": p["verdict_as_written"], "reasons": reasons_aw, "overlap_ratio": ratio,
                                    "gap_count": gap, "overlap_count": cnt, "total_count": p["total_count"],
                                    "best_ts_func_id": bid, "candidates": [0] * n_aw})
        stats["candidate stand-ins final_full"] += n_full
        stats["candidate stand-ins as_written"] += n_aw
    nts = [{"dwarf_function_id": n["dwarf_function_id"], "dwarf_reasons": n["dwarf_reasons"]} for n in doc["non_targets"]]
    tags = {p["dwarf_function_id"]: {"tags": p["tags"], "changed_by": p["changed_by"]} for p in doc["pairs"]}
    return views, nts, tags, stats, doc["binary_sha256"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--align", required=True, type=Path)
    ap.add_argument("--oracle-dir", type=Path, default=None, help="default: <align>/oracle_pdb_lines")
    ap.add_argument("--join-dir", type=Path, default=None, help="default: <align>/join_v3")
    ap.add_argument("--ghidra-dir", required=True)
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--receipt", required=True)
    ap.add_argument("--exe-sha", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--config", default="P")
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--validate-against", type=Path, default=None,
                    help="a stage5 dir of stage5_tiers_pe.py; compares joined_functions.jsonl per view (sha256)")
    a = ap.parse_args(argv)
    from join_oracles_to_ghidra_decompile.runner import run_join_oracles_ghidra
    from oracle_ts_cpp.preprocess_ts import peak_ws_mb
    work = a.work
    work.mkdir(parents=True, exist_ok=True)
    r0 = json.loads(Path(a.receipt).read_text(encoding="utf-8"))
    receipt = {"job": {"job_id": a.tag, "name": a.tag.split("-")[0]}, "builder": r0.get("builder"),
               "builds": [{"optimization": a.config, "variant": "analyst_copy_no_pdb", "artifact": {"sha256": a.exe_sha}}],
               "note": "re-shaped from %s to the GCC builder's receipt layout (stage5_tiers_v3.py)" % a.receipt}
    (work / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    oracle_dir = work / "oracle_slim"
    odir_src = a.oracle_dir or a.align / "oracle_pdb_lines"
    jdir = a.join_dir or a.align / "join_v3"
    meta, n_oracle = slim_oracle(odir_src, oracle_dir)
    views, nts, tags, vstats, align_sha = build_views(jdir / "alignment_pairs.json.gz",
                                                      jdir / "replica_groups.jsonl.gz")
    if align_sha != a.exe_sha:
        raise SystemExit("alignment binary_sha256 %s != --exe-sha %s" % (align_sha, a.exe_sha))
    inv = {}
    for line in open(a.inventory, encoding="utf-8"):
        d = json.loads(line)
        inv[d["function_id"]] = d["inventory_route"]
    rows_by_view, reports = {}, {}
    for v in VIEWS:
        adir = work / "alignment" / v
        adir.mkdir(parents=True, exist_ok=True)
        (adir / "alignment_pairs.json").write_text(json.dumps({"binary_sha256": a.exe_sha, "pairs": views[v], "non_targets": nts},
                                                              separators=(",", ":")), encoding="utf-8")
        (adir / "alignment_report.json").write_text(json.dumps({"binary_sha256": a.exe_sha, "view": v,
                                                                "source": str(jdir)}), encoding="utf-8")
        views[v] = None
        rep, rows, _vars = run_join_oracles_ghidra(oracle_dir=oracle_dir, alignment_dir=adir, ghidra_dir=Path(a.ghidra_dir),
                                                   receipt_path=work / "build_receipt.json", binary_sha256=a.exe_sha,
                                                   output_dir=work / "join" / v)
        rows_by_view[v] = {r.dwarf_function_id: r for r in rows}
        reports[v] = rep
        (adir / "alignment_pairs.json").unlink()
    (oracle_dir / "oracle_functions.json").unlink()
    summ = {v: collections.defaultdict(collections.Counter) for v in VIEWS}
    with open(work / "tiers_tagged.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for fid in sorted(rows_by_view["final_full"]):
            m = meta.get(fid, {})
            tg = tags.get(fid, {})
            t = tg.get("tags", {})
            out = {"dwarf_function_id": fid, "origin": m.get("origin"), "oracle_verdict": m.get("verdict"),
                   "is_funclet": m.get("funclet"), "folded": m.get("folded"), "name_agrees": t.get("name_agrees"),
                   "align_changed_by": tg.get("changed_by")}
            for v in VIEWS:
                r = rows_by_view[v].get(fid)
                if r is None:
                    continue
                out[v] = {"tier": r.confidence_tier, "hc": r.is_high_confidence, "hc_reject_reason": r.hc_reject_reason,
                          "match_kind": r.ghidra_match_kind, "align_verdict": r.align_verdict,
                          "align_n_candidates": r.align_n_candidates, "exclusion_reason": r.exclusion_reason,
                          "eligible_for_gold": r.eligible_for_gold,
                          "ghidra_inventory_route": inv.get(r.ghidra_func_id) if r.ghidra_func_id else None,
                          "noise": [k for k in ("is_aux_function", "is_import_proxy", "is_external_block", "is_thunk") if getattr(r, k)]}
                s = summ[v]
                o = m.get("origin") or "?"
                s["tier"][(r.confidence_tier or "(none)", o)] += 1
                s["hc_reject_reason"][(str(r.hc_reject_reason), o)] += 1
                s["match_kind"][(r.ghidra_match_kind, o)] += 1
                s["exclusion_reason"][(str(r.exclusion_reason), o)] += 1
                for k in out[v]["noise"]:
                    s["noise"][(k, o)] += 1
                if r.confidence_tier:
                    s["tier_by_inventory_route"][(r.confidence_tier, str(out[v]["ghidra_inventory_route"]))] += 1
                    s["tier_by_funclet_folded"][(r.confidence_tier, "funclet" if m.get("funclet") else "folded" if m.get("folded") else "plain")] += 1
            f.write(json.dumps(out, sort_keys=True) + "\n")
    summary = {"tag": a.tag, "exe_sha256": a.exe_sha, "oracle_functions": n_oracle, "adapter_stats": dict(vstats),
               "peak_ws_mb": peak_ws_mb(), "views": {}}
    for v in VIEWS:
        summary["views"][v] = {k: {"%s | %s" % kk: n for kk, n in sorted(c.items())} for k, c in summ[v].items()}
        summary["views"][v]["join_report_invariant_violations"] = len(getattr(reports[v], "invariant_violations", None) or [])
    if a.validate_against:
        val = {}
        for v in VIEWS:
            mine = sha256_file(work / "join" / v / "joined_functions.jsonl")
            ref = a.validate_against / "join" / v / "joined_functions.jsonl.gz"
            h = hashlib.sha256()
            with gzip.open(ref, "rb") as g:
                for chunk in iter(lambda: g.read(1 << 20), b""):
                    h.update(chunk)
            val[v] = {"mine": mine, "reference": h.hexdigest(), "equal": mine == h.hexdigest()}
        summary["validation"] = val
    (work / "stage5_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({"adapter_stats": dict(vstats), "peak_ws_mb": summary["peak_ws_mb"], "validation": summary.get("validation"),
                      "tiers": {v: summary["views"][v]["tier"] for v in VIEWS}}, indent=1))


if __name__ == "__main__":
    main()
