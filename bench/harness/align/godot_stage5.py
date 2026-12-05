"""
godot_stage5.py - Godot 4.7.2 P_editor stage 5 on the tower, once stage 4 is pulled and verified.

    python -m bench.harness.align.godot_stage5 --deadline 2026-12-05T07:45 [--gate-phys 20 --gate-commit 24]

Waits for <stage4>/PULL_all.ok and <stage4>/ghidra/PULL_analyzer.ok, then runs stage5_tiers_v3 (FuncTier join
unchanged; the three views of OpenTTD's stage 5) behind a memory gate, with godot_night's watchdog (process tree
killed below --kill-free-gb free) and deadline.  Output: truth/4.7.2/P_editor/chain-msvc-v0.1.0/stage5 (a junction
to C:, like the alignment).  Log: <out>/stage5_log.jsonl.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import time
from pathlib import Path

from bench.harness.align import godot_night as gn
from targets.lab import lab

S4 = lab("godot") / "stage4" / "4.7.2_P_editor"
EXE_SHA = "e9570b94a3987d98a341567d6703d4821eed367ac8f05001a2fea895892ac02a"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--deadline", required=True)
    ap.add_argument("--gate-phys", type=float, default=20)
    ap.add_argument("--gate-commit", type=float, default=24)
    ap.add_argument("--kill-free-gb", type=float, default=3.0)
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args(argv)
    gn.DEADLINE = dt.datetime.fromisoformat(a.deadline)
    from oracle_ts_cpp.project import get
    P = get("godot")
    tdir = P.truth_dir("4.7.2", "P_editor")
    out = tdir / "chain-msvc-v0.1.0" / "stage5"
    if not out.parent.exists():
        raise SystemExit("%s missing: create the junction to C: first" % out.parent)
    out.mkdir(exist_ok=True)
    logp = out / "stage5_log.jsonl"
    gn.log(logp, event="stage5_wait_for_pulls")
    while not ((S4 / "PULL_all.ok").exists() and (S4 / "ghidra" / "PULL_analyzer.ok").exists()):
        if dt.datetime.now() >= gn.DEADLINE:
            gn.log(logp, event="deadline_before_pulls")
            return 1
        time.sleep(60)
    gn.GATES["s5"] = (a.gate_phys, a.gate_commit)
    cmd = [a.python, "-m", "bench.harness.align.stage5_tiers_v3", "--align", str(tdir / "align-msvc-v0.3.0"),
           "--ghidra-dir", str(S4 / "ghidra"), "--inventory", str(S4 / "ghidra" / "inventory_route.jsonl"),
           "--receipt", str(tdir / "build_receipt.json"), "--exe-sha", EXE_SHA, "--tag", "godot-4.7.2-P_editor",
           "--config", "P_editor", "--work", str(out)]
    ok = gn.run_step("s5", cmd, logp, a.kill_free_gb, dict(os.environ))
    gn.log(logp, event="stage5_end", ok=ok)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
