"""Verdict transitions between two runs of the same pair set (run 1 = frozen reference).

python compare_runs.py <data> <run1 set> <run2 set> [--only ids.txt]  -> markdown on stdout, <data>/report/compare_<r1>_<r2>.csv

Each changed pair is attributed (inferred, from what the run-2 record shows) to the checker change that can
explain it, in this order:
  vacuous rule         run-2 reason 'vacuous: every path faults on both sides'
  division trap        a run-2 side recorded an Ijk_SigFPE exit or a possible division trap
  model writes / heap  a side hooks memset, memcpy, malloc, calloc, realloc or free (written-byte recording and
                       heap comparison on written bytes changed together for these)
  budget / timing      run-1 or run-2 verdict is a time-limited GAVE_UP (time, hard kill, solver time-out):
                       concurrency differed (8 vs 4 pairs at once)
  other                none of the above
Changes of the native cross-check outcome on unchanged verdicts are counted separately.
"""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

ORDER = ["PROVED", "BOUNDED", "REFUTED", "GAVE_UP", "UNSUPPORTED", "SKIPPED"]
RANK = {"PROVED": 0, "BOUNDED": 0, "REFUTED": 0, "GAVE_UP": 1, "UNSUPPORTED": 1, "SKIPPED": 1}
SAME = ("same", "same(TCE)", "same(identical code)")


def rid(pid):
    return hashlib.sha1(pid.encode()).hexdigest()[:16]


def timelimited(r):
    x = r.get("reason") or ""
    return r["verdict"] == "GAVE_UP" and any(k in x for k in ("budget:time", "hard-kill", "solver timeout"))


def attribute(r1, r2):
    if "vacuous" in (r2.get("reason") or ""):
        return "vacuous rule"
    faults = " ".join(" ".join(sd.get("faults", [])) for sd in (r2.get("sides") or {}).values())
    if "SigFPE" in faults or "division trap" in faults:
        return "division trap"
    models = set()
    for sd in (r1.get("sides") or {}).values():
        models |= set((sd.get("models") or {}).keys())
    if timelimited(r1) or timelimited(r2):
        return "budget / timing"
    if models & {"memset", "memcpy", "malloc", "calloc", "realloc", "free"}:
        return "model writes / heap"
    return "other"


def direction(r1, r2, truth):
    v1, v2 = r1["verdict"], r2["verdict"]
    if truth in SAME:
        good = {"PROVED": 2, "BOUNDED": 1, "REFUTED": -1}
    else:
        good = {"REFUTED": 2, "BOUNDED": -1, "PROVED": -2}
    g1, g2 = good.get(v1, 0), good.get(v2, 0)
    return "better" if g2 > g1 else ("worse" if g2 < g1 else "neutral")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("run1")
    ap.add_argument("run2")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    d = Path(a.data)
    only = {l.strip() for l in open(a.only)} if a.only else None
    trans = defaultdict(Counter)
    attr = Counter()
    rows = []
    xchk = Counter()
    n = 0
    for p in sorted((d / "runs" / a.run2 / "records").glob("*.json")):
        r2 = json.loads(p.read_text())
        if only is not None and r2["pair_id"] not in only:
            continue
        q = d / "runs" / a.run1 / "records" / p.name
        if not q.exists():
            continue
        r1 = json.loads(q.read_text())
        n += 1
        truth = r1.get("truth")
        v1, v2 = r1["verdict"], r2["verdict"]
        trans[(r1.get("family"), "same" if truth in SAME else "different")][(v1, v2)] += 1
        if v1 != v2:
            at = attribute(r1, r2)
            dr = direction(r1, r2, truth)
            attr[(at, dr)] += 1
            rows.append([r1["pair_id"], truth, v1, v2, at, dr, r1.get("reason"), r2.get("reason")])
        else:
            c1 = (r1.get("replay") or {}).get("confirmed"), bool((r1.get("fuzz") or {}).get("differ"))
            c2 = (r2.get("replay") or {}).get("confirmed"), bool((r2.get("fuzz") or {}).get("differ"))
            if c1 != c2:
                xchk[(v1, "replay confirmed" if c1[0] != c2[0] else "fuzz difference", f"{c1} -> {c2}")] += 1
    out = [f"Pairs compared: {n} (measured).\n", "\n### Verdict transitions (run 1 -> run 2), changed pairs only\n",
           "| family / truth | run 1 | run 2 | n |", "|---|---|---|---|"]
    for k in sorted(trans, key=str):
        for (v1, v2), c in sorted(trans[k].items(), key=lambda x: (ORDER.index(x[0][0]), ORDER.index(x[0][1]))):
            if v1 != v2:
                out.append(f"| {k[0]} / {k[1]} | {v1} | {v2} | {c} |")
    unchanged = sum(c for t in trans.values() for (v1, v2), c in t.items() if v1 == v2)
    out.append(f"\nUnchanged verdicts: {unchanged} of {n}.\n")
    out += ["\n### Changed verdicts by attributed cause and direction (attribution inferred)\n",
            "| cause | better | neutral | worse |", "|---|---|---|---|"]
    for cause in sorted({c for c, _ in attr}):
        out.append(f"| {cause} | {attr[(cause, 'better')]} | {attr[(cause, 'neutral')]} | {attr[(cause, 'worse')]} |")
    out += ["\n'better' = closer to the truth by construction (same: PROVED > BOUNDED > GAVE_UP/UNSUPPORTED > REFUTED; "
            "different: REFUTED > GAVE_UP/UNSUPPORTED > BOUNDED > PROVED).\n",
            "\n### Cross-check outcome changed while the verdict stayed\n", "| verdict | which | change | n |", "|---|---|---|---|"]
    for (v, w, ch), c in sorted(xchk.items(), key=str):
        out.append(f"| {v} | {w} | {ch} | {c} |")
    print("\n".join(out))
    with open(d / "report" / f"compare_{a.run1}_{a.run2}.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["pair_id", "truth", "run1", "run2", "cause", "direction", "run1_reason", "run2_reason"])
        w.writerows(rows)


if __name__ == "__main__":
    main()
