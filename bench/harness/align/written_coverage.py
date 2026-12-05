"""
written_coverage.py - "functions written" vs "functions found in the binary", from a join run (read-only).

    python written_coverage.py --release 15.3 --config P --run <join dir> --out <json>

Source identity of a TS function = (normalised path, line) of the first .i line of its span with an origin
(same rule as source_stats.py), plus its kind; replicas of one definition in several TUs are one identity.
Denominator: every project-file identity among the TS functions of the run's variant (oracle_ts_functions).
Numerator: identities that are the best candidate of >=1 MATCH pair (several PDB records may share one:
folding, funclets, template instantiations).
"""
from __future__ import annotations

import argparse
import bisect
import collections
import gzip
import json

from join_pdb_ts.analyze import iter_pairs
from oracle_ts_cpp.common import norm_path, out_dir
from join_pdb_ts.join_pdb_ts import iter_ts_functions


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    base = out_dir(a.release, a.config)
    rep = json.loads((base / "join" / a.run / "alignment_report.json").read_text(encoding="utf-8"))
    prefixes = [p for p in rep["excluded_path_prefixes"] if not p.startswith("<")]
    maps = {}
    with gzip.open(base / "origin_maps.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            paths = [norm_path(p) for p in r["paths"]]
            maps[r["tu_path"]] = ([s[0] for s in r["segments"]], r["segments"], paths)

    def ident(tu_path, lo, hi):
        starts, segs, paths = maps[tu_path]
        i = max(bisect.bisect_right(starts, lo) - 1, 0)
        for k in range(i, len(segs)):
            s = segs[k]
            if s[0] > hi:
                return None
            if s[1] >= lo:
                return paths[s[2]], s[3] + max(lo, s[0]) - s[0]
        return None

    by_id = {}
    written = collections.Counter()
    for fn in iter_ts_functions(base / rep["variant"] / "oracle_ts" / "oracle_ts_functions.json.gz"):
        tp = fn["ts_func_id"].rsplit(":", 3)[0]
        o = ident(tp, fn["start_line"], fn["end_line"])
        if o is None or any(o[0].startswith(p) for p in prefixes):
            continue
        key = (o[0], o[1], fn.get("kind", "function_definition"))
        by_id[fn["ts_func_id"]] = key
    ids = set(by_id.values())
    for k in ids:
        written[k[2]] += 1
    found = collections.defaultdict(set)
    recs_per = collections.Counter()
    for p in iter_pairs(base / "join" / a.run / "alignment_pairs.json.gz"):
        if p["verdict"] != "MATCH":
            continue
        k = by_id.get(p["best_ts_func_id"])
        if k is not None:
            found[k[2]].add(k)
            recs_per[k] += 1
    multi = collections.Counter(min(v, 5) for v in recs_per.values())
    res = {"run": a.run, "variant": rep["variant"],
           "written_distinct_project_definitions": dict(written),
           "found_by_a_MATCH": {k: len(v) for k, v in found.items()},
           "not_found_by_any_MATCH": {k: written[k] - len(found.get(k, ())) for k in written},
           "pdb_records_per_found_definition (5 = 5 or more)": dict(sorted(multi.items()))}
    open(a.out, "w", encoding="utf-8").write(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
