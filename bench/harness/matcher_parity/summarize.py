"""
summarize.py - Rust pilot: markdown tables from parity.jsonl and the per-pair profile files (profile_py.json,
profile_rs.json). Reads only the pilot's own outputs.

    python -X utf8 -B summarize.py <parity root> [<more parity roots> ...] > tables.md
"""
import json
import sys
from pathlib import Path


def load_rows(roots):
    rows = []
    for r in roots:
        for l in open(Path(r) / "parity.jsonl", encoding="utf-8"):
            j = json.loads(l)
            j["_root"] = r
            rows.append(j)
    return rows


def prof(root, which, pair):
    p = Path(root) / which / pair / ("profile_%s.json" % which)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def phase_groups(pr):
    ph = dict(pr["phases_s"])
    steps = pr["steps"]
    g = {"load + side build": ph.get("load_old_pickle", 0) + ph.get("load_new_pickle", 0) + ph.get("side_old", 0)
         + ph.get("side_new", 0) + ph.get("load_side_old", 0) + ph.get("load_side_new", 0),
         "write": sum(v for k, v in ph.items() if k.startswith("write_"))}
    for var in ("full", "noO", "fuzzy_alone"):
        for s in steps:
            if s["variant"] == var:
                g["%s:%s" % (var, s["step"])] = g.get("%s:%s" % (var, s["step"]), 0) + s["s"]
        # claim-row building etc. inside matcher_<var> not covered by the steps and evidence
        inner = sum(s["s"] for s in steps if s["variant"] == var)
        g["%s:other" % var] = max(0.0, ph.get("matcher_" + var, 0) - inner)
    g["total"] = pr["total_s"]
    return g


def main():
    roots = sys.argv[1:]
    rows = [r for r in load_rows(roots) if not r.get("skipped")]
    print("## Parity\n")
    print("| pair | functions old / new | rows compared (6 files) | bytes equal | sets equal |")
    print("|---|---|---|---|---|")
    for r in rows:
        pr = prof(r["_root"], "rs", r["pair"])
        nrows = sum(v.get("rows_py", 0) for v in r["parity"].values())
        fn = "%s / %s" % ("{:,}".format(pr["functions_old"]), "{:,}".format(pr["functions_new"])) if pr else "?"
        print("| %s | %s | %s | %s | %s |" % (r["pair"], fn, "{:,}".format(nrows), r["all_bytes_equal"], r["all_sets_equal"]))
    print("\n## Speed and memory (same harness: capped_run2.py, one run at a time)\n")
    print("| pair | Python wall s (harness) | Rust wall s (harness) | speed-up | Python in-process s | Rust in-process s | "
          "Python matcher phases s | Rust matcher phases s | matcher speed-up | Python peak job GB | Rust peak job GB |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        pp, pr = prof(r.get("py_root") or r["_root"], "py", r["pair"]), prof(r["_root"], "rs", r["pair"])
        py, rs = r.get("py_run") or {}, r["rs_run"]
        if not pp or not pr:
            continue
        mp = sum(v for k, v in pp["phases_s"] if k.startswith("matcher_"))
        mr = sum(v for k, v in pr["phases_s"] if k.startswith("matcher_"))
        print("| %s | %.0f | %.0f | %.1f× | %.1f | %.2f | %.1f | %.2f | %.0f× | %.2f | %.2f |" % (
            r["pair"], py["wall_s"], rs["wall_s"], py["wall_s"] / max(rs["wall_s"], 0.1), pp["total_s"], pr["total_s"],
            mp, mr, mp / max(mr, 1e-3), py["peak_job_gb"], rs["peak_job_gb"]))
    print("\n## Where the time goes (sum over the listed pairs, seconds)\n")
    keys = None
    agg = {"py": {}, "rs": {}}
    for r in rows:
        for w in ("py", "rs"):
            p = prof((r.get("py_root") or r["_root"]) if w == "py" else r["_root"], w, r["pair"])
            if not p:
                continue
            for k, v in phase_groups(p).items():
                agg[w][k] = agg[w].get(k, 0) + v
    keys = sorted(set(agg["py"]) | set(agg["rs"]), key=lambda k: (k == "total", k))
    print("| phase | Python s | share | Rust s | share |")
    print("|---|---|---|---|---|")
    for k in keys:
        a, b = agg["py"].get(k, 0), agg["rs"].get(k, 0)
        print("| %s | %.2f | %.1f %% | %.3f | %.1f %% |" % (k, a, 100 * a / max(agg["py"]["total"], 1e-9), b,
                                                       100 * b / max(agg["rs"]["total"], 1e-9)))


if __name__ == "__main__":
    main()
