"""Reach and error rates as a function of the time budget (PROOF_BUDGET.md, part 2).

python budget_report.py <data> --base run2 --arm 180:b180 --arm 600:b600   -> markdown on stdout, budget_rows.csv

The base run (60 s) gives every pair's verdict; an arm (rerun of the base run's GAVE_UP pairs at a larger budget)
replaces a GAVE_UP verdict when the arm decided it. Reported per budget: verdict counts (cumulative), by size and
construct; and for the pairs *newly decided* by an arm vs the pairs decided at 60 s:
  same-truth decided pairs: REFUTED share (false rejects by construction), replay-confirmed share;
  different-truth decided pairs: PROVED share (PROVED on different), BOUNDED share;
  accepted pairs: share with a native random-run difference; refuted pairs: share confirmed natively.
"""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

SAME = ("same", "same(TCE)", "same(identical code)")
V = ["PROVED", "BOUNDED", "REFUTED", "GAVE_UP", "UNSUPPORTED"]


def rid(p):
    return hashlib.sha1(p.encode()).hexdigest()[:16]


def md(h, rows):
    return "\n".join(["| " + " | ".join(map(str, h)) + " |", "|" + "---|" * len(h)] + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def pct(a, b):
    return f"{a} / {b} ({100 * a / b:.1f} %)" if b else f"{a} / 0"


def err_block(recs):
    same = [r for r in recs if r.get("truth") in SAME and r["verdict"] in ("PROVED", "BOUNDED", "REFUTED")]
    diff = [r for r in recs if r.get("truth") == "different" and r["verdict"] in ("PROVED", "BOUNDED", "REFUTED")]
    ref = [r for r in recs if r["verdict"] == "REFUTED"]
    acc = [r for r in recs if r["verdict"] in ("PROVED", "BOUNDED")]
    return [
        pct(sum(r["verdict"] == "REFUTED" for r in same), len(same)),
        pct(sum(r["verdict"] == "PROVED" for r in diff), len(diff)),
        pct(sum(r["verdict"] == "BOUNDED" for r in diff), len(diff)),
        pct(sum(bool((r.get("replay") or {}).get("confirmed")) for r in ref), len(ref)),
        pct(sum(bool((r.get("fuzz") or {}).get("differ")) for r in acc), len(acc)),
    ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("--base", default="run2")
    ap.add_argument("--arm", action="append", default=[])
    ap.add_argument("--outcomes", default="report/run2/outcomes.csv")
    a = ap.parse_args()
    d = Path(a.data)
    meta = {r["pair_id"]: r for r in csv.DictReader(open(d / a.outcomes))}
    base = {}
    for p in (d / "runs" / a.base / "records").glob("*.json"):
        r = json.loads(p.read_text())
        base[r["pair_id"]] = r
    arms = []
    for spec in a.arm:
        t, folder = spec.split(":")
        recs = {}
        for p in (d / "runs" / folder / "records").glob("*.json"):
            r = json.loads(p.read_text())
            recs[r["pair_id"]] = r
        arms.append((int(t), folder, recs))
    # cumulative verdict per budget
    cur = {pid: r for pid, r in base.items() if r["verdict"] != "SKIPPED"}
    levels = [(60, a.base, dict(cur), set())]
    for t, folder, recs in arms:
        new = set()
        nxt = dict(levels[-1][2])
        for pid, r in recs.items():
            if pid in nxt and nxt[pid]["verdict"] == "GAVE_UP" and r["verdict"] != "GAVE_UP":
                nxt[pid] = r
                new.add(pid)
        levels.append((t, folder, nxt, new))
    out = []
    rows = []
    for t, folder, recs, new in levels:
        c = Counter(r["verdict"] for r in recs.values())
        n = len(recs)
        rows.append([f"{t} s ({folder})", n] + [f"{c[v]} ({100 * c[v] / n:.0f} %)" for v in V] + [len(new)])
    out.append("### Verdicts by budget (cumulative: a larger budget replaces GAVE_UP verdicts it decided)\n\n" +
               md(["budget", "pairs", *V, "newly decided"], rows))
    # arm-internal: what the arm's own runs gave (incl. pairs still GAVE_UP), with reasons
    for t, folder, recs in arms:
        c = Counter((r["verdict"], (r.get("reason") or "")[:38]) for r in recs.values() if r["verdict"] in ("GAVE_UP", "UNSUPPORTED"))
        out.append(f"\n### {t} s arm: why pairs still give up ({len(recs)} pairs rerun)\n\n" + md(["verdict", "reason", "n"], [[v, r_, n] for (v, r_), n in c.most_common(12)]))
    # by size / construct: decided share per budget
    for key, title in (("size", "size"), ("constructs", "construct")):
        tab = defaultdict(lambda: [0] * (len(levels) + 1))
        for i, (t, folder, recs, new) in enumerate(levels):
            for pid, r in recs.items():
                ks = meta[pid][key].split(";") if pid in meta else ["?"]
                for k in ks:
                    if i == 0:
                        tab[k][0] += 1
                    tab[k][i + 1] += r["verdict"] in ("PROVED", "BOUNDED", "REFUTED")
        out.append(f"\n### Decided (PROVED + BOUNDED + REFUTED) by {title} and budget\n\n" +
                   md([title, "pairs"] + [f"{t} s" for t, *_ in levels],
                      [[k, v[0]] + [f"{x} ({100 * x / v[0]:.0f} %)" for x in v[1:]] for k, v in sorted(tab.items())]))
    # error rates: decided at 60 s vs newly decided by each arm
    er = [["decided at 60 s"] + err_block([r for r in levels[0][2].values()])]
    for t, folder, recs, new in levels[1:]:
        er.append([f"newly decided at {t} s"] + err_block([recs[p] for p in new]))
    out.append("\n### Error indicators: pairs decided at 60 s vs pairs newly decided at larger budgets\n\n" +
               md(["pairs", "REFUTED on same (false rejects by construction)", "PROVED on different", "BOUNDED on different",
                   "refutations confirmed natively", "accepted pairs with a native difference"], er))
    newrows = []
    for t, folder, recs, new in levels[1:]:
        for p in sorted(new):
            r = recs[p]
            newrows.append([t, p, r.get("truth"), r["verdict"], r.get("reason"), r.get("time_s"),
                            (r.get("replay") or {}).get("confirmed"), (r.get("fuzz") or {}).get("differ")])
    with open(d / "report" / "budget_newly_decided.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["budget", "pair_id", "truth", "verdict", "reason", "time_s", "replay_confirmed", "fuzz_differ"])
        w.writerows(newrows)
    print("\n".join(out))


if __name__ == "__main__":
    main()
