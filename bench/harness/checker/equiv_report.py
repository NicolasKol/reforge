"""Groups the 'different by construction' pairs that a tool accepted, from deterministic evidence only
(equiv_evidence.py output), and counts false accepts both ways.

python equiv_report.py <data> <evidence.jsonl ...> --runs main run2 --faultless faultless/main.jsonl   -> markdown on stdout

Evidence channels per binary pair:
  native      equiv_evidence.py runs (random + targeted inputs, exhaustive grid where possible)
  checker:R   checker verdict PROVED in run R (BOUNDED is not equivalence evidence)
  faultless   Faultless EQUIVALENT on the source pair
Groups:
  confirmed different    a native run found a difference (concrete, replayable input)
  confirmed equivalent   no native difference and at least one tool says PROVED / EQUIVALENT
  undecided              no native difference and no tool proof
Per-tool counting (independence: a tool's own verdict never confirms that tool):
  for the checker, 'equivalent' needs native + Faultless; for Faultless, native + checker (any run).
  False accepts are given pessimistically (undecided counted as different) and with undecided excluded.
"""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path


def rid(pid):
    return hashlib.sha1(pid.encode()).hexdigest()[:16]


def sid_of(pid):
    p = pid.split("|")
    return f"{p[0]}|{'|'.join(p[1:6])}|{p[7]}" if len(p) > 7 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("evidence", nargs="+")
    ap.add_argument("--runs", nargs="+", default=["main"])
    ap.add_argument("--faultless", required=True)
    a = ap.parse_args()
    d = Path(a.data)
    ev = {}
    for f in a.evidence:
        for ln in open(f):
            x = json.loads(ln)
            if "error" not in x:
                ev[x["pair_id"]] = x
    fl = {json.loads(l)["sid"]: json.loads(l)["verdict"] for l in open(a.faultless)}
    specs = {json.loads(l)["pair_id"]: json.loads(l) for l in open(d / "pairs" / "main.jsonl")}
    verdict = {}
    for r in a.runs:
        for pid in specs:
            p = d / "runs" / r / "records" / (rid(pid) + ".json")
            if p.exists():
                x = json.loads(p.read_text())
                allfault = bool(x.get("sides")) and all(set(sd.get("outcomes", {})) == {"fault"} for sd in x["sides"].values())
                vac = allfault or "vacuous" in (x.get("reason") or "")
                verdict[(r, pid)] = x["verdict"] + ("(vacuous)" if vac else "")

    def native_diff(x):
        n = x["native_random_targeted"]["differ"] + ((x.get("native_grid") or {}).get("differ") or 0)
        return n > 0

    rows = []
    for pid, x in sorted(ev.items()):
        nd = native_diff(x)
        fe = fl.get(sid_of(pid)) == "EQUIVALENT"
        cp = {r: verdict.get((r, pid)) for r in a.runs}
        ck_proved = any(v == "PROVED" for v in cp.values())          # a vacuous PROVED is not evidence
        vacuous = any(v and v.endswith("(vacuous)") for v in cp.values())
        if nd:
            group = "confirmed different"
        elif vacuous:
            group = "undecided (vacuous: every path faults on both sides)"
        else:
            group = "confirmed equivalent" if (fe or ck_proved) else "undecided"
        for_checker = "different" if nd else ("equivalent" if fe and not vacuous else "undecided")
        for_faultless = "different" if nd else ("equivalent" if ck_proved and not vacuous else "undecided")
        nruns = x["native_random_targeted"]["runs"] + ((x.get("native_grid") or {}).get("runs") or 0)
        rows.append(dict(pid=pid, site=x.get("site"), group=group, for_checker=for_checker, for_faultless=for_faultless,
                         runs=nruns, grid=bool(x.get("native_grid")), faultless=fl.get(sid_of(pid)), checker=cp,
                         first=(x["native_random_targeted"].get("first_difference") or (x.get("native_grid") or {}).get("first_difference"))))
    out = ["| pair | mutation / partner | native runs (grid?) | native difference | Faultless | "
           + " | ".join(f"checker {r}" for r in a.runs) + " | group |",
           "|---|---|---|---|---|" + "---|" * len(a.runs) + "---|"]
    for r in rows:
        s = r["site"]
        mut = f"{s['op']} {s['old']}->{s['new']} L{s['line']}" if s else "partner " + r["pid"].split("|")[7]
        out.append(f"| {r['pid']} | {mut} | {r['runs']} ({'yes' if r['grid'] else 'no'}) | "
                   f"{'yes: ' + ','.join(r['first']['differs_in']) if r['first'] else 'none'} | {r['faultless'] or '-'} | "
                   + " | ".join(str(r["checker"][x] or "-") for x in a.runs) + f" | {r['group']} |")
    g = Counter(r["group"] for r in rows)
    out.append("\nGroups (binary pairs): " + ", ".join(f"{k} {v}" for k, v in sorted(g.items())))
    # false accepts per tool, both ways
    out.append("\n| tool / run | accepted 'different' pairs | of which: confirmed different | confirmed equivalent (independent evidence) | undecided | false accepts, pessimistic | false accepts, undecided excluded |")
    out.append("|---|---|---|---|---|---|---|")
    for r_ in a.runs:
        acc = [r for r in rows if (r["checker"][r_] or "").startswith("PROVED")]
        c = Counter(r["for_checker"] for r in acc)
        out.append(f"| checker PROVED, run {r_} | {len(acc)} | {c['different']} | {c['equivalent']} | {c['undecided']} | "
                   f"{c['different'] + c['undecided']} | {c['different']} |")
        accb = [r for r in rows if (r["checker"][r_] or "").startswith("BOUNDED")]
        cb = Counter(r["for_checker"] for r in accb)
        out.append(f"| checker BOUNDED, run {r_} (not a claim of equivalence) | {len(accb)} | {cb['different']} | {cb['equivalent']} | {cb['undecided']} | n/a | n/a |")
    acc = [r for r in rows if r["faultless"] == "EQUIVALENT"]
    c = Counter(r["for_faultless"] for r in acc)
    out.append(f"| Faultless EQUIVALENT (binary pairs; one source pair = up to 2 rows) | {len(acc)} | {c['different']} | {c['equivalent']} | "
               f"{c['undecided']} | {c['different'] + c['undecided']} | {c['different']} |")
    print("\n".join(out))


if __name__ == "__main__":
    main()
