"""Grade the checker's verdicts on the matcher's OpenTTD pairs: the only route to truth in this stage.

python openttd_grade.py <data/openttd> <set> <tool_loop run dir> --label L [--evidence code|step] [--dry]

Writes <data>/claims/<set>_<evidence>.jsonl: one function_pair claim per checked pair (claim on the newer build at
address b, counterpart a in the older build: the matcher's claim unchanged), route = 'verdict:<checker verdict>',
attrs.evidence = the matcher's truth-free code class (or its step). Runs grade_pilot.py grade --json (aggregate
counts only, groups under 25 claims are counted in the totals only) and appends one line to
<data>/grader_consultations.jsonl. --dry writes the claims and prints group sizes without consulting the grader.
"""
import argparse
import collections
import datetime
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bench.harness.common import judges
GRADER_PY = judges.python()
GRADER = judges.JUDGE_MSVC / "grade_pilot.py"
# 2026-12-01: Godot pairs go to the Godot grading command (grade_pilot.py unchanged on the Godot truth tree)
GRADERS = {"openttd": GRADER, "godot": judges.JUDGE_MSVC / "grade_godot.py"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("set")
    ap.add_argument("runjson_dir")
    ap.add_argument("--label", required=True)
    ap.add_argument("--evidence", default="code", choices=["code", "step", "codeclass"])
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--split-bounded", action="store_true", help="route BOUNDED by reason: image-normalised vs other")
    ap.add_argument("--grader", default="openttd", choices=sorted(GRADERS))
    a = ap.parse_args()
    d = Path(a.data)
    rjp = Path(a.runjson_dir) / "run.json"
    rj = json.loads(rjp.read_text()) if rjp.exists() else {}
    if not (rj.get("sha_old") and rj.get("sha_new")):
        raise SystemExit(f"{rjp}: no sha_old/sha_new; pass the matcher run dir that has them")
    rows = []
    for p in sorted((d / "runs" / a.set / "records").glob("*.json")):
        r = json.loads(p.read_text())
        ri = r["route_info"]
        ev = {"code": "code:" + ri["code"], "step": "step:" + ri["step"],
              "codeclass": "code:" + ("exact" if ri["code"] == "exact" else "changed")}[a.evidence]
        rows.append({"binary_sha256": rj["sha_new"], "kind": "function_pair", "address": ri["b"], "value": None,
                     "route": "verdict:" + r["verdict"] + (
                         (":imgnorm" if "image_pointer" in (r.get("reason") or "") else ":other")
                         if a.split_bounded and r["verdict"] == "BOUNDED" else ""),
                     "attrs": {"evidence": ev, "counterpart": {"binary_sha256": rj["sha_old"], "address": ri["a"]}}})
    out = d / "claims" / f"{a.set}_{a.evidence}{'_splitB' if a.split_bounded else ''}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="\n") as fh:
        for c in rows:
            fh.write(json.dumps(c) + "\n")
    sizes = collections.Counter(c["route"] for c in rows)
    print(len(rows), "claims;", dict(sizes))
    print("evidence groups:", dict(collections.Counter(c["attrs"]["evidence"] for c in rows)))
    if a.dry:
        return
    env = dict(os.environ, REFORGE_GRADER_WHO=f"proof_check openttd {a.label}")
    r = subprocess.run([str(GRADER_PY), "-X", "utf8", str(GRADERS[a.grader]), "grade", str(out), "--json"],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode:
        raise SystemExit("grader failed: " + r.stderr[-2000:])
    res = json.loads(r.stdout[r.stdout.index("{"):])
    log = d / "grader_consultations.jsonl"
    n = sum(1 for _ in open(log)) + 1 if log.exists() else 1
    with open(log, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps({"n": n, "time": datetime.datetime.now().isoformat(timespec="seconds"), "label": a.label,
                             "claims": str(out), "set": a.set, "grader": a.grader, "evidence": a.evidence, "raw": res}) + "\n")
    print(f"consultation #{n}")
    for k, kd in (res.get("kinds") or {}).items():
        for route, g in sorted(kd.get("by_route", {}).items()):
            print(f"{k:14s} {route:24s} {g}")
        for ev, g in sorted(kd.get("by_evidence", {}).items()):
            print(f"{k:14s} evidence {ev:24s} {g}")
    if res.get("counts"):
        print(json.dumps(res["counts"])[:3000])


if __name__ == "__main__":
    main()
