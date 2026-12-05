"""
stage_watch.py - paging record and safety stop for the Godot truth stages (coordinator 2026-12-02 ~08:10:
"Report each stage's real peak and any paging minutes as you did for the link. If a stage pages hard for more than
30 min, stop it cleanly and tell me").

    python stage_watch.py [--hard-minutes 30] [--threshold 1000]

Every 2 s it looks for a running stage process (`pipeline_godot.py --in-child --stages <st> --releases <rel>
--configs <cfg>`) and samples the system counter \\Memory\\Pages Input/sec (the same counter and threshold as
link_gate.py).  A minute whose mean is >= threshold counts as a hard-paging minute.
  - at each stage end: one line in <lab>/truth/stage_paging.jsonl (stage, start, end, minutes, hard minutes, series);
  - when a stage has more than --hard-minutes hard minutes: its pipeline process tree is stopped (taskkill /T of the
    outer pipeline_godot.py of that stage), <lab>/truth/truth_hold.json is written so no further stage starts, and an
    alert `stage_stopped` goes to <lab>/truth/guard_alerts.jsonl.  The peak of the stage is in pipeline_stage_memory.jsonl.
Runs until killed.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc.godot import link_gate  # noqa: E402  (PagesInput)
from targets.binary.pe_x64_msvc.godot import build_godot  # noqa: E402  (LAB)

NOWIN = 0x08000000
LAB = build_godot.LAB


def stage_procs():
    """{(rel, cfg, st): {"child": pid, "outer": pid}} for running stage processes."""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -match 'pipeline_godot\\.py' } "
          "| ForEach-Object { '{0}|{1}|{2}' -f $_.ProcessId, $_.ParentProcessId, $_.CommandLine }")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                       creationflags=NOWIN)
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
        # outer = the topmost pipeline_godot ancestor (the parent-side run of this stage)
        outer, cur = pid, pid
        while cur in by_pid and by_pid[cur][0] in by_pid:
            cur = by_pid[cur][0]
            outer = cur
        out.setdefault(key, {"child": pid, "outer": outer})
    return out


def append(path, rec):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hard-minutes", type=int, default=30)
    ap.add_argument("--threshold", type=float, default=1000)
    a = ap.parse_args()
    pin = link_gate.PagesInput()
    rec_path, alerts = LAB / "truth" / "stage_paging.jsonl", LAB / "truth" / "guard_alerts.jsonl"
    append(alerts, {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": "stage_watch", "event": "stage_watch_start",
                    "counter_ok": pin.ok, "hard_minutes": a.hard_minutes, "threshold": a.threshold})
    cur, st = None, None          # current stage key and its record
    acc, t_min, tick, procs = [], time.time(), 0, {}
    while True:
        tick += 1
        if tick % 5 == 1:                                          # process list every 10 s (a PowerShell call)
            procs = stage_procs()
        key = next(iter(procs), None) if procs else None
        if cur and key != cur:                                     # stage ended (or another began)
            st["t_end"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            append(rec_path, st)
            cur, st = None, None
        if key and not cur:
            cur, acc, t_min = key, [], time.time()
            st = {"release": key[0], "config": key[1], "stage": key[2], "t_start": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "threshold_pages_input_per_s": a.threshold, "minutes": [], "hard_minutes": 0}
        v = pin.sample()
        if cur and v is not None:
            acc.append(v)
        if cur and time.time() - t_min >= 60 and acc:
            mean = sum(acc) / len(acc)
            st["minutes"].append(round(mean))
            st["hard_minutes"] += mean >= a.threshold
            acc, t_min = [], time.time()
            if st["hard_minutes"] > a.hard_minutes:
                outer = procs.get(cur, {}).get("outer")
                why = "hard paging for %d minutes (> %d; >= %d pages input/s)" % (st["hard_minutes"], a.hard_minutes, a.threshold)
                (LAB / "truth" / "truth_hold.json").write_text(json.dumps(
                    {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "why": why, "stage": list(cur),
                     "release_by": "delete this file on the coordinator's word"}), encoding="utf-8")
                if outer:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(outer)], capture_output=True, creationflags=NOWIN)
                st["stopped"] = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "why": why, "outer_pid": outer}
                append(alerts, {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": "stage_watch", "event": "stage_stopped",
                                "stage": list(cur), "why": why})
        time.sleep(2)


if __name__ == "__main__":
    main()
