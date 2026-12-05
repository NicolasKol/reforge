"""Tables for PROOF_BENCHMARK.md from the run records, plus the per-function join with the
pipeline's stored tiers and naming scores (no model calls).

python report.py <data> <set> <scored_results_root> [--only ids.txt] [--overlay SET ...]
                 [--faultless results.jsonl] [--classes classes.json] [--contention SET] [--label NAME]
writes <data>/report/<label>/{tables.md, tables.json, outcomes.csv, join.csv}

--overlay SET   records of runs/SET replace those of <set> for the same pair (reruns after fixes)
--classes F     {pair_id: {"class": ..., "note": ...}}: the outcome of investigating each anomaly
--faultless F   Faultless arm results (faultless_arm.py), joined on the source pair
--contention S  solo reruns of pairs first run with 8 concurrent pairs (same pair ids)
"""
import argparse
import csv
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from bench.harness.checker import constructs
from bench.harness.checker import functable as ft
from bench.harness.checker import pairs

VERDICTS = ["PROVED", "BOUNDED", "REFUTED", "GAVE_UP", "UNSUPPORTED", "SKIPPED"]
SAME = ("same", "same(TCE)", "same(identical code)")


def size_bin(n):
    if n is None:
        return "?"
    return "<64 B" if n < 64 else "64-255 B" if n < 256 else "256-1023 B" if n < 1024 else ">=1024 B"


def norm_reason(r):
    r = r or ""
    if "rc=-9" in r:
        return "budget:memory (process killed by the container's OOM killer)"
    r = re.sub(r"0x[0-9a-f]+", "#", r)
    r = re.sub(r"\d+", "N", r)
    return r[:110]


def reason_class(rec):
    """Coarse give-up class for GAVE_UP / UNSUPPORTED records."""
    r = rec.get("reason") or ""
    v = rec["verdict"]
    if v == "GAVE_UP":
        for k, c in (("rc=-9", "memory (OOM kill)"), ("budget:memory", "memory budget (700 MB)"),
                     ("hard-kill", "time: hard kill (80 s)"), ("budget:time", "time budget (60 s)"),
                     ("budget:states", "state budget"), ("solver timeout", "solver timeout (20 s)"),
                     ("no completed path", "no path completed within the bound"), ("vacuous", "vacuous (every path faults)"),
                     ("checker-error", "checker error")):
            if k in r:
                return c
        return "other"
    if v == "UNSUPPORTED":
        for k, c in (("snprintf", "libc: snprintf / vsnprintf"), ("memcpy symbolic", "libc: memcpy with symbolic length"),
                     ("heap:", "heap: symbolic size / realloc / free"), ("PRem", "x87 fprem (inlined fmod)"),
                     ("variadic", "variadic function"), ("symbolic jump", "symbolic jump target (function pointer from input)"),
                     ("IR decoding", "instruction angr cannot decode"), ("libc:", "other libc call")):
            if k in r:
                return c
        return "other"
    return v


def uf_dependent(rec):
    w = rec.get("witness") or {}
    if w.get("depends_on_uf"):
        return True
    if "depends_on_uf" in w:
        return False
    # records written before the field existed: any side used an uninterpreted libm model
    return any(k == "UF" for sd in (rec.get("sides") or {}).values() for k in (sd.get("models") or {}).values())


def outcome(rec):
    t, v = rec.get("truth"), rec["verdict"]
    fz = rec.get("fuzz") or {}
    fdiff = fz.get("differ", 0) > 0
    rp = rec.get("replay") or {}
    if v in ("GAVE_UP", "UNSUPPORTED", "SKIPPED"):
        return v
    if t in SAME:
        if v == "PROVED":
            return "ok:PROVED" + ("+FUZZ-DIFF" if fdiff else "")
        if v == "BOUNDED":
            return "ok:BOUNDED" + ("+FUZZ-DIFF" if fdiff else "")
        if v == "REFUTED":
            return "FALSE-REJECT:confirmed" if rp.get("confirmed") else (
                "FALSE-REJECT:undetermined" if rp.get("undetermined") else
                "FALSE-REJECT:unconfirmed" + (":uf-witness" if uf_dependent(rec) else ""))
    else:
        if v == "REFUTED":
            if rp.get("confirmed"):
                return "ok:REFUTED:confirmed"
            if rp.get("undetermined"):
                return "REFUTED:undetermined"
            return "REFUTED:unconfirmed" + (":uf-witness" if uf_dependent(rec) else "")
        if v == "PROVED":
            return "FALSE-ACCEPT:fuzz-diff" if fdiff else "PROVED-on-different:no-fuzz-diff"
        if v == "BOUNDED":
            return "BOUNDED-on-different:fuzz-diff" if fdiff else "BOUNDED-on-different:no-fuzz-diff"
    return v


def table(rows, rowkey, cols=VERDICTS):
    c = defaultdict(Counter)
    for r in rows:
        for k in (rowkey(r) if isinstance(rowkey(r), list) else [rowkey(r)]):
            c[k][r["verdict"]] += 1
    out = []
    for k in sorted(c, key=str):
        n = sum(c[k].values())
        out.append([str(k), n] + [f"{c[k][v]} ({100 * c[k][v] / n:.0f} %)" if c[k][v] else "0" for v in cols])
    return ["group", "n"] + cols, out


def md(header, rows):
    s = "| " + " | ".join(map(str, header)) + " |\n|" + "---|" * len(header) + "\n"
    for r in rows:
        s += "| " + " | ".join(map(str, r)) + " |\n"
    return s


def load_scores(root):
    """(test, level, dwarf function_id) -> {model: top1 token_f1}, tier"""
    out = defaultdict(lambda: {"tier": None, "scores": {}})
    for d in sorted(Path(root).iterdir()):
        f = d / "scored_results.jsonl"
        if not f.exists():
            continue
        for ln in open(f, encoding="utf-8"):
            r = json.loads(ln)
            k = (r["test_case"], r["opt"], r["dwarf_function_id"])
            m = r["model"].split("/")[-1]
            out[k]["scores"][m] = r["token_f1"]
            out[k]["tier"] = (r.get("metadata") or {}).get("confidence_tier") or out[k]["tier"]
    return out


def sid_of(r):
    p = r["pair_id"].split("|")
    return f"{p[0]}|{'|'.join(p[1:6])}|{p[7]}" if len(p) > 7 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("set")
    ap.add_argument("scored_root")
    ap.add_argument("--only", default="")
    ap.add_argument("--overlay", action="append", default=[])
    ap.add_argument("--faultless", default="")
    ap.add_argument("--classes", default="")
    ap.add_argument("--contention", default="")
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    data, set_, scored_root = Path(a.data), a.set, a.scored_root
    disc = ft.load_discovery(data / "discovery" / "discovery.json")
    funcs = pairs.all_functions(disc)
    cons = constructs.table(disc, pairs.ART, funcs)
    size0 = {}
    for test in disc:
        for k, e in ft.entries(disc, test, "O0").items():
            size0[k] = e["size"]
    recs = [json.loads(p.read_text()) for p in sorted((data / "runs" / set_ / "records").glob("*.json"))]
    first_pass = {r["pair_id"]: r for r in recs}
    overlaid = Counter()
    for ov in a.overlay:
        repl = {}
        for p in (data / "runs" / ov / "records").glob("*.json"):
            r = json.loads(p.read_text())
            repl[r["pair_id"]] = r
        overlaid[ov] = len(repl)
        recs = [repl.get(r["pair_id"], r) for r in recs]
    only = a.only   # optional ids file: report on that subset only
    label = a.label or set_
    if only:
        keep = {l.strip() for l in open(only) if l.strip()}
        recs = [r for r in recs if r["pair_id"] in keep]
        label = a.label or (set_ + "_" + Path(only).stem.replace(set_ + "_", "").replace("_ids", ""))
        print(f"{len(recs)} of {len(keep)} listed pairs have records", file=sys.stderr)
    classes = json.loads(Path(a.classes).read_text()) if a.classes else {}
    fl = {}
    if a.faultless:
        for ln in open(a.faultless):
            x = json.loads(ln)
            fl[x["sid"]] = x
    rows = []
    for r in recs:
        key = r.get("key") or "|".join(r["pair_id"].split("|")[1:6])
        lv = (r.get("levels") or ["?", "?"])[1]
        c = classes.get(r["pair_id"], {})
        f = fl.get(sid_of(r)) if r["family"] in ("rename", "mutant", "diff") else None
        rows.append(dict(r, key=key, level=lv, constructs=cons.get(key) or ["none"], size=size_bin(size0.get(key)),
                         outcome=outcome(r), cls=c.get("class", ""), cls_note=c.get("note", ""),
                         faultless=(f or {}).get("verdict", "")))
    outd = data / "report" / label
    outd.mkdir(parents=True, exist_ok=True)
    T = {}
    s = f"# Proof-check tables ({label})\n\nAll counts measured from {len(rows)} pair records"
    if overlaid:
        n_ov = sum(1 for r in rows if r is not None and r.get("checker") != first_pass[r["pair_id"]].get("checker"))
        s += (f"; {', '.join(f'{n} records of runs/{ov}' for ov, n in overlaid.items())} replace the first-pass record "
              f"of the same pair (checker version differs on {n_ov})")
    s += ".\n\n"

    h, t = table(rows, lambda r: (r["family"], r.get("truth")))
    s += "## Verdicts by family and truth\n\n" + md(h, t)
    T["by_family"] = t
    for fam in ("xopt",):
        h, t = table([r for r in rows if r["family"] == fam], lambda r: "O0 vs " + r["level"])
        s += f"\n## Same function across optimisation levels ({fam}) by level\n\n" + md(h, t)
        T["xopt_by_level"] = t
    h, t = table([r for r in rows if r["family"] != "xopt"], lambda r: (r["family"], r["level"]))
    s += "\n## Other families by level\n\n" + md(h, t)
    T["families_by_level"] = t
    h, t = table([r for r in rows if r["verdict"] != "SKIPPED"], lambda r: r["size"])
    s += "\n## By function size (O0 symbol size)\n\n" + md(h, t)
    T["by_size"] = t
    h, t = table([r for r in rows if r["verdict"] != "SKIPPED"], lambda r: r["constructs"])
    s += "\n## By construct (a pair is counted under every construct its function has)\n\n" + md(h, t)
    T["by_construct"] = t

    oc = Counter((r["family"], r.get("truth"), r["outcome"]) for r in rows)
    s += "\n## Outcomes against truth\n\n" + md(["family", "truth", "outcome", "n"], [[a, b, c, n] for (a, b, c), n in sorted(oc.items(), key=str)])
    T["outcomes"] = [[a, b, c, n] for (a, b, c), n in sorted(oc.items(), key=str)]

    if classes:
        ac = Counter((r["outcome"], r["cls"]) for r in rows if r["cls"])
        s += "\n## Anomalies after investigation (outcome x class)\n\n" + md(["outcome", "class", "n"], [[o, c, n] for (o, c), n in sorted(ac.items(), key=str)])
        T["anomaly_classes"] = [[o, c, n] for (o, c), n in sorted(ac.items(), key=str)]
        unexpl = [r["pair_id"] for r in rows if not r["cls"] and r["outcome"].startswith(("FALSE", "REFUTED:", "PROVED-on", "BOUNDED-on", "ok:PROVED+FUZZ", "ok:BOUNDED+FUZZ"))]
        s += f"\nAnomalies without a class: {len(unexpl)}\n" + "".join(f"- {u}\n" for u in unexpl[:40])
        T["unclassified"] = unexpl

    errs = [r for r in rows if r["outcome"].startswith(("FALSE", "REFUTED:", "PROVED-on", "BOUNDED-on-different:fuzz", "ok:PROVED+FUZZ", "ok:BOUNDED+FUZZ"))]
    s += "\n## Pairs needing attention (errors and candidates)\n\n"
    s += md(["pair", "verdict", "outcome", "detail"],
            [[r["pair_id"], r["verdict"], r["outcome"] + (f" [{r['cls']}]" if r["cls"] else ""),
              (json.dumps((r.get("replay") or {}).get("differs_in")) if r.get("replay") else "") + " " +
              (json.dumps([e["differs_in"] for e in (r.get("fuzz") or {}).get("examples", [])]) if r.get("fuzz") else "") + " " +
              json.dumps((r.get("variant") or {}).get("site", ""))[:120]] for r in errs])

    gu = [r for r in rows if r["verdict"] in ("GAVE_UP", "UNSUPPORTED")]
    rcls = sorted({reason_class(r) for r in gu})
    for title, keyf in (("size", lambda r: [r["size"]]), ("construct", lambda r: r["constructs"]),
                        ("family", lambda r: [r["family"]]), ("level", lambda r: [r["level"]])):
        cc = defaultdict(Counter)
        tot = Counter()
        for r in rows:
            if r["verdict"] == "SKIPPED":
                continue
            for k in keyf(r):
                tot[k] += 1
                if r in gu:
                    cc[k][reason_class(r)] += 1
        s += f"\n## GAVE_UP and UNSUPPORTED by reason and {title} (cells: pairs; n = all pairs in the group)\n\n"
        s += md([title, "n", "gave up / unsupported"] + rcls,
                [[k, tot[k], f"{sum(cc[k].values())} ({100 * sum(cc[k].values()) / tot[k]:.0f} %)"] + [cc[k][c] or "" for c in rcls]
                 for k in sorted(tot, key=str)])
        T[f"giveup_by_{title}"] = {str(k): dict(cc[k]) for k in tot}
    rc = Counter((r["verdict"], norm_reason(r.get("reason"))) for r in rows if r["verdict"] in ("GAVE_UP", "UNSUPPORTED", "SKIPPED"))
    s += "\n## Why the checker gives up\n\n" + md(["verdict", "reason", "n"], [[a, b, n] for (a, b), n in rc.most_common()])
    T["giveup"] = [[a, b, n] for (a, b), n in rc.most_common()]

    tt = defaultdict(list)
    for r in rows:
        if r.get("time_s") is not None:
            tt[r["verdict"]].append(r["time_s"])
        elif r.get("wall_s") is not None:
            tt[r["verdict"]].append(r["wall_s"])
    trow = []
    for v in VERDICTS:
        x = sorted(tt.get(v, []))
        if x:
            trow.append([v, len(x), f"{statistics.median(x):.1f}", f"{x[int(0.9 * (len(x) - 1))]:.1f}", f"{max(x):.1f}", f"{sum(x) / 3600:.2f}"])
    s += "\n## Checker time per pair (s; excludes native cross-checks)\n\n" + md(["verdict", "n", "median", "p90", "max", "total h"], trow)
    T["time"] = trow

    rp = Counter()
    fz = Counter()
    for r in rows:
        if r.get("replay"):
            x = r["replay"]
            rp["confirmed" if x["confirmed"] else ("undetermined" if x["undetermined"] else "NOT confirmed")] += 1
        if r.get("fuzz"):
            f = r["fuzz"]
            fz["pairs"] += 1
            fz["runs"] += f["runs"]
            fz["undetermined runs"] += f["undetermined"]
            if f["differ"]:
                fz[f"pairs with a native difference ({r['verdict']}, truth {r.get('truth')})"] += 1
    s += "\n## Cross-checks\n\nWitness replay (REFUTED):\n\n" + md(["result", "n"], sorted(rp.items()))
    s += "\nNative random testing (PROVED/BOUNDED):\n\n" + md(["item", "n"], sorted(fz.items()))
    T["replay"] = dict(rp)
    T["fuzz"] = dict(fz)

    mut = [r for r in rows if r["family"] == "mutant"]
    mo = defaultdict(Counter)
    for r in mut:
        op = ((r.get("variant") or {}).get("site") or {}).get("op", "?") if r.get("variant") else "?"
        mo[op][r["outcome"]] += 1
    s += "\n## Mutants by operator (outcome counts)\n\n"
    allo = sorted({o for c in mo.values() for o in c})
    s += md(["op"] + allo, [[op] + [mo[op][o] for o in allo] for op in sorted(mo)])
    T["mutants_by_op"] = {op: dict(c) for op, c in mo.items()}

    if fl:
        src_rows = [r for r in rows if r["family"] in ("rename", "mutant", "diff") and r["verdict"] != "SKIPPED"]
        uniq = {}
        for r in src_rows:
            uniq.setdefault(sid_of(r), (r["family"], r.get("truth"), r["faultless"] or "missing", r["cls"]))
        fc = defaultdict(Counter)
        for fam, tr_, v, cl in uniq.values():
            fc[(fam, tr_)][v] += 1
        fvs = ["EQUIVALENT", "NOT_SHOWN", "CRASHED", "TIMEOUT", "PREP_FAILED", "missing"]
        s += "\n## Faultless (source level) by family and truth, one row per source pair\n\n"
        s += md(["family / truth", "n"] + fvs, [[f"{k[0]} / {k[1]}", sum(c.values())] + [c[v] for v in fvs] for k, c in sorted(fc.items(), key=str)])
        T["faultless_by_family"] = {f"{k[0]}/{k[1]}": dict(c) for k, c in fc.items()}
        eqm = Counter(v for fam, tr_, v, cl in uniq.values() if cl.startswith("label:equivalent"))
        if eqm:
            s += "\nOf these, source pairs labelled different but found equivalent on investigation: " + ", ".join(f"{v} {n}" for v, n in eqm.items()) + "\n"
        xt = defaultdict(Counter)
        for r in src_rows:
            xt[(r["family"], r["verdict"])][r["faultless"] or "missing"] += 1
        s += "\n## Checker verdict (per binary pair) against Faultless (per source pair)\n\n"
        s += md(["family / checker", "n"] + fvs, [[f"{k[0]} / {k[1]}", sum(c.values())] + [c[v] for v in fvs] for k, c in sorted(xt.items(), key=str)])
        T["checker_vs_faultless"] = {f"{k[0]}/{k[1]}": dict(c) for k, c in xt.items()}
        frs = Counter(norm_reason(x.get("reason")) for x in fl.values() if x["verdict"] in ("CRASHED", "PREP_FAILED", "NOT_SHOWN"))
        s += "\n## Faultless reasons (crash, preparation failure, not shown)\n\n" + md(["reason", "n"], [[k, n] for k, n in frs.most_common(25)])
        ftt = sorted(x.get("time_s") or 0 for x in fl.values() if x["verdict"] in ("EQUIVALENT", "NOT_SHOWN"))
        if ftt:
            s += f"\nFaultless time per decided source pair: median {statistics.median(ftt):.2f} s, max {max(ftt):.1f} s (limit {next(iter(fl.values()))['timeout_s']} s).\n"
    if a.contention:
        solo = {}
        for p in (data / "runs" / a.contention / "records").glob("*.json"):
            r = json.loads(p.read_text())
            solo[r["pair_id"]] = r
        cc = Counter()
        for pid, r in solo.items():
            fp = first_pass.get(pid)
            cc[(fp["verdict"] + ": " + norm_reason(fp.get("reason"))[:40], r["verdict"] + ": " + norm_reason(r.get("reason"))[:40])] += 1
        s += f"\n## Contention check: {len(solo)} time-limited GAVE_UP pairs from the 8-concurrent run, rerun alone\n\n"
        s += md(["first pass (8 concurrent)", "solo rerun", "n"], [[x, y, n] for (x, y), n in sorted(cc.items(), key=str)])
        T["contention"] = [[x, y, n] for (x, y), n in sorted(cc.items(), key=str)]

    with open(outd / "outcomes.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["pair_id", "family", "test", "key", "level", "truth", "verdict", "outcome", "class", "faultless", "reason",
                    "time_s", "size", "constructs", "checker"])
        for r in rows:
            w.writerow([r["pair_id"], r["family"], r.get("test"), r["key"], r["level"], r.get("truth"), r["verdict"], r["outcome"],
                        r["cls"], r["faultless"], r.get("reason"), r.get("time_s"), r["size"], ";".join(r["constructs"]), r.get("checker")])

    # ---------------- join with the pipeline's tiers and naming scores
    scores = load_scores(scored_root)
    fid2key = {}
    for test in disc:
        for lv in ("O0", "O1", "O2", "O3"):
            for f in disc[test][lv]["oracle"]:
                if f["name"]:
                    fid2key[(test, lv, f["function_id"])] = ft.key_str(ft.stable_key(test, f))
    by_key_level = defaultdict(lambda: {"tier": None, "scores": defaultdict(list)})
    for (test, lv, fid), v in scores.items():
        k = fid2key.get((test, lv, fid))
        if k is None:
            continue
        e = by_key_level[(k, lv)]
        e["tier"] = v["tier"] or e["tier"]
        for m, sc in v["scores"].items():
            e["scores"][m].append(sc)
    models = sorted({m for v in scores.values() for m in v["scores"]})
    # checker reach per (key, level): the xopt pair O0~level (level O0: the rebuild pair) is the
    # reference "same" pair; plus the share of that function's mutants at the level that were refuted.
    reach = {}
    for r in rows:
        if r["family"] == "xopt":
            reach.setdefault((r["key"], r["level"]), {})["xopt"] = r["verdict"]
            reach.setdefault((r["key"], "O0"), {}).setdefault("xopt_O0side", []).append(r["verdict"])
        if r["family"] == "rebuild":
            reach.setdefault((r["key"], r["level"]), {})["rebuild"] = r["verdict"]
        if r["family"] == "mutant" and r.get("truth") == "different":
            d = reach.setdefault((r["key"], r["level"]), {}).setdefault("mutants", Counter())
            d[r["verdict"]] += 1
    jrows = []
    for (k, lv), e in sorted(by_key_level.items()):
        rr = reach.get((k, lv), {})
        mutc = rr.get("mutants", Counter())
        checkable = rr.get("xopt") or rr.get("rebuild")
        jrows.append([k, lv, e["tier"], checkable or "", rr.get("rebuild", ""),
                      sum(mutc.values()), mutc.get("REFUTED", 0)] +
                     [f"{statistics.mean(e['scores'][m]):.3f}" if e["scores"].get(m) else "" for m in models])
    with open(outd / "join.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["stable_key", "level", "tier", "same_pair_verdict", "rebuild_verdict", "mutants", "mutants_refuted"] + models)
        w.writerows(jrows)
    # summary: mean naming score by checker reach class
    cls = defaultdict(lambda: defaultdict(list))
    for row in jrows:
        v = row[3] or "not checked"
        c = "PROVED/BOUNDED" if v in ("PROVED", "BOUNDED") else ("REFUTED (same pair)" if v == "REFUTED" else ("GAVE_UP/UNSUPPORTED" if v in ("GAVE_UP", "UNSUPPORTED") else v))
        for i, m in enumerate(models):
            x = row[7 + i]
            if x != "":
                cls[c][m].append(float(x))
        cls[c]["_n"].append(1)
    s += "\n## Join: naming score (mean top-1 token F1) by what the checker reaches on the same pair\n\n"
    hdr = ["checker on the function's same-pair", "function-levels"] + models
    s += md(hdr, [[c, len(cls[c]["_n"])] + [f"{statistics.mean(cls[c][m]):.3f} (n={len(cls[c][m])})" if cls[c][m] else "" for m in models]
                  for c in sorted(cls)])
    # by naming-score band (mean over the models that scored the function at that level)
    band = defaultdict(Counter)
    for row in jrows:
        xs = [float(x) for x in row[7:] if x != ""]
        if not xs:
            continue
        m = statistics.mean(xs)
        b = "F1 < 0.2" if m < 0.2 else ("0.2 <= F1 < 0.5" if m < 0.5 else "F1 >= 0.5")
        v = row[3] or "not checked"
        band[b]["PROVED/BOUNDED" if v in ("PROVED", "BOUNDED") else v] += 1
        band[b]["mutants"] += row[5]
        band[b]["mutants refuted"] += row[6]
    cols = ["PROVED/BOUNDED", "REFUTED", "GAVE_UP", "UNSUPPORTED", "not checked", "mutants", "mutants refuted"]
    s += "\n## Join: checker reach by naming-score band (mean top-1 token F1 over models)\n\n"
    s += md(["band", "function-levels"] + cols,
            [[b, sum(band[b][c] for c in cols[:5])] + [band[b][c] for c in cols] for b in ("F1 < 0.2", "0.2 <= F1 < 0.5", "F1 >= 0.5") if b in band])
    T["join_by_band"] = {b: dict(c) for b, c in band.items()}
    tierc = defaultdict(Counter)
    for row in jrows:
        tierc[row[2]][row[3] or "not checked"] += 1
    s += "\n## Join: checker reach by tier (function-levels with a stored prediction)\n\n"
    allv = sorted({v for c in tierc.values() for v in c})
    s += md(["tier"] + allv, [[t] + [tierc[t][v] for v in allv] for t in sorted(tierc, key=str)])
    T["join_by_tier"] = {str(t): dict(c) for t, c in tierc.items()}
    (outd / "tables.md").write_text(s, encoding="utf-8")
    (outd / "tables.json").write_text(json.dumps(T, indent=1, default=str))
    print(s[:3000])


if __name__ == "__main__":
    main()
