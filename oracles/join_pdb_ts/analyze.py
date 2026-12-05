"""
analyze.py - tables for ALIGN_MSVC.md from one or more join runs (read-only over the outputs).

    python analyze.py --release 15.3 --config P --runs <join dir name> [<join dir name> ...] [--out <json>]

Per run: verdict x reason counts; verdicts by the PDB oracle's origin class; for MATCH a name-agreement
proxy (last name component of the PDB record vs of the best TS function, template arguments stripped) -
a diagnostic for how often a MATCH points at the right function, not a gate; lambdas; replication.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import re

from oracle_ts_cpp.common import out_dir


def strip_templates(s: str) -> str:
    out, depth = [], 0
    i = 0
    while i < len(s):
        c = s[i]
        if s.startswith("operator<", i) or s.startswith("operator>", i):
            j = i + len("operator")
            while j < len(s) and s[j] in "<>=":
                j += 1
            out.append(s[i:j])
            i = j
            continue
        if c == "<":
            depth += 1
        elif c == ">" and depth:
            depth -= 1
        elif depth == 0:
            out.append(c)
        i += 1
    return "".join(out)


LAMBDA_BODY = re.compile(r"<lambda_[^>]*>::operator\(\)(<.*>)?$")


def is_lambda_body(name) -> bool:
    """The record IS a lambda body (closure operator()), not a template instantiated with a lambda type."""
    return bool(name) and bool(LAMBDA_BODY.search(name))


def short_pdb(name: str | None) -> str | None:
    if not name:
        return None
    if is_lambda_body(name):
        return "<lambda>"
    n = strip_templates(name)
    n = n.split("(")[0] if not n.startswith("operator()") else n
    return n.split("::")[-1].strip()


def short_ts(name: str | None) -> str | None:
    if not name:
        return None
    if name == "<lambda>":
        return name
    n = strip_templates(name).replace(" ", "")
    return n.split("::")[-1]


def iter_pairs(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        f.readline()
        for line in f:
            line = line.rstrip("\n").rstrip(",")
            if not line.startswith("{"):
                if line.startswith("], \"non_targets\""):
                    break
                continue
            yield json.loads(line)


def analyze_run(base, run):
    jdir = base / "join" / run
    rep = json.loads((jdir / "alignment_report.json").read_text(encoding="utf-8"))
    v = collections.Counter()
    vr = collections.Counter()
    by_origin = collections.defaultdict(collections.Counter)
    name_agree = collections.Counter()
    name_agree_origin = collections.defaultdict(collections.Counter)
    name_agree_split = collections.defaultdict(collections.Counter)
    lam = collections.Counter()
    disagree_examples = []
    ratio_hist = collections.Counter()
    for p in iter_pairs(jdir / "alignment_pairs.json.gz"):
        verdict = p["verdict"]
        v[verdict] += 1
        for r in p["reasons"]:
            vr[(verdict, r)] += 1
        o = p.get("pdb_origin")
        by_origin[o][verdict] += 1
        is_lambda = is_lambda_body(p["dwarf_function_name"])
        if verdict == "MATCH":
            a, b = short_pdb(p["dwarf_function_name"]), short_ts(p["best_ts_function_name"])
            ok = "agree" if a is not None and a == b else "ts_name_missing" if b is None else "disagree"
            name_agree[ok] += 1
            name_agree_origin[o][ok] += 1
            folded = p.get("pdb_folded_group_rva") is not None
            lam_t = is_lambda_body(p["dwarf_function_name"])
            name_agree_split["%s / %s / %s" % (o, "folded" if folded else "not_folded", "lambda" if lam_t else "named")][ok] += 1
            if ok == "disagree" and len(disagree_examples) < 40 and o == "openttd":
                disagree_examples.append([p["dwarf_function_name"][:100], p["best_ts_function_name"], p["overlap_ratio"]])
            ratio_hist["1.0" if p["overlap_ratio"] >= 1.0 else ">=0.95" if p["overlap_ratio"] >= 0.95 else ">=0.7"] += 1
        if is_lambda:
            b = short_ts(p["best_ts_function_name"]) if p["best_ts_function_name"] is not None or verdict != "NO_MATCH" else None
            lam["%s / best is %s" % (verdict, "lambda" if b == "<lambda>" else "none" if p["best_ts_func_id"] is None else "a named function")] += 1
    return {"run": run, "pair_counts": rep["pair_counts"], "reason_counts": rep["reason_counts"],
            "verdict_reason": {"%s %s" % k: n for k, n in sorted(vr.items())},
            "by_origin": {k: dict(c) for k, c in sorted(by_origin.items(), key=lambda kv: str(kv[0]))},
            "match_name_agreement": dict(name_agree),
            "match_name_agreement_by_origin": {k: dict(c) for k, c in sorted(name_agree_origin.items(), key=lambda kv: str(kv[0]))},
            "match_name_agreement_by_origin_fold_lambda": {k: dict(c) for k, c in sorted(name_agree_split.items())},
            "match_overlap_ratio": dict(ratio_hist), "lambdas": dict(lam),
            "disagree_examples_openttd": disagree_examples, "equivalence_check": rep.get("equivalence_check"),
            "additional_counts": rep.get("additional_counts"), "seconds": rep.get("seconds"),
            "ts_functions_indexed": rep.get("ts_functions_indexed"), "index_entries": rep.get("index_entries")}


def verdicts_of(base, run):
    return {p["dwarf_function_id"]: (p["verdict"], p.get("pdb_origin"), p["reasons"]) for p in iter_pairs(base / "join" / run / "alignment_pairs.json.gz")}


def compare(base, a, b):
    va, vb = verdicts_of(base, a), verdicts_of(base, b)
    m = collections.Counter()
    mo = collections.Counter()
    for k, (x, o, _) in va.items():
        y = vb[k][0]
        m["%s -> %s" % (x, y)] += 1
        if o == "openttd":
            mo["%s -> %s" % (x, y)] += 1
    return {"from": a, "to": b, "transitions_all": dict(sorted(m.items())), "transitions_openttd": dict(sorted(mo.items()))}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--compare", nargs=2, action="append", default=[])
    a = ap.parse_args(argv)
    base = out_dir(a.release, a.config)
    res = [analyze_run(base, r) for r in a.runs] + [compare(base, x, y) for x, y in a.compare]
    s = json.dumps(res, indent=1)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(s)
    print(s)


if __name__ == "__main__":
    main()
