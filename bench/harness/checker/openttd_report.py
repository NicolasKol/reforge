"""Truth-free tables for the OpenTTD stage (verdicts by matcher step, size bin, code class; reasons; time),
plus the grader's counts per verdict from the consultation log.

python openttd_report.py <data/openttd> <set> [<set> ...]  -> markdown on stdout
"""
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

V = ["PROVED", "BOUNDED", "REFUTED", "GAVE_UP", "UNSUPPORTED"]


def md(h, rows):
    return "\n".join(["| " + " | ".join(map(str, h)) + " |", "|" + "---|" * len(h)] + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def norm(r):
    r = r or ""
    r = re.sub(r"0x[0-9a-f]+", "#", r)
    r = re.sub(r"\d+", "N", r)
    return r[:90]


def main():
    d = Path(sys.argv[1])
    out = []
    for s in sys.argv[2:]:
        recs = [json.loads(p.read_text()) for p in sorted((d / "runs" / s / "records").glob("*.json"))]
        out.append(f"\n### {s}: {len(recs)} pairs (measured)\n")
        for title, key in (("code class (truth-free)", "code"), ("matcher step", "step"), ("size bin (instructions)", "size_bin")):
            c = defaultdict(Counter)
            for r in recs:
                c[r["route_info"][key]][r["verdict"]] += 1
            rows = [[k, sum(c[k].values())] + [c[k][v] for v in V] for k in sorted(c)]
            rows.append(["all", len(recs)] + [sum(c[k][v] for k in c) for v in V])
            out.append(f"\nBy {title}:\n\n" + md([title, "n"] + V, rows))
        rc = Counter((r["verdict"], norm(r.get("reason"))) for r in recs if r["verdict"] in ("GAVE_UP", "UNSUPPORTED"))
        out.append("\nGive-up reasons:\n\n" + md(["verdict", "reason", "n"], [[a, b, n] for (a, b), n in rc.most_common(20)]))
        t = defaultdict(list)
        for r in recs:
            t[r["verdict"]].append(r.get("time_s") or r.get("wall_s") or 0)
        out.append("\nChecker time per pair (s):\n\n" + md(["verdict", "n", "median", "max", "total h"],
                   [[v, len(t[v]), f"{statistics.median(t[v]):.1f}", f"{max(t[v]):.1f}", f"{sum(t[v]) / 3600:.2f}"] for v in V if t[v]]))
    log = d / "grader_consultations.jsonl"
    if log.exists():
        out.append("\n### Grader consultations\n")
        for ln in open(log, encoding="utf-8"):
            x = json.loads(ln)
            out.append(f"\n#{x['n']} {x['time']} {x['label']} ({x['set']}, evidence {x['evidence']}):\n")
            for k, kd in (x["raw"].get("kinds") or {}).items():
                rows = []
                for route, g in sorted(kd.get("by_route", {}).items()):
                    rows.append([route, json.dumps({a: b for a, b in g.items() if isinstance(b, int)})])
                out.append(md(["route", "grades"], rows))
                rows = []
                for ev, g in sorted(kd.get("by_evidence", {}).items()):
                    rows.append([ev, json.dumps({a: b for a, b in g.items() if isinstance(b, int)})])
                if rows:
                    out.append("\n" + md(["evidence", "grades"], rows))
    print("\n".join(out))


if __name__ == "__main__":
    main()
