"""Budget curve on the fixed 100-pair sample (PROOF_BUDGET.md part 2): one limit varied (time), 700 MB, 20 s solver
limit, 2 pairs at once, checker_v03 through measure_v03.py.

python curve_report.py <data> [--arms c60 c180 c600] [--diag-classes diag/classes.json]   -> markdown on stdout

Tables:
  1. verdicts per arm (same 100 pairs) and in run 2 (60 s, variable load) for the same pairs
  2. load effect: pairs decided in c60 that run 2 gave up on (same budget, different load)
  3. reach against CPU time: from the longest arm's records, a pair counts as decided at CPU budget T if that arm
     decided it with cpu_s <= T (measured CPU, not the wall-clock limit the checker enforced)
  4. why pairs still give up, per arm (reason of the record; solver time-outs are the unchanged 20 s per query)
  5. error indicators of newly decided pairs vs pairs decided at 60 s (truth by construction; native cross-checks)
  6. reach by run-2 cause, size and construct
"""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

V = ["PROVED", "BOUNDED", "REFUTED", "GAVE_UP", "UNSUPPORTED"]
SAME = ("same", "same(TCE)", "same(identical code)")


def rid(p):
    return hashlib.sha1(p.encode()).hexdigest()[:16]


def md(h, rows):
    return "\n".join(["| " + " | ".join(map(str, h)) + " |", "|" + "---|" * len(h)] + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def cause(reason):
    x = reason or ""
    for k, c in (("hard-kill", "kill (budget + 20 s)"), ("budget:memory", "memory 700 MB"), ("rc=-9", "memory (OOM kill)"),
                 ("budget:time during exploration", "time (exploration)"), ("budget:time during comparison", "time (comparison)"),
                 ("solver timeout", "solver 20 s per query"), ("no completed path", "no path within bound"), ("vacuous", "vacuous")):
        if k in x:
            return c
    return x[:40] or "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("--arms", nargs="+", default=["c60", "c180", "c600"])
    a = ap.parse_args()
    d = Path(a.data)
    ids = [json.loads(l)["pair_id"] for l in open(d / "pairs" / "c60.jsonl")]
    meta = {r["pair_id"]: r for r in csv.DictReader(open(d / "report" / "run2" / "outcomes.csv"))}
    strata = {p: c for c, p in json.load(open(d / "pairs" / "curve100_strata.json"))}

    def load(folder):
        out = {}
        for p in ids:
            f = d / "runs" / folder / "records" / (rid(p) + ".json")
            if f.exists():
                out[p] = json.loads(f.read_text())
        return out
    run2 = load("run2")
    arms = [(x, load(x)) for x in a.arms]
    out = []
    rows = [["run 2 (60 s, variable load)", len(run2)] + [sum(r["verdict"] == v for r in run2.values()) for v in V]]
    for name, recs in arms:
        rows.append([name, len(recs)] + [sum(r["verdict"] == v for r in recs.values()) for v in V])
    out.append("### Verdicts on the 100-pair sample\n\n" + md(["run", "records", *V], rows))
    c60 = dict(arms[0][1]) if arms else {}
    dec = ("PROVED", "BOUNDED", "REFUTED")
    le = [p for p, r in c60.items() if r["verdict"] in dec]
    out.append(f"\n**Load effect at the same 60 s budget:** {len(le)} of {len(c60)} pairs that run 2 gave up on are decided "
               f"at fixed concurrency 2 (measured). CPU time of those: " +
               ", ".join(f"{c60[p].get('cpu_s')}" for p in le[:20]))
    # CPU curve from the longest arm with records
    longest = next(((n, r) for n, r in reversed(arms) if r), None)
    if longest:
        n, recs = longest
        T = [10, 30, 60, 120, 180, 300, 600]
        tr = [[t, sum(1 for r in recs.values() if r["verdict"] in dec and (r.get("cpu_s") or 1e9) <= t)] for t in T]
        out.append(f"\n### Reach against CPU time (from {n}, {len(recs)} of 100 pairs run)\n\n" +
                   md(["CPU-time budget (s)", "decided (PROVED + BOUNDED + REFUTED)"], tr))
    for name, recs in arms:
        c = Counter(cause(r.get("reason")) for r in recs.values() if r["verdict"] in ("GAVE_UP", "UNSUPPORTED"))
        out.append(f"\n### {name}: why pairs still give up\n\n" + md(["cause", "pairs"], c.most_common()))
    # error indicators
    def err(recs):
        same = [r for r in recs if r.get("truth") in SAME and r["verdict"] in dec]
        diff = [r for r in recs if r.get("truth") == "different" and r["verdict"] in dec]
        ref = [r for r in recs if r["verdict"] == "REFUTED"]
        acc = [r for r in recs if r["verdict"] in ("PROVED", "BOUNDED")]
        return [f"{sum(r['verdict'] == 'REFUTED' for r in same)} / {len(same)}", f"{sum(r['verdict'] == 'PROVED' for r in diff)} / {len(diff)}",
                f"{sum(r['verdict'] == 'BOUNDED' for r in diff)} / {len(diff)}",
                f"{sum(bool((r.get('replay') or {}).get('confirmed')) for r in ref)} / {len(ref)}",
                f"{sum(bool((r.get('fuzz') or {}).get('differ')) for r in acc)} / {len(acc)}"]
    er = []
    prev = set()
    for name, recs in arms:
        newly = [r for p, r in recs.items() if r["verdict"] in dec and p not in prev]
        er.append([f"decided first in {name}", len(newly)] + err(newly))
        prev |= {p for p, r in recs.items() if r["verdict"] in dec}
    out.append("\n### Error indicators of pairs decided first at each budget (run 2's decided pairs: see PROOF_BENCHMARK 5.3a)\n\n" +
               md(["pairs", "n", "REFUTED on same", "PROVED on different", "BOUNDED on different", "refutations confirmed natively",
                   "accepted with a native difference"], er))
    # by stratum
    for title, keyf in (("run-2 cause", lambda p: strata.get(p, "?")), ("size", lambda p: meta[p]["size"]),
                        ("construct", lambda p: meta[p]["constructs"].split(";"))):
        tab = defaultdict(lambda: [0] * (len(arms) + 1))
        for p in ids:
            ks = keyf(p)
            for k in (ks if isinstance(ks, list) else [ks]):
                tab[k][0] += 1
                for i, (name, recs) in enumerate(arms):
                    tab[k][i + 1] += recs.get(p, {}).get("verdict") in dec
        out.append(f"\n### Decided by {title}\n\n" + md([title, "pairs"] + [n for n, _ in arms], [[k] + v for k, v in sorted(tab.items())]))
    # load / concurrency actually seen
    for name, recs in arms:
        cs = Counter((r.get("concurrency") or {}).get("start") for r in recs.values())
        ld = [((r.get("concurrency") or {}).get("vm_load1_start") or 0) for r in recs.values()]
        if recs:
            out.append(f"\n{name}: concurrency at start {dict(cs)}; VM load (1 min) at start median {sorted(ld)[len(ld) // 2]}, max {max(ld)}")
    print("\n".join(out))


if __name__ == "__main__":
    main()
