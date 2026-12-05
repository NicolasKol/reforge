"""
stage_watch_v2.py - stage_watch.py (unchanged, imported) with one difference: it also sees the capped grade
children of night_rest_godot.py (`night_rest_godot.py --in-child --stages <what> --releases <rel> --configs <cfg>`),
so the 30-minute hard-paging stop covers them too (2026-12-02 night shift).  Same counter, threshold, record file
(truth/stage_paging.jsonl), hold file and alert.  The outer process stopped on a hard-paging stop is the topmost
pipeline_godot.py / night_rest_godot.py ancestor, i.e. night_rest_godot.py itself when it is running: the whole
night run stops and truth_hold.json is written.

    python stage_watch_v2.py [--hard-minutes 30] [--threshold 1000]
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bench.lab.godot import stage_watch  # noqa: E402

VERSION = "stage_watch.2"


def stage_procs():
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -match "
          "'(pipeline_godot|night_rest_godot)\\.py' } | ForEach-Object { '{0}|{1}|{2}' -f $_.ProcessId, $_.ParentProcessId, $_.CommandLine }")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                       creationflags=stage_watch.NOWIN)
    rows = []
    for ln in r.stdout.splitlines():
        parts = ln.split("|", 2)
        if len(parts) == 3:
            rows.append((int(parts[0]), int(parts[1]), parts[2]))
    by_pid = {p: (pp, c) for p, pp, c in rows}
    out = {}
    for pid, ppid, cmd in rows:
        if "--in-child" not in cmd:
            continue
        toks = cmd.split()

        def arg(name):
            return toks[toks.index(name) + 1] if name in toks and toks.index(name) + 1 < len(toks) else None
        key = (arg("--releases"), arg("--configs"), arg("--stages"))
        outer, cur = pid, pid
        while cur in by_pid and by_pid[cur][0] in by_pid:
            cur = by_pid[cur][0]
            outer = cur
        out.setdefault(key, {"child": pid, "outer": outer})
    return out


stage_watch.stage_procs = stage_procs

if __name__ == "__main__":
    stage_watch.main()
