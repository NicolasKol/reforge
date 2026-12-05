"""Host-side driver for the diff-tool evaluation. One container at a time, memory-guarded, no windows.

    python run.py analyze [build ...]           Ghidra analysis + exports per build
    python run.py vt <pair> [--config default|aggressive]
    python run.py bindiff <pair>
    python run.py ghidriff <pair>
    python run.py all-pairs <tool>              every pair in PAIRS order that has no result yet

Results: lab-corpus/diff_tools/out/builds/<build>\\ and .../out/pairs/<pair>/<tool>/.
Each run writes meta.json (wall time, peak memory inside the container) and host_mem.json (lowest
host free memory seen while it ran).
"""
import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from targets.lab import lab_root
LAB = lab_root()
ADAPTERS = Path(__file__).resolve().parents[3] / "adapters"
# The container scripts keep their paths (/s/container, /s/ghidra_scripts); each file is mounted from its adapter.
SCRIPT_FILES = {
    "container": {"ghidra_inventory": ["analyze.sh", "analyze_seeded.sh", "heap.sh", "listfuncs.sh", "measure.py"],
                  "bindiff": ["bindiff.sh", "neutralize_names.py"], "ghidra_vt": ["vt.sh"],
                  "ghidriff": ["ghidriff.sh", "gd_run.py"]},
    "ghidra_scripts": {"ghidra_inventory/ghidra_scripts": ["DiffToolsExport.java", "DisablePdbAnalyzers.java", "ExportGzf.java",
                                                           "ListFunctions.java", "SeedFunctionStarts.java"],
                       "ghidra_vt": ["DumpVTSession.java", "SetAggressiveVTOptions.java"]},
}
SCRIPT_MOUNTS = [a for target, folders in SCRIPT_FILES.items() for folder, names in folders.items() for n in names
                 for a in ("-v", f"{ADAPTERS / folder / n}:/s/{target}/{n}:ro")]
OUT = LAB / "diff_tools" / "out"
IMAGE = "reforge-difftools:1"
WINDOWS = sys.platform == "win32"
NO_WINDOW = 0x08000000 if WINDOWS else 0
# Linux host (2026-12-02): the bundle sets DT_LAB (holds godot_analyst/) and DT_OUT (holds builds/, pairs/)
if os.environ.get("DT_LAB"):
    LAB = Path(os.environ["DT_LAB"])
if os.environ.get("DT_OUT"):
    OUT = Path(os.environ["DT_OUT"])

# build name -> (mount key, folder) ; analyst copies only
BUILDS = {
    "15.2_P": ("oa", "15.2_P"),
    "15.3_P": ("oa", "15.3_P"),
    "15.3_P-rebuild": ("ca", "15.3_P-rebuild"),
    "15.3_P-renamed-neutral": ("ca", "15.3_P-renamed-neutral"),
    "15.3_noltcg": ("oa", "15.3_noltcg"),
    "15.2_noltcg": ("oa", "15.2_noltcg"),  # correction round 2026-12-01 (review C4)
    "15.3_Piltcg": ("ot", "15.3_Piltcg-msvc14.51"),
    "15.3_Od": ("oa", "15.3_Od"),
    "16.0-RC1_P": ("ot", "16.0-RC1_P-msvc14.51"),
    "16.0-RC1_Pnoassert": ("ot", "16.0-RC1_Pnoassert-msvc14.51"),  # correction round 2026-12-01 (review E1)
    "16.0-RC1_Piltcgnoassert": ("ot", "16.0-RC1_Piltcgnoassert-msvc14.51"),  # game-like pair, 2026-12-01 evening
    "15.3_Piltcgnoassertnogs": ("ot", "15.3_Piltcgnoassertnogs-msvc14.51"),  # /GS- pair, old side, 2026-12-02
    "16.0-RC1_Piltcgnoassertnogs": ("ot", "16.0-RC1_Piltcgnoassertnogs-msvc14.51"),  # /GS- pair, new side, 2026-12-02
    # Godot 4.7.1 -> 4.7.2 P_editor (held-out pair, added 2026-12-02 under the freeze's rule; CONFIG.md).
    # The _hmax names are the same executables analysed with the labelled heapmax config, in their own folders,
    # so a failed frozen analysis keeps its record.
    "gd4.7.1_P_editor": ("gd", "4.7.1_P_editor"),
    "gd4.7.2_P_editor": ("gd", "4.7.2_P_editor"),
    "gd4.7.1_P_editor_hmax": ("gd", "4.7.1_P_editor"),
    "gd4.7.2_P_editor_hmax": ("gd", "4.7.2_P_editor"),
    "gd4.7.1_P_editor_large": ("gd", "4.7.1_P_editor"),  # heap-large, large-memory Linux host only
    "gd4.7.2_P_editor_large": ("gd", "4.7.2_P_editor"),
    "gd4.7.1_P_editor_xl": ("gd", "4.7.1_P_editor"),  # heap-xl, 256 GiB host only (fallback if heap-large OOMs)
    "gd4.7.2_P_editor_xl": ("gd", "4.7.2_P_editor"),
    # calibration of memory and time for Godot-sized binaries (open-source node.exe; never graded)
    "calib_node": ("cal", "node-24.14.0"),
    # labelled config seeded-cdlist (2026-12-03): the same executables, analysed with Ghidra seeded by the matcher's
    # front-end function list (seed_cdlist.py -> <build>_seeded/seed_starts.txt; container/analyze_seeded.sh)
    "15.3_Piltcg_seeded": ("ot", "15.3_Piltcg-msvc14.51"),
    "16.0-RC1_Piltcgnoassert_seeded": ("ot", "16.0-RC1_Piltcgnoassert-msvc14.51"),
    "15.2_noltcg_seeded": ("oa", "15.2_noltcg"),
    "15.3_noltcg_seeded": ("oa", "15.3_noltcg"),
    "smoke_a_seeded": ("ca", "modelset/S1_i1"),
    "smoke_b_seeded": ("ca", "modelset/S1_i2"),
    # pipeline smoke test only (small model-written programs; never graded)
    "smoke_a": ("ca", "modelset/S1_i1"),
    "smoke_b": ("ca", "modelset/S1_i2"),
}
MOUNTS = {
    "oa": LAB / "openttd_analyst",
    "ot": LAB / "openttd_analyst_toolsets",
    "ca": LAB / "controls_analyst",
    "cal": LAB / "diff_tools" / "calib",
    "gd": LAB / "godot_analyst",
}
# Labelled heap configs (Ghidra heap GB, container cap GB); run.py refuses them with other values.
# heap8g: 2026-12-02 (game-like OpenTTD pairs). heapmax: 2026-12-02 (Godot) = the Godot freeze's editor setting
# (CONFIG.md, 2026-12-01 18:00), the largest that fits Docker's 15.2 GiB VM with margin: 10 GB heap, 13 GB cap.
# heap-large: 2026-12-02 (Godot on a 128 GiB Linux host): 88 GB heap, 104 GB cap, leaving ~12 GiB beside two frozen
# 4 GB containers and the OS.
# heap-xl: 2026-12-02 ~17:55 local (fallback after a heap-large OOM, host resized to 256 GiB): 200 GB heap,
# 228 GB cap; refused on a host with MemTotal < 240 GiB (DIFF_TOOLS.md §16.1).
LABELLED = {"heap8g": (8, 10.0), "heapmax": (10, 13.0), "heap-large": (88, 104.0), "heap-xl": (200, 228.0)}
XL_MIN_MEMTOTAL_GIB = 240
# (pair id, older, newer) in the priority order of the task
PAIRS = [
    ("15.2P-15.3P", "15.2_P", "15.3_P"),
    ("15.3P-rebuild", "15.3_P", "15.3_P-rebuild"),
    ("rebuild-renamed", "15.3_P-rebuild", "15.3_P-renamed-neutral"),
    ("15.3P-noltcg", "15.3_P", "15.3_noltcg"),
    ("15.3P-Piltcg", "15.3_P", "15.3_Piltcg"),
    ("15.3P-Od", "15.3_P", "15.3_Od"),
    ("15.3P-16.0RC1", "15.3_P", "16.0-RC1_P"),
    # correction round 2026-12-01: the matcher's held-back release pair (review C4)
    ("15.2nl-15.3nl", "15.2_noltcg", "15.3_noltcg"),
    # correction round 2026-12-01: 16.0-RC1 without assertions (review E1)
    ("15.3P-16.0RC1na", "15.3_P", "16.0-RC1_Pnoassert"),
    # 2026-12-01 evening (coordinator): game-like release pair, both sides /Ob3 + LTCG, assertions off
    ("15.3Pi-16.0RC1Pina", "15.3_Piltcg", "16.0-RC1_Piltcgnoassert"),
    ("15.3Pinogs-16.0RC1Pinogs", "15.3_Piltcgnoassertnogs", "16.0-RC1_Piltcgnoassertnogs"),
    # 2026-12-02: Godot held-out transfer pair; frozen analyses, and heapmax analyses if the frozen ones fail
    ("godot-P", "gd4.7.1_P_editor", "gd4.7.2_P_editor"),
    ("godot-P-hmax", "gd4.7.1_P_editor_hmax", "gd4.7.2_P_editor_hmax"),
    ("godot-P-large", "gd4.7.1_P_editor_large", "gd4.7.2_P_editor_large"),  # large-memory Linux host only
    ("godot-P-xl", "gd4.7.1_P_editor_xl", "gd4.7.2_P_editor_xl"),  # 256 GiB host only
    # 2026-12-03: labelled config seeded-cdlist (game-like pair first, then the held-out noltcg release pair)
    ("15.3Pi-16.0RC1Pina-seeded", "15.3_Piltcg_seeded", "16.0-RC1_Piltcgnoassert_seeded"),
    ("15.2nl-15.3nl-seeded", "15.2_noltcg_seeded", "15.3_noltcg_seeded"),
]
PAIR = {p[0]: p for p in PAIRS + [("smoke", "smoke_a", "smoke_b"), ("calib-node-self", "calib_node", "calib_node"),
                                  ("smoke-seeded", "smoke_a_seeded", "smoke_b_seeded")]}


class MEMSTAT(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def memstat():
    m = MEMSTAT()
    m.dwLength = ctypes.sizeof(MEMSTAT)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m


def _meminfo_gb(key):
    for line in open("/proc/meminfo"):
        if line.startswith(key + ":"):
            return int(line.split()[1]) / 2**20
    raise KeyError(key)


def free_gb():
    if not WINDOWS:  # Linux: MemAvailable, the kernel's estimate of what can be used without swapping
        return _meminfo_gb("MemAvailable")
    return memstat().ullAvailPhys / 2**30


def commit_headroom_gb():
    """Commit limit minus commit charge (GlobalMemoryStatusEx: ullAvailPageFile). Linux: no commit gate (999)."""
    if not WINDOWS:
        return 999.0
    return memstat().ullAvailPageFile / 2**30


def compilers_running():
    if not WINDOWS:  # nothing is compiled on the Linux host
        return []
    r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                       creationflags=NO_WINDOW)
    names = {line.split(",")[0].strip('"').lower() for line in r.stdout.splitlines() if line}
    found = sorted(names & {"cl.exe", "link.exe", "lld-link.exe", "clang-cl.exe", "msbuild.exe", "scons.exe"})
    # scons runs as python.exe: look at command lines
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(python|pythonw|scons|cmd)' -and $_.CommandLine -match '(^|[\\\\/ \"])scons(\\.py|\\.bat|\\.exe)?([ \"]|$)' -and $_.ProcessId -ne $PID }).ProcessId"],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.stdout.strip():
        found.append("scons")
    return found


def drop_vm_caches():
    if not WINDOWS:  # native Docker on Linux: the host kernel reclaims page cache itself
        return
    if os.environ.get("DT_SKIP_DROP_CACHES") == "1":  # 2026-12-03: its `sync` hung ~3 h in the WSL VM (seeded queue)
        return
    """The WSL2 VM behind Docker keeps file pages (gzf, BinExport, image layers) cached and does not give
    that memory back to Windows by itself; dropping the VM's page cache returns it (measured ~3.4 GB)."""
    subprocess.run(["docker", "run", "--rm", "--privileged", "--network", "none", "debian:trixie",
                    "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"],
                   creationflags=NO_WINDOW, capture_output=True)


def wait_for_memory(start_free_gb, need_commit_gb):
    """Block until free memory >= start_free_gb and commit headroom >= need_commit_gb.
    (Compilers are no longer waited for: since 2026-11-30 afternoon the build queue has its own memory gate,
    coordinator's instruction. compilers_running() is still logged.)"""
    while True:
        f, ch = free_gb(), commit_headroom_gb()
        if f >= start_free_gb and ch >= need_commit_gb:
            return f
        print(f"[wait] free {f:.1f} GB (need {start_free_gb}), commit headroom {ch:.1f} GB (need {need_commit_gb}), "
              f"compilers {compilers_running()}", flush=True)
        time.sleep(60)


class MemoryStop(Exception):
    pass


def docker_run(name, script_args, cap_gb, heap_gb, start_free_gb, kill_below_gb, commit_min_gb, host_mem_path,
               ghidra_heap_gb=None, time_limit_s=None, yield_to_builds=False):
    """Agreed with the coordinator 2026-11-30: container <= 4 GB, heap below that, wait for compilers,
    stop (and do not retry) if free memory < 2.5 GB or commit headroom < 2 GB during a run."""
    drop_vm_caches()
    start_free = wait_for_memory(start_free_gb, cap_gb + commit_min_gb)
    if ghidra_heap_gb:  # opt-in (2026-12-01); without it analyzeHeadless keeps its hard-coded 2 GB
        script_args = ["/s/container/heap.sh", str(ghidra_heap_gb)] + list(script_args)
    cmd = ["docker", "run", "--rm", "--name", name, "--network", "none", "--cpus", "4",
           "--memory", f"{cap_gb}g", "--memory-swap", f"{cap_gb}g",
           "-e", f"MAXMEM={heap_gb}G",
           "-v", f"{OUT}:/out"] + SCRIPT_MOUNTS
    for key, path in MOUNTS.items():
        if Path(path).exists():  # on the Linux host only godot_analyst exists
            cmd += ["-v", f"{path}:/a/{key}:ro"]
    cmd += [IMAGE, "bash"] + script_args
    print("[run]", " ".join(script_args), f"(free {start_free:.1f} GB)", flush=True)
    log = open(Path(host_mem_path).with_name("docker.stdout"), "w")
    p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    low, low_commit, killed, t0 = start_free, commit_headroom_gb(), None, time.time()
    while p.poll() is None:
        time.sleep(5)
        f, ch = free_gb(), commit_headroom_gb()
        low, low_commit = min(low, f), min(low_commit, ch)
        if (f < kill_below_gb or ch < commit_min_gb) and not killed:
            killed = f"free {f:.2f} GB, commit headroom {ch:.2f} GB"
        elif time_limit_s and time.time() - t0 > time_limit_s and not killed:
            killed = f"time limit {time_limit_s} s"
        elif yield_to_builds and not killed and int(time.time() - t0) % 60 < 5 and compilers_running():
            killed = "yielded to a build: " + ",".join(compilers_running())
        if killed and p.poll() is None and not getattr(p, "_kill_sent", False):
            p._kill_sent = True
            print(f"[kill] {killed}", flush=True)
            subprocess.run(["docker", "kill", name], creationflags=NO_WINDOW, capture_output=True)
    log.close()
    drop_vm_caches()
    rec = {"free_gb_at_start": round(start_free, 2), "free_gb_min": round(low, 2),
           "commit_headroom_gb_min": round(low_commit, 2), "killed_for_memory": killed, "returncode": p.returncode,
           "host_wall_s": round(time.time() - t0, 1), "cap_gb": cap_gb,
           "ghidra_heap_gb_effective": ghidra_heap_gb or 2, "time_limit_s": time_limit_s}
    Path(host_mem_path).write_text(json.dumps(rec, indent=1))
    print("[done]", rec, flush=True)
    if killed:
        raise MemoryStop(killed)
    return p.returncode == 0


def refuse_small_host_for_xl(label):
    """heap-xl runs only on a host with MemTotal >= XL_MIN_MEMTOTAL_GIB (Linux; never locally)."""
    mt = _meminfo_gb("MemTotal") if not WINDOWS else memstat().ullTotalPhys / 2**30
    if mt < XL_MIN_MEMTOTAL_GIB:
        sys.exit(f"{label} needs MemTotal >= {XL_MIN_MEMTOTAL_GIB} GiB, this host has {mt:.1f} GiB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what")
    ap.add_argument("items", nargs="*")
    ap.add_argument("--config", default="default")
    ap.add_argument("--cap-gb", type=float, default=4.0)
    ap.add_argument("--heap-gb", type=int, default=3)
    ap.add_argument("--start-free-gb", type=float, default=6.0)
    ap.add_argument("--kill-below-gb", type=float, default=3.0)  # 3 GB from 2026-12-01
    ap.add_argument("--commit-min-gb", type=float, default=2.0)
    ap.add_argument("--gd-limit-s", type=int, default=4 * 3600)
    ap.add_argument("--ghidra-heap-gb", type=int, default=None)
    ap.add_argument("--time-limit-s", type=int, default=None)
    ap.add_argument("--yield-to-builds", action="store_true")
    a = ap.parse_args()
    common = dict(cap_gb=a.cap_gb, heap_gb=a.heap_gb, start_free_gb=a.start_free_gb,
                  kill_below_gb=a.kill_below_gb, commit_min_gb=a.commit_min_gb,
                  ghidra_heap_gb=a.ghidra_heap_gb, time_limit_s=a.time_limit_s, yield_to_builds=a.yield_to_builds)

    if a.what == "listfuncs":
        for b in a.items:
            d = OUT / "builds" / b
            docker_run(f"dt-list-{b.replace('.', '_')}", ["/s/container/listfuncs.sh", b],
                       host_mem_path=d / "host_mem_listfuncs.json", **common)
        return

    if a.what == "analyze":
        for b in a.items or list(BUILDS):
            d = OUT / "builds" / b
            if (d / "functions_final.jsonl").exists():
                print("[skip]", b)
                continue
            if b.startswith("gd"):  # Godot: frozen builds at the frozen heap, _hmax/_large at their label only
                h, c = (LABELLED["heapmax"] if b.endswith("_hmax") else LABELLED["heap-large"] if b.endswith("_large")
                        else LABELLED["heap-xl"] if b.endswith("_xl") else (None, 4.0))
                if a.ghidra_heap_gb != h or a.cap_gb != c:
                    sys.exit(f"analyze {b} needs --ghidra-heap-gb {h} --cap-gb {c:g}")
                if b.endswith("_xl"):
                    refuse_small_host_for_xl(f"analyze {b}")
            d.mkdir(parents=True, exist_ok=True)
            key, folder = BUILDS[b]
            script = ["/s/container/analyze.sh", b, f"/a/{key}/{folder}/target.exe"]
            if b.endswith("_seeded"):  # seeded-cdlist: heap8g only, seed file from seed_cdlist.py
                h, c = LABELLED["heap8g"]
                if a.ghidra_heap_gb != h or a.cap_gb != c:
                    sys.exit(f"analyze {b} (seeded-cdlist) needs --ghidra-heap-gb {h} --cap-gb {c:g}")
                if not (d / "seed_starts.txt").exists():
                    sys.exit(f"analyze {b}: no seed_starts.txt (run seed_cdlist.py {b[:-len('_seeded')]})")
                script = ["/s/container/analyze_seeded.sh", b, f"/a/{key}/{folder}/target.exe",
                          f"/out/builds/{b}/seed_starts.txt"]
            docker_run(f"dt-analyze-{b.replace('.', '_')}", script, host_mem_path=d / "host_mem.json", **common)
        return

    if a.what == "vt" and a.config in LABELLED:  # labelled configs 2026-12-02: VT defaults, bigger heap
        h, c = LABELLED[a.config]
        if a.ghidra_heap_gb != h or a.cap_gb != c:
            sys.exit(f"vt --config {a.config} needs --ghidra-heap-gb {h} --cap-gb {c:g}")
        if a.config == "heap-xl":
            refuse_small_host_for_xl("vt --config heap-xl")
    if a.what.endswith("-large") and a.cap_gb != LABELLED["heap-large"][1]:  # BinDiff has no heap: label = cap
        sys.exit(f"{a.what} needs --cap-gb {LABELLED['heap-large'][1]:g}")
    if a.what.endswith("-xl"):
        if a.cap_gb != LABELLED["heap-xl"][1]:
            sys.exit(f"{a.what} needs --cap-gb {LABELLED['heap-xl'][1]:g}")
        refuse_small_host_for_xl(a.what)
    tools = {"vt": "vt-" + a.config, "bindiff": "bindiff", "bindiff-noaddrnames": "bindiff-noaddrnames",
             "bindiff-large": "bindiff-large", "bindiff-noaddrnames-large": "bindiff-noaddrnames-large",
             "bindiff-xl": "bindiff-xl", "bindiff-noaddrnames-xl": "bindiff-noaddrnames-xl",
             "ghidriff": "ghidriff"}
    if a.what == "all-pairs":
        tool, pairs = a.items[0], [p[0] for p in PAIRS]
    else:
        tool, pairs = a.what, a.items
    for pid in pairs:
        _, old, new = PAIR[pid]
        d = OUT / "pairs" / pid / tools[tool]
        if (d / "matches.jsonl").exists() or list(d.glob("*.BinDiff")):
            print("[skip]", pid, tool)
            continue
        if not all((OUT / "builds" / b / "functions_final.jsonl").exists() for b in (old, new)):
            print("[missing analysis]", pid)
            continue
        d.mkdir(parents=True, exist_ok=True)
        cdir = f"/out/pairs/{pid}/{tools[tool]}"
        if tool == "vt":
            args = ["/s/container/vt.sh", old, new, a.config, cdir]
        elif tool in ("bindiff", "bindiff-large", "bindiff-xl"):
            args = ["/s/container/bindiff.sh", old, new, cdir]
        elif tool in ("bindiff-noaddrnames", "bindiff-noaddrnames-large", "bindiff-noaddrnames-xl"):
            args = ["/s/container/bindiff.sh", old, new, cdir, "noaddrnames"]
        else:
            args = ["/s/container/ghidriff.sh", old, new, cdir, str(a.gd_limit_s)]
        docker_run(f"dt-{tools[tool]}-{pid.replace('.', '_')}", args, host_mem_path=d / "host_mem.json", **common)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MemoryStop as e:
        print("[STOPPED for memory, not retrying]", e, flush=True)
        sys.exit(3)
