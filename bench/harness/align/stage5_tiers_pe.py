"""
stage5_tiers_pe.py - stage 5 (oracle <-> Ghidra join, high-confidence gate, GOLD/SILVER/BRONZE) on an MSVC/PE
build, with the existing join_oracles_to_ghidra_decompile (FuncTier_gcc) unchanged.

    python -m bench.harness.align.stage5_tiers_pe --oracle-dir <align v0.1.0>/oracle_pdb_lines
           --pairs <align v0.2.0>/alignment_pairs.json.gz --pairs-as-written <v0.1.0 join as_written>/alignment_pairs.json.gz
           --ghidra-dir <stage 4>/ghidra --inventory <stage 4>/ghidra/inventory_route.jsonl
           --receipt <truth>/build_receipt.json --exe-sha <sha256> --tag openttd-15.3-P --work <dir>

The join is run three times on the same oracle and Ghidra outputs, once per alignment view, and every row of
every run is kept (non-destructive; filtering is the evaluation layer's job):
  final_full        the D1-D6 alignment as align-msvc-v0.2.0 wrote it; `candidates` = every TS function scored,
                    replicas included (the join's "exactly one candidate" gate counts them)        <- primary
  final_selection   same verdicts; `candidates` = the candidates left after D4-D6 (one per source definition)
  as_written        the alignment with every gate as written (align-msvc-v0.1.0 as_written run)
PE adaptations (the Windows spike's, ghidra_pe_trial.py): the build receipt is re-shaped to the GCC builder's
layout (job, builds[].artifact.sha256, optimization, variant); alignment files are written uncompressed where the
join reads them.  Nothing in the join is edited.
Additional tags per row (tiers_tagged.jsonl): oracle origin class, v0.2.0 alignment tags (folded, funclet,
name_agrees, ...), the joined Ghidra function's inventory route (Ghidra's analysis vs BinExport promotion).
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
from pathlib import Path

VIEWS = ("final_full", "final_selection", "as_written")


def read_pairs_gz(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        head = json.loads(f.readline().rstrip()[:-len(', "pairs": [')] + "}")
        pairs, nts, part = [], [], "pairs"
        for line in f:
            s = line.rstrip("\n").rstrip(",")
            if s.startswith("], \"non_targets\""):
                part = "nt"
                continue
            if s.startswith("{"):
                (pairs if part == "pairs" else nts).append(json.loads(s))
    return head, pairs, nts


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--oracle-dir", required=True)
    ap.add_argument("--pairs", required=True)
    ap.add_argument("--pairs-as-written", required=True)
    ap.add_argument("--ghidra-dir", required=True)
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--receipt", required=True)
    ap.add_argument("--exe-sha", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--work", required=True)
    a = ap.parse_args(argv)
    from join_oracles_to_ghidra_decompile.runner import run_join_oracles_ghidra
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    r0 = json.loads(Path(a.receipt).read_text(encoding="utf-8"))
    receipt = {"job": {"job_id": a.tag, "name": a.tag.split("-")[0]}, "builder": r0.get("builder"),
               "builds": [{"optimization": r0["job"]["config"] if "config" in r0["job"] else "P", "variant": "analyst_copy_no_pdb",
                           "artifact": {"sha256": a.exe_sha}}],
               "note": "re-shaped from %s to the GCC builder's receipt layout (stage5_tiers_pe.py)" % a.receipt}
    (work / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    head, pairs, nts = read_pairs_gz(a.pairs)
    _h2, aw_pairs, aw_nts = read_pairs_gz(a.pairs_as_written)
    tags = {p["dwarf_function_id"]: p for p in pairs}
    views = {
        "final_full": pairs,
        "final_selection": [{**p, "candidates": [c for c in p["candidates"] if c.get("in_selection")]} for p in pairs],
        "as_written": aw_pairs,
    }
    inv = {}
    for line in open(a.inventory, encoding="utf-8"):
        d = json.loads(line)
        inv[d["function_id"]] = d["inventory_route"]
    oracle_meta = {}
    of = json.loads((Path(a.oracle_dir) / "oracle_functions.json").read_text(encoding="utf-8"))
    for f in of["functions"]:
        oracle_meta[f["function_id"]] = {"origin": f.get("origin"), "funclet": f["pdb"]["funclet_of"] is not None,
                                         "folded": f["pdb"]["folded_group_rva"] is not None, "verdict": f["verdict"],
                                         "no_line_rows_kind": f.get("no_line_rows_kind")}
    del of
    rows_by_view, reports = {}, {}
    for v in VIEWS:
        adir = work / "alignment" / v
        adir.mkdir(parents=True, exist_ok=True)
        (adir / "alignment_pairs.json").write_text(json.dumps({"binary_sha256": a.exe_sha, "pairs": views[v],
                                                               "non_targets": aw_nts if v == "as_written" else nts}), encoding="utf-8")
        (adir / "alignment_report.json").write_text(json.dumps({"binary_sha256": a.exe_sha, "view": v,
                                                                "source": a.pairs_as_written if v == "as_written" else a.pairs}), encoding="utf-8")
        rep, rows, _vars = run_join_oracles_ghidra(oracle_dir=Path(a.oracle_dir), alignment_dir=adir, ghidra_dir=Path(a.ghidra_dir),
                                                   receipt_path=work / "build_receipt.json", binary_sha256=a.exe_sha,
                                                   output_dir=work / "join" / v)
        rows_by_view[v] = {r.dwarf_function_id: r for r in rows}
        reports[v] = rep
        (adir / "alignment_pairs.json").unlink()        # large; the source files are hashed in the summary
    # ---- one tagged table
    summ = {v: collections.defaultdict(collections.Counter) for v in VIEWS}
    with open(work / "tiers_tagged.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for fid in sorted(rows_by_view["final_full"]):
            m = oracle_meta.get(fid, {})
            t = tags.get(fid, {}).get("tags", {})
            out = {"dwarf_function_id": fid, "origin": m.get("origin"), "oracle_verdict": m.get("verdict"),
                   "is_funclet": m.get("funclet"), "folded": m.get("folded"), "name_agrees": t.get("name_agrees"),
                   "align_changed_by": tags.get(fid, {}).get("changed_by")}
            for v in VIEWS:
                r = rows_by_view[v].get(fid)
                if r is None:
                    continue
                out[v] = {"tier": r.confidence_tier, "hc": r.is_high_confidence, "hc_reject_reason": r.hc_reject_reason,
                          "match_kind": r.ghidra_match_kind, "align_verdict": r.align_verdict,
                          "align_n_candidates": r.align_n_candidates, "exclusion_reason": r.exclusion_reason,
                          "eligible_for_gold": r.eligible_for_gold, "ghidra_inventory_route": inv.get(r.ghidra_func_id) if r.ghidra_func_id else None,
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
    summary = {"tag": a.tag, "exe_sha256": a.exe_sha, "views": {}}
    for v in VIEWS:
        summary["views"][v] = {k: {"%s | %s" % kk: n for kk, n in sorted(c.items())} for k, c in summ[v].items()}
        rep = reports[v]
        summary["views"][v]["join_report_invariant_violations"] = len(getattr(rep, "invariant_violations", None) or [])
    (work / "stage5_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({v: {k: summary["views"][v][k] for k in ("tier",)} for v in VIEWS}, indent=1))


if __name__ == "__main__":
    main()
