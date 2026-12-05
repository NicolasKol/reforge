"""
stagerun.py - run one command (a pipeline stage) in its own hidden process inside a Windows job object with a
memory cap, and report the stage's peak memory.

Why (coordinator 2026-12-01): the template's truth pipeline reached 40 GB private memory on a 31.9 GB machine
inside one long-lived Python process; paging and a near-full commit limit then made other processes fail.
Here every stage is its own process: what it allocates is returned to the system when it ends, a stage that
exceeds the cap fails on its own allocation (MemoryError) instead of paging the machine, and the job's
accounting gives the stage's true peak (committed private bytes of the process and of the whole job, the
latter including child processes such as cl.exe for the layout stage).

The process is created suspended, put in the job, then resumed, so no allocation escapes the cap. The job is
closed with KILL_ON_JOB_CLOSE: if the parent dies, the stage dies with it.
"""
from __future__ import annotations

import ctypes
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")

CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                  "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


k32.CreateJobObjectW.restype = wintypes.HANDLE
k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID]
k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]


def _job(cap_mb):
    h = k32.CreateJobObjectW(None, None)
    if not h:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW")
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_JOB_MEMORY
                                             | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
    info.ProcessMemoryLimit = info.JobMemoryLimit = cap_mb * 2**20
    if not k32.SetInformationJobObject(h, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
    return h


def _peaks(h):
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    if not k32.QueryInformationJobObject(h, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info), None):
        return None, None
    return info.PeakProcessMemoryUsed // 2**20, info.PeakJobMemoryUsed // 2**20


def run_capped(cmd, cap_mb, log_path: Path, cwd=None, timeout_s=12 * 3600):
    """Run cmd hidden in a job capped at cap_mb (per process and for the job); stdout+stderr go to log_path.
    Returns exit code, seconds, peak committed MB of the largest process and of the job, and whether the cap
    was (nearly) reached."""
    job = _job(cap_mb)
    t0 = time.perf_counter()
    try:
        with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
            p = subprocess.Popen(cmd, cwd=cwd, stdout=lf, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED)
            if not k32.AssignProcessToJobObject(job, wintypes.HANDLE(int(p._handle))):
                err = ctypes.get_last_error()
                p.kill()
                raise OSError(err, "AssignProcessToJobObject")
            ntdll.NtResumeProcess(wintypes.HANDLE(int(p._handle)))
            try:
                rc = p.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                p.kill()
                rc = "TIMEOUT"
        proc_peak, job_peak = _peaks(job)
    finally:
        k32.CloseHandle(job)
    near = job_peak is not None and job_peak >= cap_mb - 256
    # one large refused allocation leaves the peak low, so a MemoryError in the log counts as reaching the cap
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-20000:] if log_path.is_file() else ""
    mem_err = "MemoryError" in tail
    return {"exit_code": rc, "seconds": round(time.perf_counter() - t0, 1), "cap_mb": cap_mb,
            "peak_process_commit_mb": proc_peak, "peak_job_commit_mb": job_peak,
            "cap_reached": bool(rc != 0 and (near or mem_err)), "memory_error_in_log": mem_err, "log": str(log_path)}


if __name__ == "__main__":       # self-test: a child that allocates past a 600 MB cap must fail, one below it must pass
    import json
    import sys
    import tempfile
    d = Path(tempfile.mkdtemp())
    for mb in (300, 900):
        r = run_capped([sys.executable, "-c", "b = bytearray(%d * 2**20); print('allocated', len(b) >> 20)" % mb], 600, d / ("t%d.log" % mb))
        r["log_text"] = (d / ("t%d.log" % mb)).read_text(encoding="utf-8")[-200:]
        print(mb, json.dumps(r))
