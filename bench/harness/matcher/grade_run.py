"""
grade_run.py - grade every claims file of one run_loop output folder (one consultation per file, all logged).

    python grade_run.py <run folder>/<pair folder> --side dev|heldback --experiment <id> [--only a,b]

Writes <pair folder>/grades.json: {file: {grades, by_route, by_evidence, denominator, consultation}}.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from bench.harness.matcher import grade

FILES = ["claims_pairs_step.jsonl", "claims_pairs_conf.jsonl", "claims_pairs_noO_step.jsonl",
         "claims_fuzzy_curve.jsonl", "claims_fuzzy_alone.jsonl", "claims_keys.jsonl", "claims_keys_hash.jsonl"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--side", required=True, choices=["dev", "heldback"])
    ap.add_argument("--experiment", required=True)
    ap.add_argument("--only", default="")
    a = ap.parse_args(argv)
    folder = Path(a.folder)
    files = FILES + sorted(p.name for p in folder.glob("claims_names_*.jsonl"))
    if a.only:
        files = [f for f in files if any(o in f for o in a.only.split(","))]
    out_p = folder / "grades.json"
    out = json.loads(out_p.read_text(encoding="utf-8")) if out_p.exists() else {}
    for f in files:
        p = folder / f
        if not p.exists() or p.stat().st_size == 0:
            continue
        rec = grade.grade(p, a.side, "%s:%s:%s" % (a.experiment, folder.name, f))
        kinds = rec["raw"].get("kinds", {})
        k = next(iter(kinds.values())) if kinds else {}
        out[f] = {"consultation": rec["n"], "release": rec["release"], "config": rec["config"],
                  "counterpart": rec.get("counterpart"), "claims": k.get("claims"), "graded": k.get("graded"),
                  "grades": k.get("grades"), "by_route": k.get("by_route"), "by_evidence": k.get("by_evidence"),
                  "denominator": k.get("denominator"), "by_origin": k.get("by_origin")}
        g = k.get("grades", {})
        right = sum(v for kk, v in g.items() if kk.startswith("RIGHT"))
        wrong = sum(v for kk, v in g.items() if kk.startswith("WRONG"))
        den = (k.get("denominator") or {})
        print("#%d %-34s claims %6s right %6d wrong %4d  paired-right/denominator %s/%s" % (
            rec["n"], f, k.get("claims"), right, wrong, den.get("of_these_paired_right"), den.get("functions")))
    out_p.write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
