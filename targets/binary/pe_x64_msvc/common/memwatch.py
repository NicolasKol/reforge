"""
memwatch.py - memory facts for the build and pipeline stages (Windows API through ctypes, no psutil).

    os_memory()                    -> {"phys_free_mb", "phys_total_mb", "commit_free_mb", "commit_limit_mb"}
    process_ws_mb(names)           -> {image name: summed working set MB} over all processes with that name
    Sampler(names).start()/.stop() -> peak of the summed working set per name and of the sum, sampled every 2 s
    wait_for_memory(phys, commit, max_wait_s) -> (ok, seconds waited, last reading)

The per-name sums are machine-wide by image name: another session's cl.exe would be counted too.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


k32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
k32.OpenProcess.restype = wintypes.HANDLE
k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
psapi.EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def os_memory():
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    k32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {"phys_free_mb": m.ullAvailPhys // 2**20, "phys_total_mb": m.ullTotalPhys // 2**20,
            "commit_free_mb": m.ullAvailPageFile // 2**20, "commit_limit_mb": m.ullTotalPageFile // 2**20}


def process_ws_mb(names):
    names = {n.lower() for n in names}
    arr = (wintypes.DWORD * 8192)()
    got = wintypes.DWORD()
    psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got))
    out = {n: 0 for n in names}
    for pid in arr[:got.value // 4]:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                continue
            name = os.path.basename(buf.value).lower()
            if name in names:
                pmc = PMC()
                pmc.cb = ctypes.sizeof(PMC)
                if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    out[name] += pmc.WorkingSetSize // 2**20
        finally:
            k32.CloseHandle(h)
    return out


class Sampler:
    def __init__(self, names, period=2.0):
        self.names, self.period = names, period
        self.peak = {n.lower(): 0 for n in names}
        self.peak_sum = 0
        self.min_phys_free = None
        self.min_commit_free = None
        self.samples = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            ws = process_ws_mb(self.names)
            for n, v in ws.items():
                self.peak[n] = max(self.peak[n], v)
            self.peak_sum = max(self.peak_sum, sum(ws.values()))
            m = os_memory()
            self.min_phys_free = m["phys_free_mb"] if self.min_phys_free is None else min(self.min_phys_free, m["phys_free_mb"])
            self.min_commit_free = m["commit_free_mb"] if self.min_commit_free is None else min(self.min_commit_free, m["commit_free_mb"])
            self.samples += 1
            self._stop.wait(self.period)

    def start(self):
        self._t.start()
        return self

    def stop(self):
        self._stop.set()
        self._t.join(timeout=10)
        return {"peak_working_set_mb_by_image": self.peak, "peak_working_set_mb_sum": self.peak_sum,
                "min_phys_free_mb": self.min_phys_free, "min_commit_free_mb": self.min_commit_free, "samples": self.samples,
                "note": "machine-wide sums by image name, sampled every %.0f s" % self.period}


def process_count(names):
    """Number of running processes per image name (added 2026-12-01: no link while another session's link.exe runs)."""
    names = {n.lower() for n in names}
    arr = (wintypes.DWORD * 8192)()
    got = wintypes.DWORD()
    psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got))
    out = {n: 0 for n in names}
    for pid in arr[:got.value // 4]:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value).lower()
                if name in names:
                    out[name] += 1
        finally:
            k32.CloseHandle(h)
    return out


# coordinator 2026-12-02 ~01:20: OpenTTD's link and truth stages wait while a Godot truth stage runs, so Godot's
# oracle gets the memory first.  A Godot truth stage is a python process running one of these scripts
# (priority_godot.py starts them; pipeline_godot.py also re-runs itself per stage with --in-child).
GODOT_TRUTH_SCRIPTS = ("pipeline_godot.py", "claims_pairs_godot.py", "grade_godot.py")


def python_cmdlines():
    """(pid, command line) of every running python*.exe, through CIM (command lines of other processes are not
    reachable through psapi).  About 1 s per call; callers poll every 30 s."""
    import subprocess
    ps = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
          "ForEach-Object { [string]$_.ProcessId + [char]9 + [string]$_.CommandLine }")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                       text=True, errors="replace", creationflags=0x08000000)
    out = []
    for line in r.stdout.splitlines():
        pid, _, cmd = line.partition("\t")
        if pid.strip().isdigit():
            out.append((int(pid), cmd))
    return out


def godot_truth_running():
    """Running Godot truth-stage processes as [(pid, script)], this process excluded."""
    me = os.getpid()
    return [(pid, s) for pid, cmd in python_cmdlines() if pid != me
            for s in GODOT_TRUTH_SCRIPTS if s in cmd]


def wait_while_godot_truth(max_wait_s, poll_s=30, log=None):
    """Wait until no Godot truth stage runs.  Returns (ok, waited_s, scripts seen)."""
    t0, seen = time.time(), set()
    while True:
        running = godot_truth_running()
        if not running:
            return True, round(time.time() - t0), sorted(seen)
        seen.update(s for _, s in running)
        if time.time() - t0 > max_wait_s:
            return False, round(time.time() - t0), sorted(seen)
        if log:
            log("waiting: Godot truth stage running: %s" % running)
        time.sleep(poll_s)


def wait_for_memory(phys_mb, commit_mb, max_wait_s, poll_s=30, log=None):
    t0 = time.time()
    while True:
        m = os_memory()
        if m["phys_free_mb"] >= phys_mb and m["commit_free_mb"] >= commit_mb:
            return True, round(time.time() - t0), m
        if time.time() - t0 > max_wait_s:
            return False, round(time.time() - t0), m
        if log:
            log("waiting for memory: %s (need phys %d, commit %d)" % (m, phys_mb, commit_mb))
        time.sleep(poll_s)


if __name__ == "__main__":
    print(os_memory(), process_ws_mb(["cl.exe", "link.exe", "python.exe"]))
