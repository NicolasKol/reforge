"""
guard_exempt.py - the build guard's exemption rule (coordinator decision, 2026-12-02 07:16).

Problem it solves: the guard in build_godot.py pauses every cl.exe of the build when free physical memory falls
under 6 GB (or commit headroom under 4 GB) and resumes them at +1 GB.  A single huge translation unit
(doc_translations.gen.cpp: ~8.5 GB working set with /GL) keeps its memory while paused, so on a machine where the
rest already holds ~18 GB, free memory never climbs back, and the build deadlocks: 01:14 and 04:06-07:16 on 4.7.2.

Rule (coordinator): "the guard never suspends the largest working-set cl.exe when it is the only one that could
free memory".  While the guard is engaged, the largest cl.exe of the build (if its working set is at least
EXEMPT_MIN_WS_MB, i.e. it is the one holding the memory) keeps running; all others stay paused until it exits or
free memory is back at the resume line (7 GB).  Safety stops (coordinator: "if that unit still hasn't finished
after 30 min of real CPU time, or the system starts to thrash, stop and tell me rather than looping"):
  - the exempt process has used more than CPU_CAP_S of CPU (kernel + user)  -> exemption disabled for this build;
  - free physical memory under HARD_FLOOR_MB or commit headroom under HARD_COMMIT_MB -> disabled for this build.
When disabled, the guard behaves as before (that process is paused too) and an alert line goes to `alerts`
(<lab>/truth/guard_alerts.jsonl), which the operator watches.
"""
from __future__ import annotations

import ctypes
import json
import time
from ctypes import wintypes
from pathlib import Path

VERSION = "exempt.1"
EXEMPT_MIN_WS_MB = 2000
HARD_FLOOR_MB = 1500
HARD_COMMIT_MB = 2048
CPU_CAP_S = 1800

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def proc_stats(pid):
    """(working set MB, CPU seconds) of a process, or (None, None)."""
    h = k32.OpenProcess(0x1000 | 0x0010, False, int(pid))   # QUERY_LIMITED_INFORMATION | VM_READ
    if not h:
        return None, None
    try:
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        ws = pmc.WorkingSetSize // 2**20 if _psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb) else None
        c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
        cpu = None
        if k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
            cpu = ((kt.dwHighDateTime << 32 | kt.dwLowDateTime) + (ut.dwHighDateTime << 32 | ut.dwLowDateTime)) / 1e7
        return ws, cpu
    finally:
        k32.CloseHandle(h)


class Exempt:
    def __init__(self, alerts: Path | None, tag: str = ""):
        self.alerts, self.tag = alerts, tag
        self.pid, self.disabled, self.events = None, None, []

    def _alert(self, **kw):
        rec = dict({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "version": VERSION, "tag": self.tag}, **kw)
        self.events.append(rec)
        if self.alerts:
            try:
                with open(self.alerts, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
            except OSError:
                pass

    def choose(self, cl_pids, free_mb, commit_free_mb):
        """Called on every guard tick while the guard is engaged.  Returns the pid to keep running, or None."""
        if self.disabled:
            return None
        if self.pid in cl_pids:
            ws, cpu = proc_stats(self.pid)
            if cpu is not None and cpu > CPU_CAP_S:
                self.disabled = "cpu_cap"
                self._alert(event="guard_exempt_disabled", why="exempt cl.exe over %d s CPU" % CPU_CAP_S, pid=self.pid,
                            ws_mb=ws, cpu_s=round(cpu), phys_free_mb=free_mb, commit_free_mb=commit_free_mb)
                return None
            if free_mb < HARD_FLOOR_MB or commit_free_mb < HARD_COMMIT_MB:
                self.disabled = "hard_floor"
                self._alert(event="guard_exempt_disabled", why="hard floor (thrash protection)", pid=self.pid, ws_mb=ws,
                            cpu_s=round(cpu or 0), phys_free_mb=free_mb, commit_free_mb=commit_free_mb)
                return None
            return self.pid
        if free_mb < HARD_FLOOR_MB or commit_free_mb < HARD_COMMIT_MB:
            return None
        best, best_ws = None, -1
        for pid in cl_pids:
            ws, _ = proc_stats(pid)
            if ws is not None and ws > best_ws:
                best, best_ws = pid, ws
        if best is None or best_ws < EXEMPT_MIN_WS_MB:
            return None
        self.pid = best
        self._alert(event="guard_exempt", pid=best, ws_mb=best_ws, phys_free_mb=free_mb, commit_free_mb=commit_free_mb)
        return best
