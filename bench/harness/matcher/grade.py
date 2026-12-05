"""
grade.py - the only way the tool loop consults the grader. Every call is counted and logged.

    python grade.py <claims.jsonl> --side dev|heldback|baseline --experiment <id> [--note text]

Runs grade_pilot.py grade --json (aggregate counts only), appends one line to
<lab>/tool_loop/grader_consultations.jsonl {n, time, side, experiment, claims file, sha, counts},
and prints a table per (kind, route, grade) summed over origin classes.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import subprocess
import sys
from pathlib import Path
from targets.lab import lab_root

HERE = Path(__file__).resolve().parent
from bench.harness.common import judges
GRADER_PY = judges.python()
GRADER = judges.JUDGE_MSVC / "grade_pilot.py"
import os as _os
if _os.environ.get("TOOL_LOOP_GRADER") == "controls":
    # recall-controls grader: runs grade_pilot unchanged, adds the renamed builds, the model-written set and
    # the 16.0-RC1 strata split
    GRADER = judges.JUDGE_MSVC / "grade_controls.py"
elif _os.environ.get("TOOL_LOOP_GRADER") == "godot":
    # Godot held-out pair (2026-12-02): pilot_godot's grader, same CLI and output as grade_pilot.py
    GRADER = judges.JUDGE_MSVC / "grade_godot.py"
LAB = lab_root() / "tool_loop"
LOG = LAB / "grader_consultations.jsonl"


def consultations():
    if not LOG.exists():
        return []
    return [json.loads(l) for l in LOG.read_text(encoding="utf-8").splitlines() if l.strip()]


def grade(claims, side, experiment, note=""):
    import os
    env = dict(os.environ, REFORGE_GRADER_WHO="tool_loop %s %s" % (side, experiment))   # label in GRADER_LOG.jsonl
    r = subprocess.run([str(GRADER_PY), "-X", "utf8", str(GRADER), "grade", str(claims), "--json"],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode:
        raise SystemExit("grader failed: %s" % r.stderr[-2000:])
    out = json.loads(r.stdout[r.stdout.index("{"):])
    prev = consultations()
    rec = {"n": len(prev) + 1, "time": datetime.datetime.now().isoformat(timespec="seconds"), "side": side,
           "experiment": experiment, "claims": str(claims), "note": note,
           "release": out.get("release"), "config": out.get("config"), "counterpart": out.get("counterpart"),
           "kinds": out.get("kinds"), "counts": out.get("counts"),
           "denominators": out.get("oracle_distinct_function_starts_by_origin"), "raw": out}
    LAB.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


def table(rec, kinds=None):
    """{(kind, route): Counter(grade)} from either grader output shape (old: counts list; new: kinds.by_route)."""
    t = collections.defaultdict(collections.Counter)
    if rec.get("counts"):
        for c in rec["counts"]:
            if kinds and c["kind"] not in kinds:
                continue
            t[(c["kind"], c["route"])][c["grade"]] += c["n"]
        return t
    for k, kd in (rec.get("kinds") or {}).items():
        if kinds and k not in kinds:
            continue
        for r, g in kd.get("by_route", {}).items():
            for gr, n in g.items():
                if isinstance(n, int):
                    t[(k, r)][gr] += n
    return t


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("claims")
    ap.add_argument("--side", required=True, choices=["dev", "heldback", "baseline"])
    ap.add_argument("--experiment", required=True)
    ap.add_argument("--note", default="")
    a = ap.parse_args(argv)
    rec = grade(a.claims, a.side, a.experiment, a.note)
    print("consultation #%d (%s) %s/%s" % (rec["n"], rec["side"], rec["release"], rec["config"]))
    for (k, r), c in sorted(table(rec).items()):
        print("%-16s %-40s %s" % (k, r, dict(c)))


if __name__ == "__main__":
    main()
