"""
check_alignment.py - read-only checks and summary of a join_v3 alignment run (align-msvc-v0.3.0).

    python -m bench.harness.align.check_alignment --project godot --inputs <align dir> [--out <json>]

Reports, from the run's own files only:
  * step verdicts per view (as_written, D2, D1, D3, D4, D5, D6) for all targets and per origin;
  * invariants (each must hold; violations are counted and the first ones listed):
      I1 one pair per target, ids unique;            I2 pairs == oracle ACCEPT+WARN records;
      I3 final verdict == the D6 step verdict;        I4 MATCH => reason UNIQUE_BEST, overlap >= 0.7, no near tie;
      I5 AMBIGUOUS => >= 1 near tie;                  I6 NO_CANDIDATES => no candidate;
      I7 MATCH/AMBIGUOUS best id is one of the pair's candidates;
      I8 alignment_hc / alignment_hc_selection => MATCH;
      I9 replica-group members in replica_groups.jsonl.gz == ts_functions_indexed; group count == report;
      I10 no TU without an origin map;
  * path resolution: every line-row file of a target record classified as (in an origin map | excluded prefix |
    neither), with the records and line rows behind the "neither" files.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
from pathlib import Path

from join_pdb_ts.join_v3 import VIEWS, iter_json_array, _is_excluded_path
from oracle_ts_cpp.project import get as get_project


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--inputs", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    P = get_project(a.project)
    inp = a.inputs
    rep = json.loads((inp / "join_v3" / "alignment_report.json").read_text(encoding="utf-8"))
    ora_rep = json.loads((inp / "oracle_pdb_lines" / "oracle_report.json").read_text(encoding="utf-8"))
    prefixes = tuple(ora_rep["excluded_path_prefixes"])
    pairs = json.load(gzip.open(inp / "join_v3" / "alignment_pairs.json.gz", "rt", encoding="utf-8"))["pairs"]

    viol = collections.defaultdict(list)

    def bad(k, x):
        viol[k].append(x) if len(viol[k]) < 5 else viol[k].append(None)

    ids = [p["dwarf_function_id"] for p in pairs]
    if len(set(ids)) != len(ids):
        bad("I1", "duplicate ids: %d" % (len(ids) - len(set(ids))))
    fc = ora_rep["function_counts"]
    if len(pairs) != fc["accept"] + fc["warn"]:
        bad("I2", "pairs %d != accept+warn %d" % (len(pairs), fc["accept"] + fc["warn"]))
    steps = {v: collections.Counter() for v in VIEWS}
    steps_origin = {v: collections.Counter() for v in VIEWS}
    hc = collections.Counter()
    for p in pairs:
        i = p["dwarf_function_id"]
        for v in VIEWS:
            steps[v][p["step_verdicts"][v]] += 1
            steps_origin[v][(p["pdb_origin"], p["step_verdicts"][v])] += 1
        if p["verdict"] != p["step_verdicts"]["D6"]:
            bad("I3", i)
        cids = {c["ts_func_id"] for c in p["candidates"]}
        if p["verdict"] == "MATCH" and not ("UNIQUE_BEST" in p["reasons"] and p["overlap_ratio"] >= 0.7 and not p["n_near_ties"]):
            bad("I4", i)
        if p["verdict"] == "AMBIGUOUS" and not p["n_near_ties"]:
            bad("I5", i)
        if "NO_CANDIDATES" in p["reasons"] and p["candidates"]:
            bad("I6", i)
        if p["verdict"] in ("MATCH", "AMBIGUOUS") and p["best_ts_func_id"] not in cids:
            bad("I7", i)
        t = p["tags"]
        for f in ("alignment_hc", "alignment_hc_selection", "single_candidate", "single_candidate_selection"):
            if t.get(f):
                hc[f] += 1
                if f.startswith("alignment_hc") and p["verdict"] != "MATCH":
                    bad("I8", i)
    n_members = n_groups = 0
    with gzip.open(inp / "join_v3" / "replica_groups.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            n_groups += 1
            n_members += len(json.loads(line)["members"])
    if n_members != rep["ts_functions_indexed"] or n_groups != rep["replica_groups"]:
        bad("I9", "members %d vs indexed %d; groups %d vs %d" % (n_members, rep["ts_functions_indexed"], n_groups, rep["replica_groups"]))
    if rep["origin_map_missing_tus"]:
        bad("I10", rep["origin_map_missing_tus"][:5])
    del pairs

    # ---- path resolution
    map_paths = set()
    with gzip.open(inp / "origin_maps.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            for p in r["paths"]:
                map_paths.add(P.path_norm(p, r.get("cwd")))
    files = collections.Counter()
    rec_by_file = collections.Counter()
    for df in iter_json_array(inp / "oracle_pdb_lines" / "oracle_functions.json", "functions"):
        if df["verdict"] not in ("ACCEPT", "WARN"):
            continue
        seen = set()
        for row in df["line_rows"]:
            files[row["file"]] += row["count"]
            seen.add(row["file"])
        for fl in seen:
            rec_by_file[fl] += 1
    cls = collections.Counter()
    cls_rows = collections.Counter()
    neither = []
    for fl, n in files.items():
        k = "in_origin_map" if fl in map_paths else ("excluded_prefix" if _is_excluded_path(fl, prefixes) else "neither")
        cls[k] += 1
        cls_rows[k] += n
        if k == "neither":
            neither.append((n, rec_by_file[fl], fl))
    neither.sort(reverse=True)
    out = {"targets": sum(steps["D6"].values()),
           "step_verdicts": {v: dict(steps[v]) for v in VIEWS},
           "step_verdicts_by_origin": {v: {"%s %s" % k: n for k, n in sorted(steps_origin[v].items())} for v in VIEWS},
           "flag_counts": dict(hc), "replica_groups": n_groups, "replica_members": n_members,
           "invariants": {k: {"violations": len(viol.get(k, [])), "first": [x for x in viol.get(k, []) if x][:5]}
                          for k in ("I1", "I2", "I3", "I4", "I5", "I6", "I7", "I8", "I9", "I10")},
           "line_row_files": {"files": dict(cls), "line_rows": dict(cls_rows),
                              "neither_top": [{"rows": n, "records": r, "file": f} for n, r, f in neither[:25]],
                              "neither_records_sum": sum(r for _, r, _ in neither)}}
    s = json.dumps(out, indent=1)
    if a.out:
        a.out.write_text(s, encoding="utf-8")
    print(s)


if __name__ == "__main__":
    main()
