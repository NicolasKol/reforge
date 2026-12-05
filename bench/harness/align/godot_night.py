"""
godot_night.py - the Godot alignment run (align-msvc-v0.3.0, stages 2a, 2b, 3), one heavy step at a time,
each behind a memory gate, with a host-memory watchdog.  Meant to run unattended (overnight).

    python -m bench.harness.align.godot_night --release 4.7.2 --config P_editor --not-before 21:00 [--steps ...]

Steps (in order; a step whose done-marker exists is skipped, so a stopped run resumes):
  dump      spike pdbdump (the OpenTTD lab's compiled copy, unchanged) -> raw DIA dump on C:
  lines     oracle_pdb.lines v0.3.0 --project godot
  pre       oracle_ts_cpp.preprocess_ts --project godot (all TUs, 4 workers)
  ts_aw     bench.harness.align.build_ts_outputs --variant as_written --write-origin
  ts_fin    bench.harness.align.build_ts_outputs --variant D_all_defs_lambdas
  join      join_pdb_ts.join_v3 --project godot
Gate before a step: physical free >= need_phys and commit free >= need_commit (GB), checked every 60 s.
Watchdog during a step: the step's process tree is killed when physical free drops below --kill-free-gb; the
step is then marked failed and the run stops (nothing is retried automatically).
Log: <out>/night_log.jsonl (one line per event, with the gate values and the step's peak).
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

GATES = {"dump": (8, 10), "lines": (18, 22), "pre": (8, 10), "ts_aw": (6, 8), "ts_fin": (6, 8), "join": (10, 12)}
STEPS = ["dump", "lines", "pre", "ts_aw", "ts_fin", "join"]
DEADLINE = None


def mem():
    class M(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("tp", ctypes.c_ulonglong),
                    ("ap", ctypes.c_ulonglong), ("tf", ctypes.c_ulonglong), ("af", ctypes.c_ulonglong),
                    ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]
    m = M()
    m.dwLength = ctypes.sizeof(M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return round(m.ap / 1e9, 2), round(m.af / 1e9, 2)


def log(path, **kw):
    kw["t"] = dt.datetime.now().isoformat(timespec="seconds")
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(kw) + "\n")
    print(json.dumps(kw), flush=True)


def tree_kill(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def run_step(name, cmd, logp, kill_free, env):
    need_p, need_c = GATES[name]
    while True:
        p, c = mem()
        if DEADLINE and dt.datetime.now() >= DEADLINE:
            log(logp, event="deadline_before_start", step=name)
            return False
        if p >= need_p and c >= need_c:
            break
        log(logp, event="gate_wait", step=name, phys_free=p, commit_free=c, need_phys=need_p, need_commit=need_c)
        time.sleep(60)
    log(logp, event="start", step=name, phys_free=p, commit_free=c, cmd=cmd)
    t0 = time.time()
    with open(logp.parent / ("step_%s.log" % name), "w", encoding="utf-8") as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env)
        low, killed = 99.0, None
        stopped = False
        while proc.poll() is None:
            p, c = mem()
            low = min(low, p)
            if p < kill_free:
                killed = {"phys_free": p, "commit_free": c}
                tree_kill(proc.pid)
                break
            if DEADLINE and dt.datetime.now() >= DEADLINE:
                stopped = True
                tree_kill(proc.pid)
                break
            time.sleep(5)
        rc = proc.wait()
    log(logp, event="end", step=name, returncode=rc, seconds=round(time.time() - t0, 1), lowest_phys_free=low,
        killed_for_memory=killed, stopped_at_deadline=stopped)
    return rc == 0 and killed is None and not stopped


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", default="4.7.2")
    ap.add_argument("--config", default="P_editor")
    ap.add_argument("--not-before", default=None, help="HH:MM local time")
    ap.add_argument("--steps", nargs="*", default=STEPS)
    ap.add_argument("--kill-free-gb", type=float, default=3.0)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--deadline", default=None, help="YYYY-MM-DDTHH:MM: the running step is stopped (process tree killed) "
                    "and no further step starts after this time; the tower must be free for other use")
    ap.add_argument("--gate", action="append", default=[], metavar="STEP=PHYS,COMMIT",
                    help="override one step's gate (GB), e.g. lines=10,14; logged in night_start. Added 2026-12-04 "
                         "after the measured 2a peak (ALIGN_MSVC section 13.4)")
    a = ap.parse_args(argv)
    for g in a.gate:
        s, v = g.split("=")
        p, c = (float(x) for x in v.split(","))
        if s not in GATES:
            raise SystemExit("unknown step in --gate: %s" % s)
        GATES[s] = (p, c)
    global DEADLINE
    DEADLINE = dt.datetime.fromisoformat(a.deadline) if a.deadline else None
    from oracle_ts_cpp.common import SCRATCH
    from oracle_ts_cpp.project import get
    P = get("godot")
    rel, cfg = a.release, a.config
    tdir = P.truth_dir(rel, cfg)
    out = tdir / "align-msvc-v0.3.0"
    if not out.exists():
        raise SystemExit("%s missing: create the junction to C: first" % out)
    logp = out / "night_log.jsonl"
    work_root = SCRATCH / ("godot_%s_%s" % (rel, cfg))
    rawp = SCRATCH / "raw" / ("pdb_raw_godot_%s_%s.jsonl" % (rel, cfg))
    pdbdump = P.lab.parent / "openttd" / "tools" / "spike_pdbdump" / "tools" / "pdbdump.exe"
    dll = r"C:\Program Files\Microsoft Visual Studio\18\Insiders\DIA SDK\bin\amd64\msdia140.dll"
    py = a.python
    rr = ["--release", rel, "--config", cfg]
    cmds = {
        "dump": [str(pdbdump), str(tdir / P.pdb_name), str(rawp), dll],
        "lines": [py, "-m", "oracle_pdb.lines", "--project", "godot", *rr, "--raw", str(rawp), "--out", str(out / "oracle_pdb_lines")],
        "pre": [py, "-m", "oracle_ts_cpp.preprocess_ts", "--project", "godot", *rr, "--jobs", "4"],
        "ts_aw": [py, "-m", "bench.harness.align.build_ts_outputs", *rr, "--variant", "as_written", "--write-origin",
                  "--work-root", str(work_root), "--out-base", str(out)],
        "ts_fin": [py, "-m", "bench.harness.align.build_ts_outputs", *rr, "--variant", "D_all_defs_lambdas",
                   "--work-root", str(work_root), "--out-base", str(out)],
        "join": [py, "-m", "join_pdb_ts.join_v3", "--project", "godot", *rr, "--inputs", str(out), "--out", str(out / "join_v3")],
    }
    if a.not_before:
        hh, mm = map(int, a.not_before.split(":"))
        while dt.datetime.now().time() < dt.time(hh, mm) and dt.datetime.now().hour >= 7:
            time.sleep(60)
    log(logp, event="night_start", steps=a.steps, phys_commit=mem(), gates=GATES, deadline=a.deadline)
    env = dict(os.environ)
    for s in STEPS:
        if s not in a.steps:
            continue
        done = out / (".done_" + s)
        if done.exists():
            log(logp, event="skip_done", step=s)
            continue
        if s == "dump":
            rawp.parent.mkdir(parents=True, exist_ok=True)
        if not run_step(s, cmds[s], logp, a.kill_free_gb, env):
            log(logp, event="night_stop", failed_step=s)
            return 1
        done.write_text(dt.datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    log(logp, event="night_end", phys_commit=mem())
    return 0


if __name__ == "__main__":
    sys.exit(main())
