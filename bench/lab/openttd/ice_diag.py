"""
ice_diag.py - is the MSVC 14.44 internal compiler error in OpenTTD's link-time code generation reproducible,
and is it a memory artefact?

    python ice_diag.py --release 15.3 --config P --runs 1 --commit-need-mb 14000
Re-runs only the final link step (`ninja openttd`) in the kept build tree builds/<rel>/<cfg>-msvc14.44 (the
objects of a failed build are not deleted), with the same environment the builder used, after waiting until
both free physical memory and commit headroom (commit limit - commit charge) reach the given thresholds.
While the link runs, a sampler polls every 0.25 s: machine commit charge, commit limit, free physical memory,
and for every link.exe process its private commit (PagefileUsage), peak private commit (PeakPagefileUsage) and
working set.  The last sample taken while link.exe was alive is recorded as the state "at the moment of
failure" (or of exit).  Each run's full output goes to truth/<rel>/<cfg>-msvc14.44/ice_repro_<n>.log; a summary
to ice_repro.json (appended per invocation).  Nothing is rebuilt from source except what ninja itself considers
out of date (OpenTTD's find_version step regenerates rev.cpp on every build).
"""
import argparse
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

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc.openttd import build_openttd as B  # noqa: E402
from targets.binary.pe_x64_msvc.common import memwatch  # noqa: E402

PAT = re.compile(r"(fatal error C\d+.*|LNK\d+:.*|ExceptionCode\s*=.*|ExceptionAddress\s*=.*|compiler file .*|Version 14\.\d+\.\d+\.\d+|"
                 r"Access violation|Generating code|Finished generating code|out of heap space|C1060|C1076|C3859)")
MB = 2**20


def link_procs():
    """{pid: {private_mb, peak_private_mb, ws_mb, peak_ws_mb}} for every link.exe."""
    arr = (wintypes.DWORD * 8192)()
    got = wintypes.DWORD()
    memwatch.psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got))
    out = {}
    for pid in arr[:got.value // 4]:
        h = memwatch.k32.OpenProcess(memwatch.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if not memwatch.k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                continue
            if os.path.basename(buf.value).lower() != "link.exe":
                continue
            pmc = memwatch.PMC()
            pmc.cb = ctypes.sizeof(pmc)
            if memwatch.psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                out[pid] = {"private_mb": pmc.PagefileUsage // MB, "peak_private_mb": pmc.PeakPagefileUsage // MB,
                            "ws_mb": pmc.WorkingSetSize // MB, "peak_ws_mb": pmc.PeakWorkingSetSize // MB}
        finally:
            memwatch.k32.CloseHandle(h)
    return out


def snap():
    m = memwatch.os_memory()
    m["commit_charge_mb"] = m["commit_limit_mb"] - m["commit_free_mb"]
    m["t"] = round(time.time(), 2)
    return m


class LinkSampler:
    def __init__(self, period=0.25):
        self.period = period
        self.last_alive = None
        self.peak = {}
        self.min_commit_free = None
        self.min_phys_free = None
        self.samples = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            m = snap()
            lp = link_procs()
            self.samples += 1
            self.min_commit_free = m["commit_free_mb"] if self.min_commit_free is None else min(self.min_commit_free, m["commit_free_mb"])
            self.min_phys_free = m["phys_free_mb"] if self.min_phys_free is None else min(self.min_phys_free, m["phys_free_mb"])
            for pid, v in lp.items():
                p = self.peak.setdefault(pid, {"peak_private_mb": 0, "peak_ws_mb": 0})
                p["peak_private_mb"] = max(p["peak_private_mb"], v["peak_private_mb"])
                p["peak_ws_mb"] = max(p["peak_ws_mb"], v["peak_ws_mb"])
            if lp:
                self.last_alive = dict(m, link=lp)
            self._stop.wait(self.period)

    def start(self):
        self._t.start()
        return self

    def stop(self):
        self._stop.set()
        self._t.join(timeout=10)
        return {"last_sample_while_link_alive": self.last_alive, "link_peaks_by_pid": self.peak,
                "min_commit_free_mb": self.min_commit_free, "min_phys_free_mb": self.min_phys_free,
                "samples": self.samples, "period_s": self.period}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", default="P")
    ap.add_argument("--toolset", default="14.44")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--need-mb", type=int, default=12300, help="free physical memory before each link")
    ap.add_argument("--commit-need-mb", type=int, default=14000, help="commit headroom (limit - charge) before each link")
    ap.add_argument("--max-wait-s", type=int, default=6 * 3600)
    a = ap.parse_args()
    cfgdir = a.config + B.toolset_suffix(a.toolset)
    bdir = B.LAB / "builds" / a.release / cfgdir
    tdir = B.LAB / "truth" / a.release / cfgdir
    os.environ["REFORGE_MSVC_DIR"] = str(Path(B.build_msvc.locate_toolchain()["vs_root"]) / "VC" / "Tools" / "MSVC" / B.TOOLSETS[a.toolset])
    tc = B.build_msvc.locate_toolchain()
    env = B.full_env(tc)
    ninja = str(B.vs_cmake_dirs(tc)[1] / "ninja.exe")
    summ = tdir / "ice_repro.json"
    doc = json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {"release": a.release, "config": cfgdir, "build_dir": str(bdir), "runs": []}
    done = len(doc["runs"])
    for i in range(1, a.runs + 1):
        n = done + i
        ok, waited, _ = memwatch.wait_for_memory(a.need_mb, a.commit_need_mb, a.max_wait_s, poll_s=30,
                                                 log=lambda s: print(time.strftime("%H:%M:%S"), s, flush=True))
        before = snap()
        if not ok:
            doc["runs"].append({"run": n, "skipped": "memory gate not met within %d s" % a.max_wait_s, "before": before,
                                "gate": {"phys_mb": a.need_mb, "commit_headroom_mb": a.commit_need_mb}})
            print("run", n, "skipped: gate not met", before, flush=True)
            break
        exe = bdir / "openttd.exe"
        if exe.exists():
            exe.unlink()
        sampler = LinkSampler().start()
        t0 = time.time()
        r = subprocess.run([ninja, "-j", "1", "openttd"], cwd=str(bdir), env=env, capture_output=True, text=True, errors="replace")
        secs = round(time.time() - t0, 1)
        mem = sampler.stop()
        after = snap()
        text = r.stdout + r.stderr
        (tdir / ("ice_repro_%d.log" % n)).write_text(text, encoding="utf-8")
        lines = [ln.strip() for ln in text.splitlines() if PAT.search(ln)]
        tu = sorted(set(re.findall(r"([^\s\\]+\.cpp) : fatal error C1001", text)))
        doc["runs"].append({"run": n, "exit_code": r.returncode, "exe_written": exe.exists(), "seconds": secs,
                            "gate": {"phys_mb": a.need_mb, "commit_headroom_mb": a.commit_need_mb, "waited_s": waited},
                            "before_link": before, "during_link": mem, "after_link": after,
                            "ice": "C1001" in text, "translation_unit_named": tu, "key_lines": lines[:25]})
        lp = mem["link_peaks_by_pid"]
        print("run", n, "exit", r.returncode, secs, "s ice", "C1001" in text, tu, "headroom before", before["commit_free_mb"],
              "min commit free", mem["min_commit_free_mb"], "link peak private", max([v["peak_private_mb"] for v in lp.values()] or [0]), flush=True)
        summ.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    summ.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
