"""
godot_stage5_v4.py - Godot 4.7.2 P_editor stage 5 with stage5_tiers_v4 (projected Ghidra inputs, streamed views,
one process per view) behind godot_night's memory gate, watchdog (process tree killed below --kill-free-gb free)
and deadline.

    python -m bench.harness.align.godot_stage5_v4 --deadline 2026-12-05T07:45 --gate-phys G --gate-commit C
           [--slice-mod N --slice-keep K --work DIR]     (probe on a slice of the oracle functions)

Full run output: truth/4.7.2/P_editor/chain-msvc-v0.1.0/stage5_v4 (on C: through the existing junction).
Ghidra inputs: the projection written once by `stage5_tiers_v4 project` (projection.json holds both hash lists).
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

from bench.harness.align import godot_night as gn
from targets.lab import lab

S4 = lab("godot") / "stage4" / "4.7.2_P_editor"
PROJ = lab("godot") / "stage5_v4_proj" / "4.7.2_P_editor"
EXE_SHA = "e9570b94a3987d98a341567d6703d4821eed367ac8f05001a2fea895892ac02a"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--deadline", required=True)
    ap.add_argument("--gate-phys", type=float, required=True)
    ap.add_argument("--gate-commit", type=float, required=True)
    ap.add_argument("--kill-free-gb", type=float, default=3.0)
    ap.add_argument("--slice-mod", type=int, default=0)
    ap.add_argument("--slice-keep", type=int, default=0)
    ap.add_argument("--work", type=Path, default=None)
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args(argv)
    gn.DEADLINE = dt.datetime.fromisoformat(a.deadline)
    from oracle_ts_cpp.project import get
    tdir = get("godot").truth_dir("4.7.2", "P_editor")
    out = a.work or tdir / "chain-msvc-v0.1.0" / "stage5_v4"
    out.mkdir(parents=True, exist_ok=True)
    logp = out / "stage5_log.jsonl"
    step = "s5v4" if not a.slice_mod else "s5v4_probe_%d_%d" % (a.slice_keep, a.slice_mod)
    gn.GATES[step] = (a.gate_phys, a.gate_commit)
    cmd = [a.python, "-m", "bench.harness.align.stage5_tiers_v4", "--align", str(tdir / "align-msvc-v0.3.0"),
           "--ghidra-dir", str(S4 / "ghidra"), "--ghidra-projected", str(PROJ),
           "--inventory", str(S4 / "ghidra" / "inventory_route.jsonl"),
           "--receipt", str(tdir / "build_receipt.json"), "--exe-sha", EXE_SHA, "--tag", "godot-4.7.2-P_editor",
           "--config", "P_editor", "--work", str(out)]
    if a.slice_mod:
        cmd += ["--slice-mod", str(a.slice_mod), "--slice-keep", str(a.slice_keep)]
    gn.log(logp, event="stage5_v4_begin", step=step, gates=gn.GATES[step], deadline=a.deadline)
    ok = gn.run_step(step, cmd, logp, a.kill_free_gb, dict(os.environ))
    gn.log(logp, event="stage5_v4_end", step=step, ok=ok)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
