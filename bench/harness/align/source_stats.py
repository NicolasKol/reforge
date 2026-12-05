"""
source_stats.py - source-side measurements from the per-TU records (read-only): where the parse errors are,
which function definitions exist where, and the "functions written" census.

    python source_stats.py --release 15.3 --config P --out <json>

Origin of a node = the (path, line) of the first .i line of its span that has a non-synthetic origin
(join_dwarf_ts's origin map, paths normalised).  'project' = not under an excluded prefix.
A source function definition is identified by (path, line, column-free) of its first origin and its kind;
replicas of one definition in several TUs (by #include) count once.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import gzip
import json

from oracle_ts_cpp.common import SCRATCH, norm_path, out_dir


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    base = out_dir(a.release, a.config)
    prefixes = tuple(json.loads((base / "oracle_pdb_lines" / "oracle_report.json").read_text(encoding="utf-8"))["excluded_path_prefixes"])
    work = SCRATCH / ("%s_%s" % (a.release, a.config)) / "tu"
    err_by_place = collections.Counter()
    tu_rows = []
    defs = collections.Counter()
    written = {}           # (path, line, kind) -> {"tus": n, "root": bool any, "in_err": bool any}
    err_func = collections.Counter()
    for p in sorted(work.glob("*.json.gz")):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            r = json.load(f)
        if r.get("status") != "OK":
            tu_rows.append({"tu": r["stem"], "status": r.get("status")})
            continue
        om = r["origin"]
        paths = [norm_path(x) for x in om["paths"]]
        excl = [any(x.startswith(pp) for pp in prefixes if not pp.startswith("<")) for x in paths]
        segs = om["segments"]
        starts = [s[0] for s in segs]

        def origin(line):
            i = bisect.bisect_right(starts, line) - 1
            if i >= 0 and segs[i][0] <= line <= segs[i][1]:
                return segs[i][2], segs[i][3] + line - segs[i][0]
            return None

        def first_origin(lo, hi):
            i = max(bisect.bisect_right(starts, lo) - 1, 0)
            for k in range(i, len(segs)):
                s = segs[k]
                if s[0] > hi:
                    return None
                if s[1] >= lo:
                    return s[2], s[3] + max(lo, s[0]) - s[0]
            return None

        n_proj = n_excl = n_none = 0
        for line, col, msg in r["parse_errors"]:
            o = origin(line)
            if o is None:
                n_none += 1
            elif excl[o[0]]:
                n_excl += 1
            else:
                n_proj += 1
        err_by_place["in excluded headers (toolset, SDK, vcpkg)"] += n_excl
        err_by_place["in project files"] += n_proj
        err_by_place["on lines without origin"] += n_none
        nf_root = nf_root_err = 0
        for fn in r["functions"]:
            fo = first_origin(fn["start_line"], fn["end_line"])
            place = "none" if fo is None else ("excluded" if excl[fo[0]] else "project")
            loc = "root" if fn["is_root_child"] else "nested"
            defs[(fn["kind"], loc, place)] += 1
            if fn["in_error_subtree"]:
                defs[(fn["kind"], "inside_ERROR_node", place)] += 1
            if fn["n_parse_errors_in_span"]:
                err_func[(fn["kind"], loc, place)] += 1
            if fn["kind"] == "function_definition" and fn["is_root_child"]:
                nf_root += 1
                nf_root_err += fn["n_parse_errors_in_span"] > 0
            if place == "project":
                key = (paths[fo[0]], fo[1], fn["kind"])
                w = written.get(key)
                if w is None:
                    written[key] = w = {"tus": 0, "root": False, "named_c": False}
                w["tus"] += 1
                w["root"] |= fn["is_root_child"]
                w["named_c"] |= fn["name_c"] is not None
        tu_rows.append({"tu": r["tu_path"], "i_bytes": r["i_bytes"], "n_parse_errors": len(r["parse_errors"]),
                        "errors_project": n_proj, "errors_excluded": n_excl, "errors_no_origin": n_none,
                        "n_func_defs_root": nf_root, "n_func_defs_root_with_error_in_span": nf_root_err,
                        "n_nodes_all": len(r["functions"])})
    ok = [t for t in tu_rows if "n_parse_errors" in t]
    srt = sorted(t["n_parse_errors"] for t in ok)
    proj_srt = sorted(t["errors_project"] for t in ok)
    q = lambda s, x: s[min(len(s) - 1, int(x * len(s)))] if s else None
    wk = collections.Counter()
    for (path, line, kind), w in written.items():
        wk[kind] += 1
        wk[kind + (" reachable as a root child in >=1 TU" if w["root"] else " never a root child")] += 1
        wk[kind + (" in >1 TU (header)" if w["tus"] > 1 else " in 1 TU")] += 1
    res = {"tus": len(tu_rows), "tus_ok": len(ok), "tus_with_errors": sum(1 for t in ok if t["n_parse_errors"]),
           "tus_with_errors_in_project_files": sum(1 for t in ok if t["errors_project"]),
           "errors_total": sum(srt), "errors_per_tu": {"min": srt[0], "median": q(srt, .5), "p90": q(srt, .9), "max": srt[-1]},
           "project_errors_per_tu": {"min": proj_srt[0], "median": q(proj_srt, .5), "p90": q(proj_srt, .9), "max": proj_srt[-1]},
           "errors_by_place": dict(err_by_place),
           "definition_nodes_by_kind_location_place": {" / ".join(k): v for k, v in sorted(defs.items())},
           "definition_nodes_with_error_in_span": {" / ".join(k): v for k, v in sorted(err_func.items())},
           "functions_written_project_distinct": dict(wk), "per_tu": tu_rows}
    open(a.out, "w", encoding="utf-8").write(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "per_tu"}, indent=1))


if __name__ == "__main__":
    main()
