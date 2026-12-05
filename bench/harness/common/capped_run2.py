"""
capped_run2.py - capped_run.py for unattended (night) runs. Harness, not a tool: it changes nothing the command computes.
Differences from capped_run.py:
  * a pause caused by the machine (available memory or commit headroom low) resumes by itself once the condition has
    been clear for 60 s; a pause caused by the command's own private memory does not (it cannot fall while suspended);
  * a pause that lasts longer than --max-pause-min (default 30) stops the command (stop_reason "memory_pause_timeout");
  * hard-paging stop, the same rule as pilot_godot/stage_watch.py: \\Memory\\Pages Input/sec is sampled every second,
    a minute whose mean is >= --page-threshold (default 1000) is a hard minute, and more than --hard-minutes (default
    30) hard minutes stop the command (stop_reason "hard_paging"). The per-minute series is kept in capped_run.json.
  * KILL / RESUME files work as before.

    python capped_run2.py <run dir> --soft-gb 24 --hard-gb 26 --min-avail-gb 0.5 --min-commit-gb 6 -- <command ...>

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


class PagesInput:
    """System counter \\Memory\\Pages Input/sec through PDH (as pilot_godot/link_gate.py)."""
    class _V(ctypes.Structure):
        _fields_ = [("CStatus", wt.DWORD), ("pad", wt.DWORD), ("doubleValue", ctypes.c_double)]

    def __init__(self):
        self.ok = False
        try:
            self.pdh = ctypes.WinDLL("pdh")
            self.q, self.c = ctypes.c_void_p(), ctypes.c_void_p()
            if self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)) == 0 and \
                    self.pdh.PdhAddEnglishCounterW(self.q, "\\Memory\\Pages Input/sec", None, ctypes.byref(self.c)) == 0:
                self.pdh.PdhCollectQueryData(self.q)
                self.ok = True
        except OSError:
            pass

    def sample(self):
        if not self.ok:
            return None
        v = self._V()
        if self.pdh.PdhCollectQueryData(self.q) != 0:
            return None
        if self.pdh.PdhGetFormattedCounterValue(self.c, 0x200, None, ctypes.byref(v)) != 0:
            return None
        return v.doubleValue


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




def opt(opts, name, default=None, typ=float):
    return typ(opts[opts.index(name) + 1]) if name in opts else default


def main():
    i = sys.argv.index("--")
    opts, cmd = sys.argv[1:i], sys.argv[i + 1:]
    rundir = Path(opts[0])
    rundir.mkdir(parents=True, exist_ok=True)
    soft = opt(opts, "--soft-gb")
    hard = opt(opts, "--hard-gb")
    min_avail = opt(opts, "--min-avail-gb", 0.5)
    min_commit = opt(opts, "--min-commit-gb", 0.0)
    max_pause = opt(opts, "--max-pause-min", 30.0)
    page_thr = opt(opts, "--page-threshold", 1000.0)
    hard_minutes = opt(opts, "--hard-minutes", 30, int)

    job = k32.CreateJobObjectW(None, None)
    e = EXT_LIMIT()
    e.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_JOB_MEMORY
    e.JobMemoryLimit = int(hard * GB)
    if not k32.SetInformationJobObject(wt.HANDLE(job), JobObjectExtendedLimitInformation, ctypes.byref(e), ctypes.sizeof(e)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
    if not k32.AssignProcessToJobObject(wt.HANDLE(job), wt.HANDLE(k32.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")

    pin = PagesInput()
    rec = {"harness": "capped_run2.py", "command": cmd, "soft_gb": soft, "hard_gb_job_limit": hard,
           "min_avail_gb": min_avail, "min_commit_headroom_gb": min_commit, "max_pause_min": max_pause,
           "page_threshold_per_s": page_thr, "hard_minutes_limit": hard_minutes, "paging_counter_ok": pin.ok,
           "commit_headroom_gb_at_start": round(commit_headroom_gb(), 2), "avail_gb_at_start": round(avail_gb(), 2),
           "start": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "pauses": [], "paging_minutes": [], "hard_paging_minutes": 0,
           "stop_reason": None}
    t0 = time.time()
    logf = open(rundir / "capped_run.log", "w", encoding="utf-8")
    memf = open(rundir / "memlog.csv", "w", encoding="utf-8")
    memf.write("t,private_gb,ws_gb,avail_gb,commit_headroom_gb,pages_input_s,state\n")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")

    def pump():
        for line in p.stdout:
            logf.write("%8.1f %s" % (time.time() - t0, line))
            logf.flush()
    th = threading.Thread(target=pump, daemon=True)
    th.start()

    def note(msg):
        logf.write("%8.1f [capped_run2] %s\n" % (time.time() - t0, msg))
        logf.flush()
        print(msg, flush=True)

    def stop(reason):
        rec["stop_reason"] = reason
        note("STOP: " + reason)
        for pid, hh in job_procs(job):
            k32.TerminateProcess(wt.HANDLE(hh), 1)
        try:
            p.wait(timeout=120)
        except subprocess.TimeoutExpired:
            pass

    acc, t_min = [], time.time()

    def paging_tick(state):
        """Sample the counter; close a minute when due. Returns True when the hard-paging limit is passed."""
        nonlocal acc, t_min
        v = pin.sample()
        if v is not None:
            acc.append(v)
        if time.time() - t_min >= 60 and acc:
            mean = sum(acc) / len(acc)
            rec["paging_minutes"].append([round(time.time() - t0), round(mean), state])
            if mean >= page_thr:
                rec["hard_paging_minutes"] += 1
            acc, t_min = [], time.time()
        return rec["hard_paging_minutes"] > hard_minutes, v

    peak_priv = peak_pf = peak_ws = 0.0
    while p.poll() is None:
        priv, ws, ppf, pws = job_mem(job)
        av, ch = avail_gb(), commit_headroom_gb()
        over, v = paging_tick("run")
        peak_priv, peak_pf, peak_ws = max(peak_priv, priv), max(peak_pf, ppf), max(peak_ws, pws)
        memf.write("%.1f,%.3f,%.3f,%.2f,%.2f,%s,run\n" % (time.time() - t0, priv, ws, av, ch, "" if v is None else round(v)))
        memf.flush()
        if over:
            stop("hard_paging: %d minutes with mean pages input >= %d/s (limit %d)" % (rec["hard_paging_minutes"], page_thr, hard_minutes))
            break
        own = priv > soft
        why = ("private memory %.2f GB > soft limit %.1f GB" % (priv, soft)) if own else \
              ("machine available memory %.2f GB < %.1f GB" % (av, min_avail)) if av < min_avail else \
              ("commit headroom %.2f GB < %.1f GB" % (ch, min_commit)) if ch < min_commit else None
        if why:
            job_suspend(job)
            ev = {"t": round(time.time() - t0, 1), "why": why, "own_memory": own, "pid": p.pid, "at": time.strftime("%H:%M:%S")}
            (rundir / "PAUSED.json").write_text(json.dumps(ev, indent=1), encoding="utf-8")
            note("PAUSED: " + why)
            tp, clear_since, stopped = time.time(), None, False
            while True:
                av, ch = avail_gb(), commit_headroom_gb()
                over, v = paging_tick("paused")
                memf.write("%.1f,%.3f,%.3f,%.2f,%.2f,%s,paused\n" % (time.time() - t0, priv, ws, av, ch, "" if v is None else round(v)))
                memf.flush()
                if (rundir / "KILL").exists():
                    ev["resolved"] = "killed by KILL file at %s" % time.strftime("%H:%M:%S")
                    stop("KILL file")
                    stopped = True
                    break
                if (rundir / "RESUME").exists():
                    txt = (rundir / "RESUME").read_text().strip()
                    (rundir / "RESUME").unlink()
                    soft = float(txt) if txt else hard
                    ev["resolved"] = "resumed by RESUME file at %s, soft limit now %.1f GB" % (time.strftime("%H:%M:%S"), soft)
                    job_suspend(job, resume=True)
                    break
                clear = (not own) and av >= min_avail + 0.5 and ch >= min_commit + 0.5
                clear_since = (clear_since or time.time()) if clear else None
                if clear_since and time.time() - clear_since >= 60:
                    ev["resolved"] = "auto-resumed at %s (avail %.2f GB, commit headroom %.2f GB)" % (time.strftime("%H:%M:%S"), av, ch)
                    job_suspend(job, resume=True)
                    break
                if time.time() - tp > max_pause * 60:
                    ev["resolved"] = "stopped: paused longer than %.0f min" % max_pause
                    stop("memory_pause_timeout: " + why)
                    stopped = True
                    break
                time.sleep(1)
            (rundir / "PAUSED.json").unlink(missing_ok=True)
            note("pause resolved: " + ev.get("resolved", "?"))
            rec["pauses"].append(ev)
            if stopped:
                break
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
    print(json.dumps({k: v for k, v in rec.items() if k != "paging_minutes"}, indent=1))
    return p.returncode if rec["stop_reason"] is None else 3


if __name__ == "__main__":
    sys.exit(main())
