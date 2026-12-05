"""Correction numbers for PROOF_BENCHMARK.md (review areas A4-A8) from the existing run records; no new runs.

python repairs.py <data>   -> markdown on stdout

A4  false rejects by kind of 'same' pair: byte-identical function code (rebuild; rename / diff / TCE mutant with
    identical function bytes) vs code that really differs (other optimisation level; rename with changed bytes)
A5  PROVED on a different pair, per family (mutant vs unrelated function), raw and with the evidence of 5.4
A6  distinct functions and programs behind the errors; 95 % intervals by bootstrap over functions and over programs
    (resample whole functions / programs with all their pairs, 4,000 replicates, seed fixed)
A7  errors by function size (O0 symbol size)
A8  equivalent mutants that may hide among 'different' mutant pairs that were not accepted
"""
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

SAME = ("same", "same(TCE)", "same(identical code)")
DEC = ("PROVED", "BOUNDED", "REFUTED")


def md(h, rows):
    return "\n".join(["| " + " | ".join(map(str, h)) + " |", "|" + "---|" * len(h)] + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def pct(a, b):
    return f"{a} / {b} ({100 * a / b:.1f} %)" if b else "0 / 0"


def boot(rows, unit, num, den, reps=4000, seed=7):
    """95 % percentile interval of sum(num)/sum(den), resampling whole units."""
    by = defaultdict(list)
    for r in rows:
        by[unit(r)].append(r)
    keys = list(by)
    rng = random.Random(seed)
    vals = []
    for _ in range(reps):
        n = d = 0
        for _ in keys:
            for r in by[keys[rng.randrange(len(keys))]]:
                n += num(r)
                d += den(r)
        if d:
            vals.append(n / d)
    vals.sort()
    return f"{100 * vals[int(0.025 * len(vals))]:.1f}–{100 * vals[int(0.975 * len(vals)) - 1]:.1f} %", len(keys)


def main():
    d = Path(sys.argv[1])
    specs = {json.loads(l)["pair_id"]: json.loads(l) for l in open(d / "pairs" / "main.jsonl")}
    out = []
    ev = {}
    for f in ("equiv/evidence_a.jsonl", "equiv/evidence_b.jsonl"):
        for ln in open(d / f):
            x = json.loads(ln)
            nd = x["native_random_targeted"]["differ"] + ((x.get("native_grid") or {}).get("differ") or 0)
            ev[x["pair_id"]] = nd > 0
    for run, oc in (("run 1 (checker 0.1)", "report/main_firstpass/outcomes.csv"), ("run 2 (checker 0.3)", "report/run2/outcomes.csv")):
        rows = [r for r in csv.DictReader(open(d / oc)) if r["verdict"] != "SKIPPED"]
        for r in rows:
            s = specs[r["pair_id"]]
            r["fn"] = r["key"]
            r["prog"] = r["test"]
            if r["truth"] in SAME:
                ident = r["family"] == "rebuild" or bool(s.get("same_function_bytes"))
                r["kind"] = "identical function code" if ident else ("other optimisation level" if r["family"] == "xopt" else "rename, bytes changed")
        out.append(f"\n## {run}\n")
        # A4
        t = []
        for k in ("other optimisation level", "rename, bytes changed", "identical function code"):
            rs = [r for r in rows if r.get("kind") == k]
            dec = [r for r in rs if r["verdict"] in DEC]
            fr = [r for r in dec if r["verdict"] == "REFUTED"]
            ci, nf = boot(dec, lambda r: r["fn"], lambda r: r["verdict"] == "REFUTED", lambda r: 1) if dec else ("-", 0)
            t.append([k, len(rs), f"{len(dec)} ({100 * len(dec) / len(rs):.0f} %)" if rs else "0", pct(len(fr), len(dec)), ci,
                      len({r["fn"] for r in fr}), len({r["prog"] for r in fr})])
        out.append("**A4 false rejects by kind of 'same' pair**\n\n" + md(
            ["same pairs", "pairs", "decided", "REFUTED (false rejects by construction)", "95 % interval, bootstrap over functions",
             "distinct functions with a false reject", "programs"], t))
        # A5
        t = []
        for fam in ("mutant", "diff"):
            rs = [r for r in rows if r["family"] == fam and r["truth"] == "different"]
            dec = [r for r in rs if r["verdict"] in DEC]
            pr = [r for r in dec if r["verdict"] == "PROVED"]
            confd = [r for r in pr if ev.get(r["pair_id"]) is True]
            t.append([fam, len(rs), len(dec), pct(len(pr), len(dec)), f"{len(confd)} / {len(dec)}",
                      len({r["fn"] for r in pr})])
        out.append("\n**A5 PROVED on a different pair, per family** (confirmed different = a native difference in the 5.4 evidence)\n\n" + md(
            ["family", "different pairs", "decided", "PROVED (raw)", "PROVED and confirmed different", "distinct functions"], t))
        # A6: intervals for the pooled rates, by function and by program
        same_dec = [r for r in rows if r["truth"] in SAME and r["verdict"] in DEC]
        diff_dec = [r for r in rows if r["truth"] == "different" and r["verdict"] in DEC]
        t = []
        for name, rs, num in (("false rejects, all same pairs", same_dec, lambda r: r["verdict"] == "REFUTED"),
                              ("false rejects, other optimisation level", [r for r in same_dec if r.get("kind") == "other optimisation level"], lambda r: r["verdict"] == "REFUTED"),
                              ("PROVED on different, raw", diff_dec, lambda r: r["verdict"] == "PROVED")):
            n = sum(num(r) for r in rs)
            cf, nfn = boot(rs, lambda r: r["fn"], num, lambda r: 1)
            cp, npg = boot(rs, lambda r: r["prog"], num, lambda r: 1)
            t.append([name, pct(n, len(rs)), f"{cf} ({nfn} functions)", f"{cp} ({npg} programs)",
                      len({r["fn"] for r in rs if num(r)}), len({r["prog"] for r in rs if num(r)})])
        out.append("\n**A6 intervals that respect clustering** (bootstrap, 4,000 replicates)\n\n" + md(
            ["rate", "pairs", "95 % interval, over functions", "95 % interval, over programs", "functions with an error", "programs with an error"], t))
        # A7
        t = []
        for sz in ("<64 B", "64-255 B", "256-1023 B", ">=1024 B"):
            s_ = [r for r in same_dec if r["size"] == sz]
            d_ = [r for r in diff_dec if r["size"] == sz]
            t.append([sz, pct(sum(r["verdict"] == "REFUTED" for r in s_), len(s_)), pct(sum(r["verdict"] == "PROVED" for r in d_), len(d_)),
                      len({r["fn"] for r in s_ + d_})])
        out.append("\n**A7 errors by function size** (decided pairs)\n\n" + md(
            ["O0 size", "REFUTED on same", "PROVED on different (raw)", "distinct functions decided"], t))
        # A8
        mut = [r for r in rows if r["family"] == "mutant" and r["truth"] == "different"]
        gu = [r for r in mut if r["verdict"] in ("GAVE_UP", "UNSUPPORTED")]
        ref = [r for r in mut if r["verdict"] == "REFUTED"]
        out.append(f"\n**A8 equivalent mutants as a known unknown:** {len(mut)} mutant pairs labelled different; {len(ref)} REFUTED "
                   f"(of which natively confirmed {sum(1 for r in ref if r['outcome'] == 'ok:REFUTED:confirmed')}: these cannot be "
                   f"equivalent); {len(gu)} GAVE_UP or UNSUPPORTED (unknown).")
    print("\n".join(out))


if __name__ == "__main__":
    main()
