"""
link_gate.py - the linker SCons runs for the Godot stand-in builds (through a per-build link_gate.bat).

    link_gate.bat @<response file>        (SCons's TEMPFILE puts every link argument in the response file)

What it does, in order:
  0. (overlap.1) writes <work_dir>/link_hold.json so no new truth stage starts, then waits for a running truth
     stage to end (never a link during a truth stage; the driver clears the hold after the build);
  1. waits until the machine has at least `link_need_mb` of free physical memory and `link_need_commit_mb`
     of commit headroom (both >= the link's expected peak + 4 GB; rule: keep >= 6 GB free; one link at a
     time - builds run one after another, and Godot links its console wrapper only after the main program);
  2. if the build asks for incremental link-time code generation, replaces the argument `/LTCG` by
     `/LTCG:INCREMENTAL` in a copy of the response file (Godot appends its own /LTCG after the user's
     linkflags, so the option cannot be given on Godot's command line; nothing else is changed);
  3. runs the toolset's link.exe with the (possibly rewritten) arguments, hidden, and waits;
  4. appends one JSON line to `log`: arguments, response-file text, exit code, seconds, the link
     process's peak working set (its own counter, not a machine-wide sample), lowest free memory seen.
Exit code: link.exe's.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

from targets.binary.pe_x64_msvc.common import memwatch  # noqa: E402  (pilot module, unchanged)
from targets.binary.pe_x64_msvc.godot import overlap  # noqa: E402


def peak_mem_mb(handle):
    """(peak working set MB, peak private bytes MB = peak commit of the process) or (None, None)."""
    try:
        pmc = memwatch.PMC()
        pmc.cb = ctypes.sizeof(memwatch.PMC)
        if memwatch.psapi.GetProcessMemoryInfo(wintypes.HANDLE(int(handle)), ctypes.byref(pmc), pmc.cb):
            return pmc.PeakWorkingSetSize // 2**20, pmc.PeakPagefileUsage // 2**20
    except (ctypes.ArgumentError, OSError, ValueError):
        pass
    return None, None


class PagesInput:
    r"""System counter \Memory\Pages Input/sec through PDH (hard page faults read from disk, per second)."""
    class _V(ctypes.Structure):
        _fields_ = [("CStatus", wintypes.DWORD), ("pad", wintypes.DWORD), ("doubleValue", ctypes.c_double)]

    def __init__(self):
        self.ok = False
        try:
            self.pdh = ctypes.WinDLL("pdh")
            self.q, self.c = ctypes.c_void_p(), ctypes.c_void_p()
            if self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)) == 0 and \
                    self.pdh.PdhAddEnglishCounterW(self.q, r"\Memory\Pages Input/sec", None, ctypes.byref(self.c)) == 0:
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
        if self.pdh.PdhGetFormattedCounterValue(self.c, 0x200, None, ctypes.byref(v)) != 0:   # PDH_FMT_DOUBLE
            return None
        return v.doubleValue


def alert(cfg, **kw):
    if cfg.get("alerts"):
        try:
            with open(cfg["alerts"], "a", encoding="utf-8") as f:
                f.write(json.dumps(dict({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": "link_gate"}, **kw)) + "\n")
        except OSError:
            pass


def peak_ws_mb(handle):
    # memwatch's own PMC type: its GetProcessMemoryInfo.argtypes names that class, and ctypes rejects a lookalike
    # (2026-12-01: a copied PMC class crashed this wrapper right after link.exe started, orphaning the link)
    try:
        pmc = memwatch.PMC()
        pmc.cb = ctypes.sizeof(memwatch.PMC)
        if memwatch.psapi.GetProcessMemoryInfo(wintypes.HANDLE(int(handle)), ctypes.byref(pmc), pmc.cb):
            return pmc.PeakWorkingSetSize // 2**20
    except (ctypes.ArgumentError, OSError, ValueError):
        pass                                     # a failed measurement must never stop the link or its record
    return None


def main(argv):
    cfg = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    args = list(argv[1:])
    rec = {"t_start": time.strftime("%Y-%m-%dT%H:%M:%S"), "args_in": args}
    # overlap.1 (coordinator 2026-12-02): no link during a truth stage. Hold first (no new stage starts), then wait
    # for a running stage to end. The hold stays until the driver clears it after the build (two links per build).
    lab = Path(cfg["work_dir"]).resolve().parent.parent.parent
    overlap.set_link_hold(cfg["work_dir"])
    tw, stage = overlap.wait_truth_idle(lab, cfg.get("max_wait_s", 6 * 3600),
                                        log=lambda s: print("[link_gate] " + s, flush=True))
    rec["overlap"] = {"version": overlap.VERSION, "waited_for_truth_stage_s": tw, "stage": stage}
    # coordinator 2026-12-02 ~07:40: while <work_dir>/link_wait_decision.json exists, the link waits for a decision
    dw = Path(cfg["work_dir"]) / "link_wait_decision.json"
    t_dw = time.time()
    while dw.is_file() and time.time() - t_dw < cfg.get("max_wait_s", 6 * 3600):
        print("[link_gate] waiting for the coordinator's decision: %s" % dw, flush=True)
        time.sleep(20)
    rec["decision_wait_s"] = round(time.time() - t_dw)
    if dw.is_file():
        rec["exit_code"] = "NOT_ENOUGH_MEMORY"           # classified LINK_GATE_TIMEOUT: objects and tree kept
        rec["why"] = "decision wait timed out"
        with open(cfg["log"], "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        return 3
    need_commit = cfg.get("link_need_commit_mb", 0)
    ok, waited, m = memwatch.wait_for_memory(cfg["link_need_mb"], need_commit, cfg.get("max_wait_s", 6 * 3600), poll_s=20,
                                             log=lambda s: print("[link_gate] " + s, flush=True))
    rec["memory_gate"] = {"link_expect_mb": cfg.get("link_expect_mb"), "link_expect_source": cfg.get("link_expect_source"),
                          "need_phys_mb": cfg["link_need_mb"], "need_commit_mb": need_commit, "ok": ok, "waited_s": waited,
                          "phys_free_mb_at_pass": m.get("phys_free_mb"), "commit_free_mb_at_pass": m.get("commit_free_mb"),
                          "memory": m}
    if not ok:
        rec["exit_code"] = "NOT_ENOUGH_MEMORY"
        with open(cfg["log"], "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        print("[link_gate] not enough free memory for the link: %s" % m, flush=True)
        return 3
    rsp_texts = {}
    out_args = []
    for a in args:
        if a.startswith("@") and Path(a[1:]).is_file():
            txt = Path(a[1:]).read_text(encoding="utf-8", errors="replace")
            rsp_texts[a[1:]] = txt
            if cfg.get("iltcg"):
                # whole-token replacement only; the rest of the text (quoted paths with spaces) is kept as is
                pat = re.compile(r'(?<!\S)"?/LTCG"?(?!\S)')
                n = len(pat.findall(txt))
                new = Path(cfg["work_dir"]) / ("iltcg_%d.rsp" % int(time.time() * 1000))
                new.write_text(pat.sub("/LTCG:INCREMENTAL", txt), encoding="utf-8")
                rec["iltcg_rewrite"] = {"replaced_tokens": n, "rsp": str(new)}
                a = "@" + str(new)
        elif cfg.get("iltcg") and a == "/LTCG":
            a = "/LTCG:INCREMENTAL"
            rec.setdefault("iltcg_rewrite", {"replaced_tokens": 0})["replaced_tokens"] += 1
        out_args.append(a)
    rec["response_files"] = rsp_texts
    rec["args_out"] = out_args
    cmd = [cfg["link_exe"]] + out_args
    low = {"phys_free_mb": None, "commit_free_mb": None}
    # safety stops (coordinator 2026-12-02 ~07:30): commit headroom under stop_commit_free_mb, or more than
    # stop_paging_minutes minutes whose mean Pages Input/sec >= paging_pages_input_per_s -> link.exe is stopped
    stop_commit = cfg.get("stop_commit_free_mb")
    stop_pg_min, pg_thr = cfg.get("stop_paging_minutes"), cfg.get("paging_pages_input_per_s", 1000)
    paging = {"counter_ok": None, "minutes": [], "hard_minutes": 0}
    stopped = {}
    proc = {}

    def watch(stop):
        pin = PagesInput()
        paging["counter_ok"] = pin.ok
        acc, t_min = [], time.time()
        while not stop.is_set():
            mm = memwatch.os_memory()
            for k in low:
                low[k] = mm[k] if low[k] is None else min(low[k], mm[k])
            v = pin.sample()
            if v is not None:
                acc.append(v)
            if time.time() - t_min >= 60 and acc:
                mean = sum(acc) / len(acc)
                paging["minutes"].append(round(mean))
                if mean >= pg_thr:
                    paging["hard_minutes"] += 1
                acc, t_min = [], time.time()
            p = proc.get("p")
            if p is not None and p.poll() is None and not stopped:
                why = None
                if stop_commit and mm["commit_free_mb"] < stop_commit:
                    why = "commit headroom %d MB < %d MB" % (mm["commit_free_mb"], stop_commit)
                elif stop_pg_min and paging["hard_minutes"] > stop_pg_min:
                    why = "hard paging for %d minutes (> %d; >= %d pages input/s)" % (paging["hard_minutes"], stop_pg_min, pg_thr)
                if why:
                    stopped.update({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "why": why, "memory": mm})
                    alert(cfg, event="link_stopped", why=why, work_dir=cfg.get("work_dir"), memory=mm)
                    p.kill()
            stop.wait(2)
    stop = threading.Event()
    th = threading.Thread(target=watch, args=(stop,), daemon=True)
    th.start()
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, creationflags=subprocess.CREATE_NO_WINDOW)
    proc["p"] = p
    peak = peak_priv = None
    while p.poll() is None:
        a, b = peak_mem_mb(p._handle)
        peak, peak_priv = a or peak, b or peak_priv
        time.sleep(1)
    a, b = peak_mem_mb(p._handle)
    peak, peak_priv = a or peak, b or peak_priv
    stop.set()
    th.join(timeout=5)
    rec.update({"exit_code": p.returncode, "seconds": round(time.perf_counter() - t0, 1), "link_peak_working_set_mb": peak,
                "link_peak_private_mb": peak_priv,
                "min_phys_free_mb_during_link": low["phys_free_mb"], "min_commit_free_mb_during_link": low["commit_free_mb"],
                "paging": paging, "link_exe": cfg["link_exe"]})
    if stopped:
        rec["stopped"] = stopped
    with open(cfg["log"], "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    return p.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
