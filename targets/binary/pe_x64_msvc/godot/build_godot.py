"""
build_godot.py - Godot stand-in: build one release in one configuration with MSVC 14.44 + SCons, keep the
PDB and map as truth, and write a build receipt read from what the build actually ran.

    python build_godot.py --release 4.7.2 --config P --target editor
    python build_godot.py --release 4.7.2 --config noltcg --target template_release --configure-only

Reads:  <lab>/src/godot.git                       shallow clone holding the release tags
Writes: <lab>/builds/<rel>/<cfgdir>/               git worktree of the tag; SCons builds in place (large)
        <lab>/truth/<rel>/<cfgdir>/                godot.exe/.pdb/.map, build_receipt.json, compile_commands.json,
                                                   scons.log, link_gate.jsonl, scons_site.json
        <lab>/analyst/<rel>_<cfgdir>/target.exe    the executable alone (byte copy; input of the claims stage)
        <lab>/run/<rel>/<cfgdir>/                  headless smoke run (self-contained mode, tiny script project)
<cfgdir> = <config>_<target short name>, e.g. P_editor, noltcg_tmpl.

How the compiler is chosen: SCons 4.11 cannot see Visual Studio 18 Insiders, so scons_site/site_init.py
(loaded with --site-dir) hands SCons the environment that the spike's locate_toolchain()/make_env() computes
for toolset 14.44.35207 (REFORGE_MSVC_DIR), and replaces LINK by link_gate.bat (memory gate; see link_gate.py).
Godot's sources and build scripts are not changed; every option below is one of Godot's own SCons options.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc import build_msvc  # noqa: E402  (spike module, unchanged)
from targets.binary.pe_x64_msvc.common import memwatch  # noqa: E402  (pilot module, unchanged)
from targets.binary.pe_x64_msvc.godot import diskgate  # noqa: E402
from targets.binary.pe_x64_msvc.godot import guard_exempt  # noqa: E402  (exempt.1, coordinator 2026-12-02 07:16)

LAB = lab("godot")
REPO = LAB / "src" / "godot.git"
SCONS_PY = LAB / "tools" / "scons-venv" / "Scripts" / "python.exe"
GATE_PY = Path(sys.executable)
TOOLSETS = {"14.44": "14.44.35207", "14.51": "14.51.36231"}   # 14.44 = the game's; 14.51 only as a recorded fallback
TOOLSET = TOOLSETS["14.44"]
TARGETS = {"editor": "editor", "template_release": "tmpl"}
GUARD_MB = 6000          # rule: keep at least 6 GB of physical memory free
GUARD_COMMIT_MB = 4096   # coordinator 2026-11-30: keep commit headroom too; links need expected peak + 4 GB of both
LINK_MARGIN_MB = 4096        # commit headroom: expected peak + 4 GB
# physical: coordinator 2026-12-01, after the first template link waited at 11.5-12 GB free against 12 GB:
# 9 GB (= the inferred 6 GB noltcg peak + 3 GB); for a larger expected peak, expected + 3 GB
LINK_NEED_PHYS_MB = 9000
LINK_PHYS_MARGIN_MB = 3000
# expected link peak working set when no measurement exists yet (inferred, not measured; pass --link-expect-mb
# from a measured link_gate.jsonl once one exists)
LINK_EXPECT_DEFAULT_MB = {"none": 6000, "full": 16000}
JOBS_MAX = 8             # rule: at most 8 parallel compile jobs

# One factor per contrast configuration.  Common to all: debug_symbols=yes (/Zi /FS, /DEBUG:FULL, separate
# PDB), use_static_cpp=no (/MD, the game's dynamic CRT), disable_exceptions=no (/EHsc; Godot's default
# defines _HAS_EXCEPTIONS=0 and passes no /EH), /GR (Godot always), linkflags /OPT:ICF (Godot passes only
# /OPT:REF, which folds identical functions in the limited form only) /MAP /MAPINFO:EXPORTS /PDBALTPATH:%_PDB%.
CONFIGS = {
    "P":      {"desc": "game-like: optimize=speed (/O2), lto=full (/GL + /LTCG), /OPT:REF /OPT:ICF",
               "optimize": "speed", "lto": "full"},
    "noltcg": {"desc": "as P, link-time code generation off (lto=none)", "optimize": "speed", "lto": "none"},
    "Od":     {"desc": "as P, unoptimised (optimize=none -> /Od), LTCG kept as in OpenTTD's Od", "optimize": "none", "lto": "full"},
    "Piltcg": {"desc": "as P, linked with /LTCG:INCREMENTAL (link_gate swaps Godot's /LTCG)", "optimize": "speed", "lto": "full",
               "iltcg": True},
}
LINKFLAGS = "/OPT:ICF /MAP /MAPINFO:EXPORTS /PDBALTPATH:%_PDB%"


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cfgdir_of(config, target, toolset="14.44", variant=""):
    """P_editor; a non-game toolset adds -msvc<ver>, a recorded deviation adds -<variant> (e.g. P_editor-cg1)."""
    return "%s_%s%s%s" % (config, TARGETS[target], "" if toolset == "14.44" else "-msvc" + toolset, ("-" + variant) if variant else "")


def toolchain(toolset="14.44"):
    tc_root = build_msvc.locate_toolchain()        # highest installed, only to find vs_root
    os.environ["REFORGE_MSVC_DIR"] = str(Path(tc_root["vs_root"]) / "VC" / "Tools" / "MSVC" / TOOLSETS[toolset])
    tc = build_msvc.locate_toolchain()
    env = build_msvc.make_env(tc)
    sdk_inc = Path(tc["windows_sdk_root"]) / "Include" / tc["windows_sdk_version"]
    sdk_bin = Path(tc["windows_sdk_root"]) / "bin" / tc["windows_sdk_version"] / "x64"
    # Godot's Windows platform code includes WinRT/C++/WinRT headers (text-to-speech): the SDK's winrt and
    # cppwinrt folders, which vcvarsall would also put on INCLUDE.  rc.exe/mt.exe come from the SDK bin.
    inc = env["INCLUDE"].split(os.pathsep) + [str(sdk_inc / d) for d in ("winrt", "cppwinrt") if (sdk_inc / d).is_dir()]
    path = [tc["bin_dir"], str(sdk_bin)] + env["PATH"].split(os.pathsep)[1:]
    settings = {"PATH": os.pathsep.join(path), "INCLUDE": os.pathsep.join(inc), "LIB": env["LIB"],
                "LIBPATH": os.pathsep.join([str(Path(tc["msvc_dir"]) / "lib" / "x64")]), "VSLANG": "1033"}
    return tc, env, settings


ICE_RE = re.compile(r"\b(C1001|LNK1000)\b|internal compiler error", re.I)
ICE_SRC_RE = re.compile(r"^\s*(?P<src>[A-Za-z]:[\\/][^()]+?|[^\s()][^()]*?\.(?:c|cc|cpp|cxx|h|hpp|inc))\s*\(\d+(?:,\d+)?\)\s*:\s*fatal error C1001",
                        re.I)


def internal_errors(log: Path) -> dict:
    """C1001 / LNK1000 lines from a failed build log (LTCG heads-up: record the failing unit and an excerpt)."""
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    hits = [i for i, l in enumerate(lines) if ICE_RE.search(l)]
    units = []
    for i in hits:
        m = ICE_SRC_RE.search(lines[i])
        if m and m.group("src").strip() not in units:
            units.append(m.group("src").strip())
    excerpt = []
    for i in hits[:5]:
        excerpt += lines[max(0, i - 3): i + 4] + ["..."]
    return {"lines": [lines[i] for i in hits[:20]], "units": units, "excerpt": excerpt[:80]}


def exe_path_of(bdir: Path, target: str) -> Path:
    return bdir / "bin" / ("godot.windows.%s.x86_64.exe" % target)


def git(*a, cwd=None):
    r = subprocess.run(["git"] + list(a), cwd=str(cwd or REPO), capture_output=True, text=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.stdout.strip()


# --------------------------------------------------------------------------- memory guard during compiles
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
k32.OpenProcess.restype = wintypes.HANDLE
k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]


def descendants(root_pid):
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    e = PROCESSENTRY32W()
    e.dwSize = ctypes.sizeof(e)
    procs = []
    ok = k32.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        procs.append((e.th32ProcessID, e.th32ParentProcessID, e.szExeFile.lower()))
        ok = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    kids, frontier = {}, {root_pid}
    while frontier:
        nxt = set()
        for pid, ppid, name in procs:
            if ppid in frontier and pid not in kids and pid != root_pid:
                kids[pid] = name
                nxt.add(pid)
        frontier = nxt
    return kids


def set_suspended(pid, suspend):
    h = k32.OpenProcess(0x0800, False, pid)       # PROCESS_SUSPEND_RESUME
    if not h:
        return False
    try:
        return (ntdll.NtSuspendProcess(h) if suspend else ntdll.NtResumeProcess(h)) == 0
    finally:
        k32.CloseHandle(h)


class Guard:
    """Every 2 s: if free physical memory falls under GUARD_MB or commit headroom (commit limit minus
    commit charge) under GUARD_COMMIT_MB, suspend this build's cl.exe processes (descendants of the SCons
    process) until both are back 1000 MB above their floors; log every event.  exempt.1 (2026-12-02): the
    largest cl.exe (>= 2 GB working set) is not suspended, with a 30 min CPU cap and a hard floor (guard_exempt.py)."""
    def __init__(self, root_pid, disk_floors=None):
        self.root, self.events, self.suspended = root_pid, [], set()
        self.intervals, self._since = [], None        # pause windows [start, end] (epoch s), for overlap accounting
        self.min_free = self.min_commit = None
        self.disk_floors = disk_floors or {}          # drive -> bytes that must stay free; below it the build is stopped
        self.min_disk, self.disk_abort = {}, None
        self._tick = 0
        self.exempt = guard_exempt.Exempt(LAB / "truth" / "guard_alerts.jsonl", tag=str(root_pid))
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            mm = memwatch.os_memory()
            free, cfree = mm["phys_free_mb"], mm["commit_free_mb"]
            self.min_free = free if self.min_free is None else min(self.min_free, free)
            self.min_commit = cfree if self.min_commit is None else min(self.min_commit, cfree)
            self._tick += 1
            if self.disk_floors and self._tick % 5 == 1 and not self.disk_abort:      # every 10 s
                for d, floor in self.disk_floors.items():
                    fb = diskgate.free_bytes(d)
                    self.min_disk[d] = fb if d not in self.min_disk else min(self.min_disk[d], fb)
                    if fb < floor:
                        self.disk_abort = {"t": time.strftime("%H:%M:%S"), "drive": d, "free_bytes": fb, "floor_bytes": floor}
                        self.events.append(dict(self.disk_abort, action="build process tree stopped"))
                        subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.root)], capture_output=True,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
                        break
            if free < GUARD_MB or cfree < GUARD_COMMIT_MB:
                cls = [pid for pid, name in descendants(self.root).items() if name == "cl.exe"]
                # exempt.1: the largest cl.exe (the one holding the memory) keeps running, see guard_exempt.py
                ex = self.exempt.choose(cls, free, cfree)
                for pid in cls:
                    if pid == ex:
                        if pid in self.suspended and set_suspended(pid, False):
                            self.suspended.discard(pid)
                            self.events.append({"t": time.strftime("%H:%M:%S"), "exempt_resumed": pid})
                        continue
                    if pid not in self.suspended and set_suspended(pid, True):
                        self.suspended.add(pid)
                if self.suspended and self._since is None:
                    self._since = time.time()
                if self.suspended:
                    self.events.append({"t": time.strftime("%H:%M:%S"), "phys_free_mb": free, "commit_free_mb": cfree,
                                        "suspended": len(self.suspended)})
            elif free >= GUARD_MB + 1000 and cfree >= GUARD_COMMIT_MB + 1000 and self.suspended:
                for pid in list(self.suspended):
                    set_suspended(pid, False)
                self.events.append({"t": time.strftime("%H:%M:%S"), "phys_free_mb": free, "commit_free_mb": cfree,
                                    "resumed": len(self.suspended)})
                self.suspended.clear()
                if self._since is not None:
                    self.intervals.append([round(self._since, 1), round(time.time(), 1)])
                    self._since = None
            self._stop.wait(2)

    def start(self):
        self._t.start()
        return self

    def stop(self):
        self._stop.set()
        self._t.join(timeout=10)
        for pid in list(self.suspended):
            set_suspended(pid, False)
        if self._since is not None:
            self.intervals.append([round(self._since, 1), round(time.time(), 1)])
            self._since = None
        return {"paused_seconds_total": round(sum(b - a for a, b in self.intervals)), "paused_intervals": self.intervals,
                "guard_phys_free_mb": GUARD_MB, "guard_commit_free_mb": GUARD_COMMIT_MB, "min_phys_free_mb_seen": self.min_free,
                "min_commit_free_mb_seen": self.min_commit,
                "suspend_events": len([e for e in self.events if "suspended" in e]), "events_head": self.events[:40],
                "exempt": {"version": guard_exempt.VERSION, "disabled": self.exempt.disabled, "events": self.exempt.events[:40]}}


# --------------------------------------------------------------------------- smoke run
SMOKE_GD = """extends SceneTree

func _init():
\tvar out = OS.get_executable_path().get_base_dir().path_join("smoke_ok.txt")
\tvar f = FileAccess.open(out, FileAccess.WRITE)
\tf.store_string(Engine.get_version_info().string + "\\n" + str(ClassDB.get_class_list().size()))
\tf.close()
\tquit(0)
"""


SMOKE_NODE_GD = """extends Node

func _ready():
\tvar out = OS.get_executable_path().get_base_dir().path_join("smoke_ok.txt")
\tvar f = FileAccess.open(out, FileAccess.WRITE)
\tf.store_string(Engine.get_version_info().string + "\\n" + str(ClassDB.get_class_list().size()))
\tf.close()
\tget_tree().quit(0)
"""
SMOKE_TSCN = """[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://smoke_node.gd" id="1"]

[node name="Smoke" type="Node"]
script = ExtResource("1")
"""


def smoke_test(exe: Path, run_dir: Path, template: bool = False) -> dict:
    """Headless run in self-contained mode (`_sc_` beside the exe keeps Godot out of %APPDATA%): a tiny
    project whose script writes the engine version and class count next to the exe, then quits.
    Editor: --path proj --script. Release templates are built with disable_path_overrides (default), which
    rejects --path and ignores --script (main/main.cpp, OVERRIDE_PATH_ENABLED); they run the project in the
    exe's own folder and start its main scene, so for them the project sits beside the exe with a main scene."""
    run_dir.mkdir(parents=True, exist_ok=True)
    for old in run_dir.iterdir():
        shutil.rmtree(old) if old.is_dir() else old.unlink()
    shutil.copyfile(exe, run_dir / "godot.exe")
    (run_dir / "_sc_").write_text("", encoding="utf-8")
    if template:
        (run_dir / "project.godot").write_text('config_version=5\n\n[application]\n\nconfig/name="smoke"\n'
                                               'run/main_scene="res://smoke.tscn"\n', encoding="utf-8")
        (run_dir / "smoke_node.gd").write_text(SMOKE_NODE_GD, encoding="utf-8")
        (run_dir / "smoke.tscn").write_text(SMOKE_TSCN, encoding="utf-8")
        cmd = [str(run_dir / "godot.exe"), "--headless"]
    else:
        proj = run_dir / "proj"
        proj.mkdir()
        (proj / "project.godot").write_text('config_version=5\n\n[application]\n\nconfig/name="smoke"\n', encoding="utf-8")
        (proj / "smoke.gd").write_text(SMOKE_GD, encoding="utf-8")
        cmd = [str(run_dir / "godot.exe"), "--headless", "--path", str(proj), "--script", "res://smoke.gd"]
    t0 = time.perf_counter()
    try:
        r = subprocess.run(cmd, cwd=str(run_dir), capture_output=True, timeout=600, creationflags=subprocess.CREATE_NO_WINDOW)
        rc, out = r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        rc, out = "TIMEOUT", ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", "replace")
    (run_dir / "smoke.log").write_text(out, encoding="utf-8")
    ok = run_dir / "smoke_ok.txt"
    return {"command": subprocess.list2cmdline(cmd[1:]), "exit_code": rc, "seconds": round(time.perf_counter() - t0, 1),
            "script_output": ok.read_text(encoding="utf-8").splitlines() if ok.is_file() else None,
            "output_tail": out.strip().splitlines()[-8:],
            "appdata_godot_exists_after": (Path(os.environ.get("APPDATA", "")) / "Godot").exists()}


# --------------------------------------------------------------------------- flags actually passed
def flags_from_compiledb(cc):
    sets = {}
    for e in cc:
        cmd = e.get("command") or subprocess.list2cmdline(e.get("arguments", []))
        toks = re.findall(r'"[^"]*"|\S+', cmd)
        flags = [t for t in toks[1:] if t[:1] in "/-" and not t.startswith(("/Fo", "-Fo", "/Fd", "/I", "-I", "/D", "-D", "/c", "-c"))]
        key = " ".join(flags)
        s = sets.setdefault(key, {"flags": flags, "count": 0, "example_source": e.get("file")})
        s["count"] += 1
    return sorted(sets.values(), key=lambda s: -s["count"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True, choices=sorted(CONFIGS))
    ap.add_argument("--target", required=True, choices=sorted(TARGETS))
    ap.add_argument("--jobs", type=int, default=JOBS_MAX)
    ap.add_argument("--configure-only", action="store_true", help="only write compile_commands.json (no compiling)")
    ap.add_argument("--skip-build", action="store_true", help="only collect artifacts and run the smoke test")
    ap.add_argument("--link-need-mb", type=int, default=LINK_NEED_PHYS_MB,
                    help="free physical memory link_gate waits for before a link (guard + expected link peak)")
    ap.add_argument("--link-expect-mb", type=int, default=0,
                    help="expected link peak working set; the link waits for this + 4 GB of free physical memory AND of "
                         "commit headroom (default by lto: %s, inferred)" % LINK_EXPECT_DEFAULT_MB)
    ap.add_argument("--start-need-mb", type=int, default=GUARD_MB + 6000)
    ap.add_argument("--start-need-commit-mb", type=int, default=GUARD_COMMIT_MB + 4000,
                    help="commit headroom the compile phase waits for before starting")
    ap.add_argument("--toolset", choices=sorted(TOOLSETS), default="14.44", help="14.51 only as a recorded fallback")
    ap.add_argument("--extra-linkflags", default="", help="a recorded deviation, e.g. /CGTHREADS:1")
    ap.add_argument("--keep-intermediates", action="store_true",
                    help="keep .obj/.lib after the build (needed only for a later relink, e.g. Piltcg from P)")
    ap.add_argument("--variant", default="", help="folder-name suffix naming the deviation (required with --extra-linkflags)")
    ap.add_argument("--no-gl-units", default="",
                    help="recorded deviation (LTCG ladder step 1): comma-separated source paths, relative to the tree, compiled "
                         "without /GL (site_init); needs --variant")
    ap.add_argument("--from-tree", default="",
                    help="cfgdir of a failed build of the same release whose tree is moved here (git worktree move) so only "
                         "changed units recompile and the disk cap holds")
    args = ap.parse_args(argv)
    jobs = min(args.jobs, JOBS_MAX)
    cfg = CONFIGS[args.config]
    if (args.extra_linkflags or args.no_gl_units) and not args.variant:
        raise SystemExit("--extra-linkflags/--no-gl-units need --variant (the deviation must show in the folder name)")
    no_gl = [u.strip().replace("\\", "/") for u in args.no_gl_units.split(",") if u.strip()]
    cfgdir = cfgdir_of(args.config, args.target, args.toolset, args.variant)
    from targets.binary.pe_x64_msvc.godot import cutoff  # coordinator ~18:40: Od and Piltcg are optional tonight; not started after the cutoff
    if cutoff.build_refused(LAB, args.config)[0] and not args.skip_build:
        tdir0 = LAB / "truth" / args.release / cfgdir
        tdir0.mkdir(parents=True, exist_ok=True)
        (tdir0 / "build_receipt.json").write_text(json.dumps({"status": "SKIPPED_AFTER_CUTOFF", "config": args.config,
            "t": time.strftime("%Y-%m-%dT%H:%M:%S"), "cutoff": "truth/optional_cutoff.json"}, indent=1), encoding="utf-8")
        print("optional build %s %s not started: past the cutoff" % (args.release, cfgdir), flush=True)
        return 0
    bdir = LAB / "builds" / args.release / cfgdir
    moved_from = None
    if args.from_tree and not (bdir / "SConstruct").is_file():
        src_tree = LAB / "builds" / args.release / args.from_tree
        if (src_tree / "SConstruct").is_file():
            bdir.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "-C", str(REPO), "worktree", "move", str(src_tree), str(bdir)], capture_output=True,
                               text=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if r.returncode != 0:
                raise SystemExit("worktree move failed: " + r.stderr)
            moved_from = str(src_tree)
    tdir = LAB / "truth" / args.release / cfgdir
    adir = LAB / "analyst" / ("%s_%s" % (args.release, cfgdir))
    rdir = LAB / "run" / args.release / cfgdir
    tdir.mkdir(parents=True, exist_ok=True)
    tag = args.release + "-stable"
    # ---- disk gate (before the worktree is even created)
    ccp_known = tdir / "compile_commands.json"
    units = len(json.loads(ccp_known.read_text(encoding="utf-8"))) if ccp_known.is_file() else diskgate.UNITS_FALLBACK[args.target]
    disk_est = diskgate.estimate(LAB, cfg["lto"], args.target, units, bdir, tdir, adir)
    disk_chk = diskgate.check(disk_est)
    drives = sorted(set(disk_est["by_drive_bytes"]))
    disk = {"estimate": disk_est, "gate": disk_chk, "units_source": "compile_commands" if ccp_known.is_file() else "fallback",
            "free_gb_before": {d: round(v / diskgate.GB, 2) for d, v in diskgate.free_all(drives).items()},
            "tree_bytes_before": diskgate.tree_bytes(bdir) if bdir.is_dir() else 0}
    if not (args.skip_build or args.configure_only) and not disk_chk["ok"]:
        rp = tdir / "build_receipt.json"
        prev = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else {}
        if prev.get("status") not in ("SUCCESS", "PARTIAL"):
            rp.write_text(json.dumps({"job": {"release": args.release, "config": args.config, "target": args.target},
                                      "status": "NOT_ENOUGH_DISK_OR_NOT_APPROVED", "disk": disk}, indent=1), encoding="utf-8")
        print("disk gate refused:", json.dumps(disk_chk["drives"]), flush=True)
        return 4
    if not (bdir / "SConstruct").is_file():
        bdir.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach", str(bdir), tag], capture_output=True, text=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode != 0:
            raise SystemExit("worktree add failed: " + r.stderr)

    tc, env_tc, settings = toolchain(args.toolset)
    tcd = build_msvc.describe_toolchain(tc, env_tc)
    link_exe = str(Path(tc["bin_dir"]) / "link.exe")
    expect = args.link_expect_mb or LINK_EXPECT_DEFAULT_MB[cfg["lto"]]
    gate_cfg = {"link_exe": link_exe, "link_expect_mb": expect,
                "link_expect_source": "argument" if args.link_expect_mb else "default (inferred)",
                "link_need_mb": max(args.link_need_mb, expect + LINK_PHYS_MARGIN_MB),
                "link_need_commit_mb": expect + LINK_MARGIN_MB, "log": str(tdir / "link_gate.jsonl"),
                "iltcg": bool(cfg.get("iltcg")), "work_dir": str(tdir), "max_wait_s": 6 * 3600,
                # coordinator 2026-12-02 ~07:30: stop the link cleanly if commit headroom < 4 GB or hard paging > 2 h
                "stop_commit_free_mb": 4096, "stop_paging_minutes": 120, "paging_pages_input_per_s": 1000,
                "alerts": str(LAB / "truth" / "guard_alerts.jsonl")}
    ov = tdir / "link_gate_override.json"             # coordinator decision file: gate values replace the computed ones
    if ov.is_file():
        o = json.loads(ov.read_text(encoding="utf-8"))
        gate_cfg["computed_before_override"] = {"link_need_mb": gate_cfg["link_need_mb"],
                                                "link_need_commit_mb": gate_cfg["link_need_commit_mb"]}
        gate_cfg["link_need_mb"], gate_cfg["link_need_commit_mb"] = int(o["phys_mb"]), int(o["commit_mb"])
        gate_cfg["override"] = o
    (tdir / "link_gate.json").write_text(json.dumps(gate_cfg, indent=1), encoding="utf-8")
    bat = tdir / "link_gate.bat"
    bat.write_text('@"%s" -X utf8 "%s" "%s" %%*\r\n' % (GATE_PY, HERE / "link_gate.py", tdir / "link_gate.json"), encoding="utf-8")
    site_cfg = {"msvc_version_family": "14.3", "settings": settings, "link": str(bat), "no_gl_units": no_gl}
    (tdir / "scons_site.json").write_text(json.dumps(site_cfg, indent=1), encoding="utf-8")

    scons_args = ["platform=windows", "arch=x86_64", "target=" + args.target, "optimize=" + cfg["optimize"], "lto=" + cfg["lto"],
                  "debug_symbols=yes", "separate_debug_symbols=no", "use_static_cpp=no", "disable_exceptions=no",
                  "d3d12=no", "accesskit=no", "mssdk_version=" + tc["windows_sdk_version"],
                  "compiledb=yes", "silence_msvc=no", "progress=no", "verbose=yes", "linkflags=" + (LINKFLAGS + " " + args.extra_linkflags).strip()]
    if args.configure_only:
        scons_args.append("compiledb_gen_only=yes")
    cmd = [str(SCONS_PY), "-X", "utf8", "-m", "SCons", "--site-dir=" + str(HERE / "scons_site"), "-j%d" % jobs] + scons_args
    penv = dict(os.environ, REFORGE_GODOT_SCONS_JSON=str(tdir / "scons_site.json"))
    penv.pop("REFORGE_MSVC_DIR", None)
    receipt_path = tdir / "build_receipt.json"
    receipt = {"builder": {"name": "build_godot", "version": "0.1.0"},
               "job": {"release": args.release, "config": args.config, "target": args.target, "config_dir": cfgdir, **cfg,
                       "toolset_requested": TOOLSETS[args.toolset], "jobs": jobs,
                       "deviation": {"extra_linkflags": args.extra_linkflags, "variant": args.variant,
                                     "no_gl_units": no_gl, "tree_moved_from": moved_from,
                                     "toolset_is_the_games": args.toolset == "14.44"}},
               "status": "STARTED", "flags": []}
    if receipt_path.is_file() and args.skip_build:
        old = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["build"] = old.get("build")
        receipt["memory"] = old.get("memory")
        receipt["disk"] = old.get("disk")
        receipt["smoke_rerun_of"] = {"status": old.get("status"), "flags": old.get("flags"),
                                     "smoke_run": old.get("smoke_run")}
    if not args.skip_build:
        ok, waited, m = memwatch.wait_for_memory(args.start_need_mb, args.start_need_commit_mb, 6 * 3600,
                                                 log=lambda s: print(s, flush=True))
        receipt["memory"] = {"gate_before_start": {"need_phys_mb": args.start_need_mb, "need_commit_mb": args.start_need_commit_mb,
                                                   "ok": ok, "waited_s": waited, "memory": m},
                             "link_gate_config": {k: gate_cfg.get(k) for k in ("link_expect_mb", "link_expect_source",
                                                                               "link_need_mb", "link_need_commit_mb",
                                                                               "computed_before_override", "override")}}
        if not ok:
            receipt["status"] = "NOT_ENOUGH_MEMORY"
            receipt_path.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
            return 3
        (tdir / "link_gate.jsonl").unlink(missing_ok=True)
        log = tdir / ("scons_configure.log" if args.configure_only else "scons.log")
        if log.is_file() and log.stat().st_size:      # 2026-12-02: a rerun used to overwrite the previous run's log
            log.rename(log.with_name("%s.until_%s.log" % (log.stem, time.strftime("%m%d_%H%M", time.localtime(log.stat().st_mtime)))))
        sampler = memwatch.Sampler(["cl.exe", "link.exe"]).start()
        t0 = time.perf_counter()
        with open(log, "w", encoding="utf-8", errors="replace") as f:
            f.write("$ " + subprocess.list2cmdline(cmd) + "\n")
            f.flush()
            p = subprocess.Popen(cmd, cwd=str(bdir), env=penv, stdout=f, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            guard = Guard(p.pid, {d: disk_chk["drives"][d]["floor_gb"] * diskgate.GB for d in drives}).start()
            rc = p.wait()
        secs = round(time.perf_counter() - t0, 1)
        receipt["memory"].update({"build": sampler.stop(), "guard": guard.stop()})
        receipt["build"] = {"command": subprocess.list2cmdline(cmd), "cwd": str(bdir), "exit_code": rc, "seconds": secs, "log": str(log)}
        disk["min_free_gb_during_build"] = {d: round(v / diskgate.GB, 2) for d, v in guard.min_disk.items()}
        receipt["disk"] = disk
        if guard.disk_abort:
            receipt["flags"].append("DISK_FLOOR_HIT_BUILD_STOPPED")
            disk["abort"] = guard.disk_abort
        if rc != 0:
            receipt["status"] = "BUILD_FAILED" if not guard.disk_abort else "DISK_FLOOR_HIT"
            receipt["build"]["log_tail"] = log.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
            ice = internal_errors(log)
            lg = tdir / "link_gate.jsonl"
            txt = "\n".join(receipt["build"]["log_tail"])
            if lg.is_file() and any(json.loads(x).get("exit_code") == "NOT_ENOUGH_MEMORY" for x in lg.read_text(encoding="utf-8").splitlines() if x.strip()):
                receipt["status"] = "LINK_GATE_TIMEOUT"      # a gate refusal, not a build failure; the objects allow a relink
            elif lg.is_file() and any(json.loads(x).get("stopped") for x in lg.read_text(encoding="utf-8").splitlines() if x.strip()):
                receipt["status"] = "LINK_STOPPED"           # link stopped by its own safety rule; objects kept for a relink
            elif "Traceback" in txt and "link_gate.py" in txt:
                receipt["status"] = "LINK_WRAPPER_ERROR"     # the pilot's link wrapper failed, not the build; objects kept
            receipt["build"]["exe_present"] = exe_path_of(bdir, args.target).is_file()
            if ice["lines"]:
                receipt["status"] = "INTERNAL_COMPILER_ERROR"
                receipt["internal_error"] = ice
            receipt_path.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
            print("build failed, see", log)
            return 1
    ccp = bdir / "compile_commands.json"
    if ccp.is_file():
        shutil.copyfile(ccp, tdir / "compile_commands.json")
    if args.configure_only:
        receipt["status"] = "CONFIGURED"
        receipt_path.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
        print("configured", bdir, "compile commands:", ccp.is_file())
        return 0

    stem = "godot.windows.%s.x86_64" % args.target
    exe, pdb, mapf = bdir / "bin" / (stem + ".exe"), bdir / "bin" / (stem + ".pdb"), bdir / "bin" / (stem + ".map")
    artifacts = {}
    for key, p in (("exe", exe), ("pdb", pdb), ("map", mapf)):
        if not p.is_file():
            receipt["flags"].append("NO_ARTIFACT_" + key.upper())
            continue
        dest = tdir / ("godot." + key)
        shutil.copyfile(p, dest)
        artifacts[key] = {"sha256": sha256_file(p), "size_bytes": p.stat().st_size, "truth_copy": str(dest), "built_as": str(p)}
    wrap = bdir / "bin" / (stem + ".console.exe")
    if wrap.is_file():
        artifacts["console_wrapper_not_used"] = {"path": str(wrap), "size_bytes": wrap.stat().st_size}
    cc = json.loads((tdir / "compile_commands.json").read_text(encoding="utf-8")) if (tdir / "compile_commands.json").is_file() else []
    links = [json.loads(x) for x in (tdir / "link_gate.jsonl").read_text(encoding="utf-8").splitlines()] if (tdir / "link_gate.jsonl").is_file() else []
    receipt["flags_passed"] = {"compile_units": len(cc), "compile_flag_sets": flags_from_compiledb(cc)[:12],
                               "links": [{k: l.get(k) for k in ("args_out", "exit_code", "seconds", "link_peak_working_set_mb",
                                                                "min_phys_free_mb_during_link", "min_commit_free_mb_during_link",
                                                                "memory_gate", "iltcg_rewrite")}
                                         for l in links],
                               "main_link_response_file": next((t for l in links for t in (l.get("response_files") or {}).values()
                                                                if stem + ".exe" in t and ".console." not in t), None)}
    if exe.is_file():
        adir.mkdir(parents=True, exist_ok=True)
        for old in adir.iterdir():
            old.unlink()
        shutil.copyfile(exe, adir / "target.exe")
        artifacts["analyst_exe"] = {"path": str(adir / "target.exe"), "sha256": sha256_file(adir / "target.exe")}
        receipt["smoke_run"] = smoke_test(exe, rdir, template=args.target != "editor")
        if receipt["smoke_run"]["exit_code"] != 0 or not receipt["smoke_run"]["script_output"]:
            receipt["flags"].append("SMOKE_RUN_FAILED")
    receipt.update({
        "source": {"repo": "https://github.com/godotengine/godot", "tag": tag, "commit": git("rev-parse", "HEAD", cwd=bdir),
                   "commit_date": git("log", "-1", "--format=%cI", cwd=bdir), "dirty_tracked": bool(git("status", "--porcelain", "--untracked-files=no", cwd=bdir)),
                   "build_dir": str(bdir), "build_dir_resolved": str(bdir.resolve())},
        "toolchain": {k: tcd[k] for k in ("msvc_toolset_version", "windows_sdk_version", "cl_banner", "link_banner", "tool_files", "vs_root")},
        "tools": {"scons": subprocess.run([str(SCONS_PY), "-m", "SCons", "--version"], capture_output=True, text=True,
                                          creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip().splitlines()[-3:],
                  "python_for_scons": str(SCONS_PY), "site_dir": str(HERE / "scons_site"),
                  "site_init_sha256": sha256_file(HERE / "scons_site" / "site_init.py"),
                  "link_gate_sha256": sha256_file(HERE / "link_gate.py")},
        "dependencies": {"note": "Godot vendors all third-party code under thirdparty/; no package manager",
                         "installed_dir": None},
        "scons_args": scons_args, "artifacts": artifacts,
    })
    if not args.skip_build:
        # ---- disk: measure what this build wrote, then drop this build's own intermediates
        after_build = diskgate.tree_bytes(bdir)
        # the whole tree at the end of the build, before intermediates are deleted (checkout + objects + bin): the
        # same quantity for a fresh build and for a resumed one (relink), whose objects were written earlier
        meas = {"tree_bytes_written": after_build, "units": len(cc) or units,
                "definition": "tree size at end of build, before intermediates are deleted",
                "resumed_tree": disk["tree_bytes_before"] > 2**30}
        meas["tree_bytes_per_unit"] = int(meas["tree_bytes_written"] / meas["units"]) if meas["units"] else None
        meas["analyst_bytes"] = (adir / "target.exe").stat().st_size if (adir / "target.exe").is_file() else None
        meas["truth_artifact_bytes"] = sum(a.get("size_bytes", 0) for k, a in artifacts.items() if k in ("exe", "pdb", "map"))
        disk["measured"] = meas
        if not args.keep_intermediates:
            freed, n = 0, 0
            tracked = {str((bdir / t).resolve()).lower() for t in
                       git("ls-files", "*.obj", "*.lib", "*.pdb", cwd=bdir).splitlines() if t.strip()}
            for root, dirs, files in os.walk(bdir):
                if Path(root) == bdir / "bin" or ".git" in Path(root).parts:
                    continue
                for f in files:
                    if f.endswith((".obj", ".lib")) or (Path(root) == bdir and f.startswith("vc") and f.endswith(".pdb")):
                        fp = Path(root) / f
                        if str(fp.resolve()).lower() in tracked:
                            continue
                        freed += fp.stat().st_size
                        fp.unlink()
                        n += 1
            disk["intermediates_deleted"] = {"files": n, "bytes": freed, "kinds": ".obj, .lib outside bin/, root vc*.pdb"}
        else:
            disk["intermediates_deleted"] = {"files": 0, "bytes": 0, "kept": "--keep-intermediates"}
        disk["tree_bytes_after"] = diskgate.tree_bytes(bdir)
        disk["free_gb_after"] = {d: round(v / diskgate.GB, 2) for d, v in diskgate.free_all(drives).items()}
        receipt["disk"] = disk
    receipt["status"] = "SUCCESS" if not receipt["flags"] else "PARTIAL"
    receipt_path.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(args.release, cfgdir, receipt["status"], receipt["flags"], "smoke:", receipt.get("smoke_run", {}).get("exit_code"), flush=True)
    return 0 if receipt["status"] == "SUCCESS" else 2


if __name__ == "__main__":
    sys.exit(main())
