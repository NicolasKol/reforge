"""
build_openttd.py - OpenTTD stand-in pilot: build one release in one configuration with MSVC + CMake +
Ninja + vcpkg, keep the PDB and map as truth, and write a build receipt read from what the build system
actually ran.

Who calls it: a person or run_pilot.py:
    python build_openttd.py --release 15.3 --config P
Reads:  <lab>/src/openttd-<release>/        source checkout (git, tag)
        <lab>/tools/vcpkg/                 vcpkg clone (manifest mode; OpenTTD's own vcpkg.json and baseline)
Writes: <lab>/builds/<release>/<config>/    CMake/Ninja build tree (large, regenerable)
        <lab>/truth/<release>/<config>/     openttd.pdb, openttd.map, build_receipt.json, ninja_commands.txt
        <lab>/analyst/<release>_<config>/target.exe   the executable alone (byte copy)
        <lab>/run/<release>/<config>/        a run folder for the headless smoke test (exe + game data)

The compiler environment comes from the spike's locate_toolchain()/make_env() (no vcvars), extended by
the SDK bin directory (rc.exe, mt.exe) and the CMake/Ninja that ship with Visual Studio.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc import build_msvc  # noqa: E402  (spike module, imported unchanged)

LAB = lab("openttd")
VCPKG = LAB / "tools" / "vcpkg"
VCPKG_INSTALLED = LAB / "tools" / "vcpkg_installed"
TRIPLET = "x64-windows-static-md"   # dependencies linked statically, C runtime dynamic (the game's /MD)
MANIFEST_DIR = LAB / "tools" / "manifest_openttd15"   # OpenTTD's vcpkg.json plus one override, see its $comment
OPENGFX_TAR = LAB / "tools" / "opengfx-8.0" / "x" / "opengfx-8.0.tar"

# One factor per contrast configuration.  All: CMAKE_BUILD_TYPE=Release, /MD via the triplet, /GR /EHsc
# (CMake defaults), /Z7 debug info in the objects, /DEBUG:FULL, /INCREMENTAL:NO, /MAP, PDB named
# without a path in the executable.  /DEBUG would turn REF and ICF off by default, so both are explicit.
CONFIGS = {
    "P":       {"desc": "primary: /O2 /Ob2, LTCG on all project objects, /OPT:REF,ICF",
                "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:ICF"},
    "noltcg":  {"desc": "as P, link-time code generation off",
                "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": False, "opt": "/OPT:REF /OPT:ICF"},
    "noicf":   {"desc": "as P, identical-code folding off",
                "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:NOICF"},
    "Od":      {"desc": "as P, unoptimised (/Od /Ob0)",
                "cxx_release": "/Od /Ob0 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:ICF"},
    # added for the 14.44 extension: P linked with incremental LTCG (CMake's IPO link option replaced by
    # /LTCG:INCREMENTAL through a project-include file, because CMake appends its own /LTCG last)
    "Piltcg":  {"desc": "as P, linked with /LTCG:INCREMENTAL",
                "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:ICF", "iltcg": True},
    # deviations tried for the MSVC 14.44 internal compiler error during link-time code generation (2026-11-30);
    # each differs from P in one point, recorded in the receipt as job.deviation
    "Pnogl1":  {"desc": "as P, but src/os/windows/win32_main.cpp compiled without /GL",
                "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:ICF", "hook": "nogl_win32_main.cmake",
                "deviation": "one translation unit (win32_main.cpp, the unit the 14.44 C1001 names) compiled with /GL-; all others /GL"},
    "Pcg1":    {"desc": "as P, link-time code generation single-threaded (/CGTHREADS:1)",
                "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:ICF /CGTHREADS:1",
                "deviation": "link-time code generation on one thread (/CGTHREADS:1) instead of the default"},
    # review finding E1 (2026-12-01): OpenTTD's OPTION_USE_ASSERTS defaults to OFF in 15.2/15.3 and ON in 16.0-RC1
    # (cmake/Options.cmake:59); the builder passed no value, so 16.0-RC1 P has assertions and 15.3 P has none.
    # Pnoassert = P with the 15.3 setting pinned; the first config with an explicit OpenTTD option.
    "Pnoassert": {"desc": "as P, with OPTION_USE_ASSERTS=OFF pinned (the 15.2/15.3 default)",
                  "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:ICF",
                  "cmake_defs": ["-DOPTION_USE_ASSERTS=OFF"],
                  "deviation": "OPTION_USE_ASSERTS=OFF given explicitly (16.0-RC1 defaults to ON, 15.2/15.3 to OFF)"},
    # game-like cross-release pair (coordinator, 2026-12-01 evening): the game carries the incremental-LTCG
    # entry, which only Piltcg reproduces (review B03).  Piltcgnoassert = Piltcg with assertions pinned off;
    # on 15.3 it equals Piltcg (OFF is 15.3's default), so the pair is 15.3 Piltcg -> 16.0-RC1 Piltcgnoassert.
    "Piltcgnoassert": {"desc": "as Piltcg (/LTCG:INCREMENTAL), with OPTION_USE_ASSERTS=OFF pinned",
                       "cxx_release": "/O2 /Ob2 /DNDEBUG", "ipo": True,  "opt": "/OPT:REF /OPT:ICF", "iltcg": True,
                       "cmake_defs": ["-DOPTION_USE_ASSERTS=OFF"],
                       "deviation": "Piltcg with OPTION_USE_ASSERTS=OFF given explicitly"},
    # review B02: most of the field target's code has no stack cookies, so the game-like pair is also built
    # without them.
    # /GS- applies to OpenTTD's own units; the vcpkg dependencies keep their default /GS.
    "Piltcgnoassertnogs": {"desc": "as Piltcgnoassert, with stack-cookie checks off (/GS-) on OpenTTD's units",
                           "cxx_release": "/O2 /Ob2 /DNDEBUG /GS-", "ipo": True,  "opt": "/OPT:REF /OPT:ICF", "iltcg": True,
                           "cmake_defs": ["-DOPTION_USE_ASSERTS=OFF"],
                           "deviation": "Piltcg with OPTION_USE_ASSERTS=OFF given explicitly and /GS- on the project's C and C++ units"},
}
# Toolsets beside the default (the highest installed, 14.51 here).  A non-default toolset gets its own
# config folder suffix, its own vcpkg installed tree and a triplet overlay so the dependencies use it too.
TOOLSETS = {"14.44": "14.44.35207"}
HOOKS = Path(__file__).resolve().parent / "cmake_hooks"


def toolset_suffix(toolset):
    return "" if not toolset else "-msvc" + toolset


def manifest_dir_for(release, src):
    """15.x: OpenTTD's vcpkg.json plus the breakpad override (MANIFEST_DIR).  Other releases: their own
    vcpkg.json unchanged (16.0-RC1's baseline already pins the fixed breakpad)."""
    return MANIFEST_DIR if release.startswith("15.") else src


def installed_dir_for(release, toolset):
    if release.startswith("15.") and not toolset:
        return VCPKG_INSTALLED                           # the original 14.51 tree, unchanged
    major = release.split(".")[0]
    return LAB / "tools" / ("vcpkg_installed%s%s" % ("" if major == "15" else "_" + major, toolset_suffix(toolset)))


def triplet_overlay(toolset):
    """A copy of vcpkg's x64-windows-static-md triplet that pins the platform toolset version."""
    if not toolset:
        return None
    d = LAB / "tools" / ("triplets" + toolset_suffix(toolset))
    d.mkdir(parents=True, exist_ok=True)
    base = (VCPKG / "triplets" / "community" / (TRIPLET + ".cmake"))
    if not base.is_file():
        base = VCPKG / "triplets" / (TRIPLET + ".cmake")
    text = base.read_text(encoding="utf-8")
    text += "\n# pilot: build every port with MSVC %s (v143 family)\nset(VCPKG_PLATFORM_TOOLSET v143)\nset(VCPKG_PLATFORM_TOOLSET_VERSION %s)\n" % (
        TOOLSETS[toolset], TOOLSETS[toolset])
    (d / (TRIPLET + ".cmake")).write_text(text, encoding="utf-8")
    return d
LINK_COMMON = "/DEBUG:FULL /INCREMENTAL:NO /MAP /MAPINFO:EXPORTS /PDBALTPATH:%_PDB%"


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def vs_cmake_dirs(tc: dict) -> tuple[Path, Path]:
    base = Path(tc["vs_root"]) / "Common7" / "IDE" / "CommonExtensions" / "Microsoft" / "CMake"
    return base / "CMake" / "bin", base / "Ninja"


def full_env(tc: dict) -> dict:
    env = build_msvc.make_env(tc)
    cm, nj = vs_cmake_dirs(tc)
    sdk_bin = Path(tc["windows_sdk_root"]) / "bin" / tc["windows_sdk_version"] / "x64"
    sysroot = env["SystemRoot"]
    extra = [str(cm), str(nj), str(sdk_bin), r"C:\Program Files\Git\cmd",
             os.path.join(sysroot, "System32", "WindowsPowerShell", "v1.0")]
    env["PATH"] = os.pathsep.join([env["PATH"].split(os.pathsep)[0]] + extra + env["PATH"].split(os.pathsep)[1:])
    # the spike's environment has ucrt, um, shared; OpenTTD's XAudio2 driver needs wrl\ (winrt) too
    inc = Path(tc["windows_sdk_root"]) / "Include" / tc["windows_sdk_version"]
    env["INCLUDE"] += os.pathsep + os.pathsep.join(str(inc / d) for d in ("winrt", "cppwinrt") if (inc / d).is_dir())
    for k in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "ProgramFiles", "ProgramFiles(x86)", "ProgramData",
              "SystemDrive", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "HOMEDRIVE",
              "HOMEPATH", "USERNAME", "windir"):
        if k in os.environ:
            env[k] = os.environ[k]
    env["VCPKG_DEFAULT_BINARY_CACHE"] = str(LAB / "tools" / "vcpkg_binary_cache")
    env["VCPKG_DOWNLOADS"] = str(LAB / "tools" / "vcpkg_downloads")
    env["VCPKG_DISABLE_METRICS"] = "1"
    env["VCPKG_ROOT"] = str(VCPKG)
    Path(env["VCPKG_DEFAULT_BINARY_CACHE"]).mkdir(parents=True, exist_ok=True)
    Path(env["VCPKG_DOWNLOADS"]).mkdir(parents=True, exist_ok=True)
    return env


def tool_versions(tc: dict, env: dict) -> dict:
    cm, nj = vs_cmake_dirs(tc)
    out = {}
    for name, exe, args in (("cmake", cm / "cmake.exe", ["--version"]), ("ninja", nj / "ninja.exe", ["--version"]),
                            ("vcpkg", VCPKG / "vcpkg.exe", ["version"]), ("git", Path(r"C:\Program Files\Git\cmd\git.exe"), ["--version"])):
        r = subprocess.run([str(exe)] + args, env=env, capture_output=True, text=True, errors="replace")
        out[name] = {"path": str(exe), "version": (r.stdout.strip().splitlines() or [""])[0],
                     "sha256": sha256_file(exe) if exe.is_file() else None}
    r = subprocess.run(["git", "-C", str(VCPKG), "rev-parse", "HEAD"], env=env, capture_output=True, text=True)
    out["vcpkg"]["registry_commit"] = r.stdout.strip()
    return out


def run_logged(cmd, env, cwd, log: Path, timeout=None):
    t0 = time.perf_counter()
    with open(log, "w", encoding="utf-8", errors="replace") as f:
        f.write("$ " + subprocess.list2cmdline([str(c) for c in cmd]) + "\n")
        f.flush()
        r = subprocess.run([str(c) for c in cmd], env=env, cwd=str(cwd), stdout=f, stderr=subprocess.STDOUT,
                           text=True, errors="replace", timeout=timeout)
    return r.returncode, round(time.perf_counter() - t0, 1)


def parse_flags_from_commands(cmds_text: str) -> dict:
    """Group the compiler and linker command lines that ninja ran by their flag set (sources stripped)."""
    compile_sets, link_cmds, lib_cmds = {}, [], []
    for line in cmds_text.splitlines():
        low = line.lower()
        if "cl.exe" in low and " /c " in line or ("cl.exe" in low and " -c " in line):
            toks = re.findall(r'"[^"]*"|\S+', line)
            flags = [t for t in toks if (t.startswith("/") or t.startswith("-")) and not t.lower().startswith(("/fo", "/fd", "/fp", "-fo", "/yu", "/yc", "/fi"))
                     and not re.match(r'^[/-][A-Za-z]:', t)]
            # drop per-file things
            flags = [t for t in flags if not t.startswith("/Fo") and not t.startswith("/Fd")]
            src = toks[-1].strip('"')
            key = " ".join(flags)
            ent = compile_sets.setdefault(key, {"flags": flags, "count": 0, "example_source": src})
            ent["count"] += 1
        elif "link.exe" in low or "vs_link_exe" in low:
            link_cmds.append(line)
        elif "lib.exe" in low or "/lib " in low:
            lib_cmds.append(line)
    return {"compile_flag_sets": sorted(compile_sets.values(), key=lambda e: -e["count"]),
            "link_commands": link_cmds, "lib_commands": lib_cmds}


def vcpkg_packages(installed: Path) -> list[dict]:
    status = installed / "vcpkg" / "status"
    pkgs, cur = [], {}
    if not status.is_file():
        return pkgs
    for line in status.read_text(encoding="utf-8").splitlines() + [""]:
        if not line.strip():
            if cur.get("Package") and cur.get("Status", "").endswith(" installed") and cur.get("Architecture") == TRIPLET:
                pkgs.append({k: cur.get(k) for k in ("Package", "Version", "Port-Version", "Architecture", "Abi", "Feature")})
            cur = {}
            continue
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            cur[k.strip()] = v.strip()
    return pkgs


def smoke_test(exe: Path, build_dir: Path, run_dir: Path, env: dict) -> dict:
    """Run the game headless from a run folder that holds the exe and the data the build tree prepared
    (lang, baseset, ai, game, scripts), plus OpenGFX.  -X keeps it off the user's Documents folder; -c
    points the config at the run folder; null video/sound/music/blitter; a new game with seed 1 for
    200 ticks, then the null video driver ends the program."""
    run_dir.mkdir(parents=True, exist_ok=True)
    for old in run_dir.iterdir():          # empty it (the folder itself may be some process's cwd)
        shutil.rmtree(old) if old.is_dir() else old.unlink()
    shutil.copyfile(exe, run_dir / exe.name)
    for sub in ("lang", "baseset", "ai", "game", "scripts", "docs"):
        s = build_dir / sub
        if s.is_dir():
            shutil.copytree(s, run_dir / sub)
    (run_dir / "baseset").mkdir(exist_ok=True)
    if OPENGFX_TAR.is_file():
        shutil.copyfile(OPENGFX_TAR, run_dir / "baseset" / OPENGFX_TAR.name)
    cfg = run_dir / "openttd.cfg"
    # the exe is a GUI-subsystem program (no stdout); the evidence that a game ran is the save the game
    # writes on exit, which this setting asks for
    cfg.write_text("[gui]\nautosave_on_exit = true\n", encoding="utf-8")
    cmd = [str(run_dir / exe.name), "-X", "-c", str(cfg), "-vnull:ticks=2000", "-snull", "-mnull", "-bnull",
           "-g", "-G", "1"]
    t0 = time.perf_counter()
    try:
        r = subprocess.run(cmd, cwd=str(run_dir), capture_output=True, timeout=300)
        rc, out = r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        rc, out = "TIMEOUT", ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", "replace")
    (run_dir / "smoke.log").write_text(out, encoding="utf-8")
    sav = run_dir / "save" / "autosave" / "exit.sav"
    gfx = re.search(r"\[graphicsset\]\s*name = (.*)", cfg.read_text(encoding="utf-8", errors="replace"))
    return {"exit_save_written": sav.is_file(), "exit_save_bytes": sav.stat().st_size if sav.is_file() else 0,
            "graphics_set_in_config": gfx.group(1).strip() if gfx else None,"command": subprocess.list2cmdline(cmd[1:]), "exit_code": rc, "seconds": round(time.perf_counter() - t0, 1),
            "output_tail": out.strip().splitlines()[-8:], "documents_openttd_exists_after": (Path(os.environ.get("USERPROFILE", "")) / "Documents" / "OpenTTD").exists()}


LTCG_MIN_COMMIT_MB = 10000


def keep_previous(tdir):
    """Copy an earlier attempt's receipt and logs to truth/<rel>/<cfg>/prev/<receipt mtime>/ before they are
    overwritten (2026-11-30: a resumed queue overwrote the 15.3 P-msvc14.44 C1001 log).  A SUCCESS receipt is not
    copied: the queue never rebuilds a finished build."""
    import shutil
    rc = tdir / "build_receipt.json"
    if not rc.is_file():
        return
    try:
        if json.loads(rc.read_text(encoding="utf-8")).get("status") == "SUCCESS":
            return
    except ValueError:
        pass
    dest = tdir / "prev" / time.strftime("%Y%m%d_%H%M%S", time.localtime(rc.stat().st_mtime))
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("build_receipt.json", "configure.log", "build_compile.log", "build.log"):
        if (tdir / name).is_file():
            shutil.copy2(tdir / name, dest / name)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True, choices=sorted(CONFIGS))
    ap.add_argument("--jobs", type=int, default=4)  # memory cap agreed 2026-11-29: at most 4 parallel compiler processes
    ap.add_argument("--skip-build", action="store_true", help="only collect artifacts and run the smoke test")
    ap.add_argument("--configure-only", action="store_true")
    ap.add_argument("--toolset", choices=sorted(TOOLSETS), help="build with this MSVC toolset (default: the highest installed); "
                    "output folders get the suffix -msvc<toolset>")
    ap.add_argument("--mem-gate", action="store_true", help="compile first, then wait for free memory before the "
                    "LTCG link (phys and commit >= --mem-need-mb), sample memory throughout")
    ap.add_argument("--mem-need-mb", type=int, default=6000, help="free memory before configure (and before the link unless --mem-need-link-mb)")
    ap.add_argument("--mem-need-link-mb", type=int, help="free memory before the link (one LTCG link of OpenTTD peaks at ~6.3 GB)")
    ap.add_argument("--mem-need-link-commit-mb", type=int, help="commit headroom (limit - charge) before the link; default = --mem-need-link-mb; "
                    "never below LTCG_MIN_COMMIT_MB for a link with link-time code generation")
    ap.add_argument("--mem-max-wait-s", type=int, default=6 * 3600)
    ap.add_argument("--mem-need-configure-mb", type=int, help="free physical memory before configure+compile; default --mem-need-mb")
    ap.add_argument("--mem-need-configure-commit-mb", type=int, help="commit headroom before configure+compile; default --mem-need-mb")
    ap.add_argument("--gate-note", help="why the gates differ from the usual ones; copied into receipt.memory.gate_note")
    ap.add_argument("--wait-godot-truth", action="store_true",
                    help="before configure and before the link, wait while a Godot truth stage runs (coordinator 2026-12-02)")
    ap.add_argument("--no-foreign-link", action="store_true",
                    help="before the link, wait while any other link.exe runs (coordinator 2026-12-01 evening)")
    ap.add_argument("--drop-objects", action="store_true", help="delete .obj/.pch of the build tree after collecting (disk)")
    args = ap.parse_args(argv)
    cfg = CONFIGS[args.config]
    cfgdir = args.config + toolset_suffix(args.toolset)
    src = LAB / "src" / ("openttd-" + args.release)
    bdir = LAB / "builds" / args.release / cfgdir
    tdir = LAB / "truth" / args.release / cfgdir
    adir = LAB / "analyst" / ("%s_%s" % (args.release, cfgdir))
    rdir = LAB / "run" / args.release / cfgdir
    for d in (bdir, tdir, adir):
        d.mkdir(parents=True, exist_ok=True)
    keep_previous(tdir)
    manifest_dir = manifest_dir_for(args.release, src)
    installed = installed_dir_for(args.release, args.toolset)
    overlay = triplet_overlay(args.toolset)
    memlog = {}
    if args.toolset:
        os.environ["REFORGE_MSVC_DIR"] = str(Path(build_msvc.locate_toolchain()["vs_root"]) / "VC" / "Tools" / "MSVC" / TOOLSETS[args.toolset])

    tc = build_msvc.locate_toolchain()
    env = full_env(tc)
    tc = build_msvc.describe_toolchain(tc, build_msvc.make_env(tc))
    tools = tool_versions(tc, env)
    if args.mem_gate:
        env["VCPKG_MAX_CONCURRENCY"] = str(args.jobs)    # vcpkg's port builds default to all cores
    cmake = str(vs_cmake_dirs(tc)[0] / "cmake.exe")
    cl = str(Path(tc["bin_dir"]) / "cl.exe").replace("\\", "/")
    configure = [cmake, "-S", str(src), "-B", str(bdir), "-G", "Ninja",
                 "-DCMAKE_BUILD_TYPE=Release",
                 "-DCMAKE_TOOLCHAIN_FILE=" + str(VCPKG / "scripts" / "buildsystems" / "vcpkg.cmake"),
                 "-DVCPKG_TARGET_TRIPLET=" + TRIPLET,
                 "-DVCPKG_INSTALLED_DIR=" + str(installed),
                 "-DVCPKG_MANIFEST_DIR=" + str(manifest_dir),
                 "-DCMAKE_MAKE_PROGRAM=" + str(vs_cmake_dirs(tc)[1] / "ninja.exe").replace("\\", "/"),
                 "-DCMAKE_C_COMPILER=" + cl, "-DCMAKE_CXX_COMPILER=" + cl,
                 "-DCMAKE_POLICY_DEFAULT_CMP0141=NEW", "-DCMAKE_MSVC_DEBUG_INFORMATION_FORMAT=Embedded",
                 "-DCMAKE_CXX_FLAGS_RELEASE=" + cfg["cxx_release"], "-DCMAKE_C_FLAGS_RELEASE=" + cfg["cxx_release"],
                 "-DCMAKE_INTERPROCEDURAL_OPTIMIZATION=" + ("ON" if cfg["ipo"] else "OFF"),
                 "-DCMAKE_EXE_LINKER_FLAGS=" + LINK_COMMON + " " + cfg["opt"],
                 "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]
    configure += cfg.get("cmake_defs", [])
    if overlay:
        configure.append("-DVCPKG_OVERLAY_TRIPLETS=" + str(overlay))
    if cfg.get("iltcg"):
        configure.append("-DCMAKE_PROJECT_INCLUDE=" + str(HOOKS / "iltcg.cmake").replace("\\", "/"))
    elif cfg.get("hook"):
        configure.append("-DCMAKE_PROJECT_INCLUDE=" + str(HOOKS / cfg["hook"]).replace("\\", "/"))
    receipt = {"builder": {"name": "build_openttd", "version": "0.2.0"},
               "job": {"release": args.release, "config": args.config, "config_dir": cfgdir, **cfg, "triplet": TRIPLET,
                       "toolset_requested": args.toolset or "default (highest installed)"},
               "status": "STARTED", "flags": []}
    if not args.skip_build:
        if args.mem_gate:
            from targets.binary.pe_x64_msvc.common import memwatch
            # coordinator 2026-12-01 evening: the configure/compile gate may be lower than the link gate (the compile
            # phase at 4 jobs peaked at about 1.2 GB of cl.exe); commit headroom is checked separately.
            need_cfg = args.mem_need_configure_mb or args.mem_need_mb
            need_cfg_commit = args.mem_need_configure_commit_mb or args.mem_need_mb
            t_cfg, g_seen = time.time(), []
            ok = True
            if args.wait_godot_truth:
                ok, _, g_seen = memwatch.wait_while_godot_truth(args.mem_max_wait_s, log=lambda s: print(s, flush=True))
            m = memwatch.os_memory()
            if ok:
                ok, _, m = memwatch.wait_for_memory(need_cfg, need_cfg_commit, args.mem_max_wait_s,
                                                    log=lambda s: print(s, flush=True))
            memlog["gate_before_configure"] = {"ok": ok, "waited_s": round(time.time() - t_cfg), "memory": m,
                                               "need_phys_free_mb": need_cfg, "need_commit_headroom_mb": need_cfg_commit,
                                               "wait_godot_truth": bool(args.wait_godot_truth),
                                               "godot_truth_seen": g_seen}
            if args.gate_note:
                memlog["gate_note"] = args.gate_note
            if not ok:
                receipt["status"] = "NOT_ENOUGH_MEMORY"
                receipt["memory"] = memlog
                (tdir / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
                print("not enough free memory before configure:", m)
                return 3
            sampler = memwatch.Sampler(["cl.exe", "link.exe", "vcpkg.exe", "cmake.exe", "ninja.exe", "msbuild.exe"]).start()
        rc, secs = run_logged(configure, env, bdir, tdir / "configure.log")
        if args.mem_gate:
            memlog["configure_incl_vcpkg"] = sampler.stop()
        receipt["configure"] = {"command": subprocess.list2cmdline(configure), "exit_code": rc, "seconds": secs}
        if rc != 0:
            receipt["status"] = "CONFIGURE_FAILED"
            (tdir / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
            print("configure failed, see", tdir / "configure.log")
            return 1
        if args.configure_only:
            print("configured", bdir)
            return 0
        build = [cmake, "--build", str(bdir), "--target", "openttd", "--", "-j", str(args.jobs), "-d", "keeprsp"]
        if args.mem_gate:
            # phase 1: everything but the executable's link (the game sources are the openttd_lib objects)
            pre = [cmake, "--build", str(bdir), "--target", "openttd_lib", "--", "-j", str(args.jobs), "-d", "keeprsp"]
            sampler = memwatch.Sampler(["cl.exe", "link.exe", "ninja.exe"]).start()
            rc, secs1 = run_logged(pre, env, bdir, tdir / "build_compile.log")
            memlog["compile_openttd_lib"] = dict(sampler.stop(), seconds=secs1, jobs=args.jobs)
            if rc != 0:
                receipt.update(status="BUILD_FAILED", memory=memlog)
                (tdir / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
                print("compile failed, see", tdir / "build_compile.log")
                return 1
            need_link = args.mem_need_link_mb or args.mem_need_mb
            need_commit = args.mem_need_link_commit_mb or need_link
            # coordinator 2026-11-30: no link with link-time code generation starts with less than 10 GB of commit
            # headroom, so an out-of-memory failure cannot be mistaken for the 14.44 compiler defect.  Applied to every
            # config: even noltcg links win32_main.cpp (the one /GL unit) with /LTCG.
            need_commit = max(need_commit, LTCG_MIN_COMMIT_MB)
            # coordinator 2026-12-01 evening: never start this link while another link.exe runs (Godot's builds
            # compile at the same time).  Our own ninja has exited here, so any link.exe belongs to someone else.
            # Wait until none runs, then the memory gate, then check again; repeat if one appeared meanwhile.
            # coordinator 2026-12-02 ~01:20: also wait while a Godot truth stage runs (--wait-godot-truth).
            t_gate, foreign_wait, foreign_seen, godot_wait, godot_seen = time.time(), 0, 0, 0, set()
            def others_busy():
                return ((args.no_foreign_link and memwatch.process_count(["link.exe"])["link.exe"])
                        or (args.wait_godot_truth and memwatch.godot_truth_running()))
            while True:
                while args.no_foreign_link and memwatch.process_count(["link.exe"])["link.exe"]:
                    foreign_seen += 1
                    print("waiting: another link.exe is running", flush=True)
                    time.sleep(30)
                    foreign_wait += 30
                ok = True
                if args.wait_godot_truth:
                    ok, gw, gs = memwatch.wait_while_godot_truth(args.mem_max_wait_s, log=lambda s: print(s, flush=True))
                    godot_wait += gw
                    godot_seen.update(gs)
                m = memwatch.os_memory()
                if ok:
                    ok, waited, m = memwatch.wait_for_memory(need_link, need_commit, args.mem_max_wait_s,
                                                             log=lambda s: print(s, flush=True))
                if not ok or not others_busy():
                    break
            memlog["gate_before_link"] = {"ok": ok, "waited_s": round(time.time() - t_gate), "memory": m,
                                          "need_phys_free_mb": need_link, "need_commit_headroom_mb": need_commit,
                                          "no_foreign_link": bool(args.no_foreign_link),
                                          "waited_for_foreign_link_s": foreign_wait,
                                          "wait_godot_truth": bool(args.wait_godot_truth),
                                          "waited_for_godot_truth_s": godot_wait,
                                          "godot_truth_seen": sorted(godot_seen)}
            if not ok:
                receipt.update(status="NOT_ENOUGH_MEMORY", memory=memlog)
                (tdir / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
                print("not enough free memory before the link:", m)
                return 3
            sampler = memwatch.Sampler(["cl.exe", "link.exe", "ninja.exe"]).start()
        rc, secs = run_logged(build, env, bdir, tdir / "build.log")
        if args.mem_gate:
            memlog["remaining_compile_and_link"] = dict(sampler.stop(), seconds=secs)
            secs = round(secs + secs1, 1)
            receipt["memory"] = memlog
        receipt["build"] = {"command": subprocess.list2cmdline(build), "exit_code": rc, "seconds": secs}
        if rc != 0 and args.mem_gate:
            receipt["build"]["note"] = "link or compile failed; memory during it in receipt.memory (not retried)"
        if rc != 0:
            receipt["status"] = "BUILD_FAILED"
            (tdir / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
            print("build failed, see", tdir / "build.log")
            return 1

    nj = str(vs_cmake_dirs(tc)[1] / "ninja.exe")
    cmds = subprocess.run([nj, "-C", str(bdir), "-t", "commands", "openttd"], env=env, capture_output=True, text=True, errors="replace").stdout
    (tdir / "ninja_commands.txt").write_text(cmds, encoding="utf-8")
    # response files hold the real link inputs and flags; keep the linker's
    rsps = sorted(bdir.rglob("*.rsp"))
    passed = parse_flags_from_commands(cmds)
    for rsp in rsps:
        if "openttd" in rsp.name.lower() or "link" in rsp.name.lower():
            shutil.copyfile(rsp, tdir / ("rsp_" + rsp.name))
    passed["response_files"] = [str(r.relative_to(bdir)) for r in rsps]

    exe, pdb, mapf = bdir / "openttd.exe", bdir / "openttd.pdb", bdir / "openttd.map"
    if not mapf.is_file():
        cands = list(bdir.glob("*.map"))
        mapf = cands[0] if cands else mapf
    artifacts = {}
    for key, p in (("exe", exe), ("pdb", pdb), ("map", mapf)):
        if not p.is_file():
            receipt["flags"].append("NO_ARTIFACT_" + key.upper())
            continue
        dest = tdir / p.name
        if key != "exe":
            shutil.copyfile(p, dest)
        else:
            shutil.copyfile(p, tdir / "openttd.exe")
        artifacts[key] = {"sha256": sha256_file(p), "size_bytes": p.stat().st_size, "truth_copy": str(dest)}
    if exe.is_file():
        for old in adir.iterdir():
            old.unlink()
        shutil.copyfile(exe, adir / "target.exe")
        artifacts["analyst_exe"] = {"path": str(adir / "target.exe"), "sha256": sha256_file(adir / "target.exe")}
        receipt["smoke_run"] = smoke_test(exe, bdir, rdir, env)
        if receipt["smoke_run"]["exit_code"] != 0 or not receipt["smoke_run"]["exit_save_written"]:
            receipt["flags"].append("SMOKE_RUN_FAILED")

    git = lambda *a: subprocess.run(["git", "-C", str(src)] + list(a), env=env, capture_output=True, text=True).stdout.strip()
    receipt.update({
        "source": {"repo": "https://github.com/OpenTTD/OpenTTD", "tag": args.release, "commit": git("rev-parse", "HEAD"),
                   "commit_date": git("log", "-1", "--format=%cI"), "dirty": bool(git("status", "--porcelain"))},
        "toolchain": {k: tc[k] for k in ("msvc_toolset_version", "windows_sdk_version", "cl_banner", "link_banner", "tool_files", "vs_root")},
        "tools": tools,
        "dependencies": {"triplet": TRIPLET, "installed_dir": str(installed), "packages": vcpkg_packages(installed),
                         "baseline": json.loads((src / "vcpkg.json").read_text(encoding="utf-8")).get("builtin-baseline"),
                         "manifest_used": json.loads((manifest_dir / "vcpkg.json").read_text(encoding="utf-8")),
                         "manifest_used_sha256": sha256_file(manifest_dir / "vcpkg.json"),
                         "triplet_overlay": str(overlay) if overlay else None,
                         "triplet_overlay_text": (overlay / (TRIPLET + ".cmake")).read_text(encoding="utf-8") if overlay else None},
        "flags_passed": passed,
        "artifacts": artifacts,
    })
    if memlog:
        receipt["memory"] = memlog
    if args.drop_objects and receipt["flags"] == []:
        freed = 0
        for p in list(bdir.rglob("*.obj")) + list(bdir.rglob("*.pch")):
            freed += p.stat().st_size
            p.unlink()
        receipt["objects_dropped_bytes"] = freed
    receipt["status"] = "SUCCESS" if not receipt["flags"] else "PARTIAL"
    (tdir / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(args.release, cfgdir, receipt["status"], receipt["flags"], "smoke:", receipt.get("smoke_run", {}).get("exit_code"), flush=True)
    return 0 if receipt["status"] == "SUCCESS" else 2


if __name__ == "__main__":
    sys.exit(main())
