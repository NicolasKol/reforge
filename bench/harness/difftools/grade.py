"""The only way this evaluation consults the grader. Every call is numbered and logged.

    python grade.py <pair> <tool dir> headline|breakdown

Runs recall_controls\\grade_controls.py grade <claims> --json (it wraps grade_pilot.py unchanged),
saves the output as grade_<which>.json next to the claims and appends one line to
out\\CONSULTATIONS.jsonl. Refuses to grade the same claims file twice.
"""
import datetime
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from bench.harness.common import judges
from bench.harness.difftools.run import OUT, NO_WINDOW  # noqa: E402

GRADER_PY = judges.python()
GRADER = judges.JUDGE_MSVC / "grade_controls.py"
LOG = OUT / "CONSULTATIONS.jsonl"
# Godot (2026-12-02): grade_godot.py runs grade_pilot.py unchanged on the Godot truth; no loose identity there
GODOT_GRADER_PY = judges.python()
GODOT_GRADER = judges.JUDGE_MSVC / "grade_godot.py"


def summarize(raw):
    k = raw["kinds"]["function_pair"]
    g = k["grades"]
    right = sum(v for x, v in g.items() if x.startswith("RIGHT") and isinstance(v, int))
    wrong = sum(v for x, v in g.items() if x.startswith("WRONG") and isinstance(v, int))
    den = k["denominator"]
    s = {"claims": k["claims"], "graded": k["graded"], "not_graded": k.get("not_graded_small_groups"),
         "right": right, "wrong": wrong, "other": k["graded"] - right - wrong,
         "wrong_rate": round(wrong / (right + wrong), 4) if right + wrong else None,
         "denominator": den["functions"], "paired_right": den["of_these_paired_right"],
         "coverage": round(den["of_these_paired_right"] / den["functions"], 4)}
    if "loose" in k:
        s["loose_present"] = True
    return s


def main():
    pid, tool, which = sys.argv[1:4]
    if which.startswith("inventory"):  # pid = build name, tool = "ghidra"
        d = OUT / "builds" / pid
    else:
        d = OUT / "pairs" / pid / tool
    claims = d / f"claims_{which}.jsonl"
    sha = hashlib.sha256(claims.read_bytes()).hexdigest()
    prev = [json.loads(l) for l in LOG.read_text().splitlines()] if LOG.exists() else []
    if any(p["claims_sha256"] == sha for p in prev):
        raise SystemExit(f"already graded: {claims}")
    env = dict(os.environ, REFORGE_GRADER_WHO=f"diff-tools-eval {pid} {tool} {which}")
    gpy, gr = GRADER_PY, GRADER
    if pid.startswith("godot"):  # 2026-12-02: Godot pair -> pilot_godot's grader, as the tool loop used it
        gpy, gr = GODOT_GRADER_PY, GODOT_GRADER
    r = subprocess.run([str(gpy), "-X", "utf8", str(gr), "grade", str(claims), "--json"],
                       capture_output=True, text=True, encoding="utf-8", env=env, creationflags=NO_WINDOW)
    if r.returncode:
        raise SystemExit("grader failed: " + r.stderr[-3000:])
    raw = json.loads(r.stdout[r.stdout.index("{"):])
    (d / f"grade_{which}.json").write_text(json.dumps(raw, indent=1))
    rec = {"n": len(prev) + 1, "time": datetime.datetime.now().isoformat(timespec="seconds"),
           "pair": pid, "tool": tool, "which": which, "claims": str(claims), "claims_sha256": sha,
           "summary": summarize(raw) if not which.startswith("inventory") else
           {k: {"claims": v.get("claims"), "graded": v.get("graded"), "grades": v.get("grades")}
            for k, v in raw["kinds"].items()}}
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")
    print(json.dumps(rec, indent=1))


if __name__ == "__main__":
    main()
