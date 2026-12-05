"""
capped_run.py - run one command inside a Windows job object with a hard memory cap, and PAUSE it (suspend, not kill)
when its private memory passes a soft limit or the machine's available memory runs low. Harness, not a tool: it
changes nothing the command computes.

    python capped_run.py <run dir> --soft-gb 8 --hard-gb 10 --min-avail-gb 1.5 -- <command ...>

Writes to <run dir>:
  capped_run.log     the command's stdout/stderr, each line prefixed with seconds since start
  memlog.csv         every second: t, private GB, working set GB, machine available GB, state
  capped_run.json    limits, start/end, exit code, peaks (process and job), pause events
  PAUSED.json        only while paused: why, when, pid. Create RESUME or KILL in <run dir> to continue or stop.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
GB = 1024 ** 3


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class BASIC_LIMIT(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class EXT_LIMIT(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class PMC_EX(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


class MEMSTATUS(ctypes.Structure):
    _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


JOB_OBJECT_LIMIT_JOB_MEMORY = 0x200
JobObjectExtendedLimitInformation = 9
k32.CreateJobObjectW.restype = wt.HANDLE
k32.GetCurrentProcess.restype = wt.HANDLE


def avail_gb():
    m = MEMSTATUS()
    m.dwLength = ctypes.sizeof(m)
    k32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / GB


def commit_headroom_gb():
    m = MEMSTATUS()
    m.dwLength = ctypes.sizeof(m)
    k32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPageFile / GB   # commit limit minus commit charge


def proc_mem(h):
    c = PMC_EX()
    c.cb = ctypes.sizeof(c)
    k32.K32GetProcessMemoryInfo(wt.HANDLE(h), ctypes.byref(c), c.cb)
    return c


def job_info(job):
    e = EXT_LIMIT()
    k32.QueryInformationJobObject(wt.HANDLE(job), JobObjectExtendedLimitInformation, ctypes.byref(e), ctypes.sizeof(e), None)
    return e


k32.OpenProcess.restype = wt.HANDLE
_handles = {}


def job_procs(job):
    """Handles of every process in the job except this launcher (the venv python.exe is a stub that starts the real
    interpreter as a child, so the command's memory lives in a grandchild)."""
    class PIDLIST(ctypes.Structure):
        _fields_ = [("Assigned", wt.DWORD), ("InList", wt.DWORD), ("Ids", ctypes.c_size_t * 256)]
    pl = PIDLIST()
    k32.QueryInformationJobObject(wt.HANDLE(job), 3, ctypes.byref(pl), ctypes.sizeof(pl), None)
    me = k32.GetCurrentProcessId()
    out = []
    for pid in list(pl.Ids)[:pl.InList]:
        if pid == me:
            continue
        if pid not in _handles:
            _handles[pid] = k32.OpenProcess(0x1000 | 0x0800 | 0x0400 | 0x0010 | 0x0001, False, pid)
        if _handles[pid]:
            out.append((pid, _handles[pid]))
    return out


def job_mem(job):
    priv = ws = peak_pf = peak_ws = 0
    for pid, h in job_procs(job):
        c = proc_mem(h)
        priv += c.PrivateUsage
        ws += c.WorkingSetSize
        peak_pf = max(peak_pf, c.PeakPagefileUsage)
        peak_ws = max(peak_ws, c.PeakWorkingSetSize)
    return priv / GB, ws / GB, peak_pf / GB, peak_ws / GB


def job_suspend(job, resume=False):
    for pid, h in job_procs(job):
        (ntdll.NtResumeProcess if resume else ntdll.NtSuspendProcess)(wt.HANDLE(h))


def main():
    i = sys.argv.index("--")
    opts, cmd = sys.argv[1:i], sys.argv[i + 1:]
    rundir = Path(opts[0])
    rundir.mkdir(parents=True, exist_ok=True)
    soft = float(opts[opts.index("--soft-gb") + 1])
    hard = float(opts[opts.index("--hard-gb") + 1])
    min_avail = float(opts[opts.index("--min-avail-gb") + 1])
    min_commit = float(opts[opts.index("--min-commit-gb") + 1]) if "--min-commit-gb" in opts else 0.0

    job = k32.CreateJobObjectW(None, None)
    e = EXT_LIMIT()
    e.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_JOB_MEMORY
    e.JobMemoryLimit = int(hard * GB)
    if not k32.SetInformationJobObject(wt.HANDLE(job), JobObjectExtendedLimitInformation, ctypes.byref(e), ctypes.sizeof(e)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
    # this launcher joins the job first, so the child is in it from its first instruction
    if not k32.AssignProcessToJobObject(wt.HANDLE(job), wt.HANDLE(k32.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")

    rec = {"command": cmd, "soft_gb": soft, "hard_gb_job_limit": hard, "min_avail_gb": min_avail, "min_commit_headroom_gb": min_commit,
           "commit_headroom_gb_at_start": round(commit_headroom_gb(), 2),
           "avail_gb_at_start": round(avail_gb(), 2), "start": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "pauses": []}
    t0 = time.time()
    logf = open(rundir / "capped_run.log", "w", encoding="utf-8")
    memf = open(rundir / "memlog.csv", "w", encoding="utf-8")
    memf.write("t,private_gb,ws_gb,avail_gb,state\n")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")

    def pump():
        for line in p.stdout:
            logf.write("%8.1f %s" % (time.time() - t0, line))
            logf.flush()
    th = threading.Thread(target=pump, daemon=True)
    th.start()

    peak_priv = peak_pf = peak_ws = 0.0
    while p.poll() is None:
        priv, ws, ppf, pws = job_mem(job)
        av = avail_gb()
        ch = commit_headroom_gb()
        peak_priv, peak_pf, peak_ws = max(peak_priv, priv), max(peak_pf, ppf), max(peak_ws, pws)
        memf.write("%.1f,%.3f,%.3f,%.2f,run\n" % (time.time() - t0, priv, ws, av))
        memf.flush()
        why = ("private memory %.2f GB > soft limit %.1f GB" % (priv, soft)) if priv > soft else \
              ("machine available memory %.2f GB < %.1f GB" % (av, min_avail)) if av < min_avail else               ("commit headroom %.2f GB < %.1f GB" % (ch, min_commit)) if ch < min_commit else None
        if why:
            job_suspend(job)
            ev = {"t": round(time.time() - t0, 1), "why": why, "pid": p.pid, "at": time.strftime("%H:%M:%S")}
            (rundir / "PAUSED.json").write_text(json.dumps(ev, indent=1), encoding="utf-8")
            logf.write("%8.1f [capped_run] PAUSED: %s\n" % (ev["t"], why))
            logf.flush()
            print("PAUSED:", why, flush=True)
            while True:
                if (rundir / "KILL").exists():
                    ev["resolved"] = "killed"
                    for pid, hh in job_procs(job):
                        k32.TerminateProcess(wt.HANDLE(hh), 1)
                    p.wait(timeout=60)
                    break
                if (rundir / "RESUME").exists():
                    txt = (rundir / "RESUME").read_text().strip()
                    (rundir / "RESUME").unlink()
                    # RESUME may hold a new soft limit in GB; empty = no soft limit below the hard job cap
                    soft = float(txt) if txt else hard
                    ev["resolved"] = "resumed at %s, soft limit now %.1f GB" % (time.strftime("%H:%M:%S"), soft)
                    job_suspend(job, resume=True)
                    break
                memf.write("%.1f,%.3f,%.3f,%.2f,paused\n" % (time.time() - t0, priv, ws, avail_gb()))
                memf.flush()
                time.sleep(5)
            (rundir / "PAUSED.json").unlink(missing_ok=True)
            rec["pauses"].append(ev)
        time.sleep(1)
    th.join(timeout=10)
    ji = job_info(job)
    rec.update({"end": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "wall_seconds": round(time.time() - t0, 1),
                "exit_code": p.returncode,
                "peak_private_gb_sampled": round(peak_priv, 3),
                "peak_pagefile_gb_largest_process": round(peak_pf, 3),
                "peak_working_set_gb_largest_process": round(peak_ws, 3),
                "peak_job_memory_gb": round(ji.PeakJobMemoryUsed / GB, 3)})
    (rundir / "capped_run.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    logf.close()
    memf.close()
    print(json.dumps(rec, indent=1))
    return p.returncode


if __name__ == "__main__":
    sys.exit(main())
