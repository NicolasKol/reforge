"""
build_msvc.py - spike builder for the Windows arm: C++ source -> PE executable + PDB + map file.

Who calls it: run_slice.py (stage "build"), or a person:  python build_msvc.py --out <dir>
Reads:  programs/<name>/*.cpp, *.h  (next to this file)
Writes: <out>/toolchain.json
        <out>/layout/<program>/<tu>.layout.txt          compiler's own class layout report
        <out>/builds/<program>/<cell>/                  obj/, <program>.exe, <program>.map,
                                                        truth/<program>.pdb, analyst/<program>.exe,
                                                        build_receipt.json, *.log
        <out>/builds_index.json

The environment for cl.exe and link.exe is built explicitly from the located toolset and SDK (no
vcvars batch file), so the receipt can state it completely.  Nothing is installed or changed on the
machine.  Rough glue by intent; see WIN_ARM_SPIKE.md.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import glob
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILDER_NAME = "builder_msvc_spike"
BUILDER_VERSION = "0.0.1"
PROFILE_ID = "windows-x86_64-pe-msvc-cxx"

# Flags every cell shares.  /Z7 keeps debug information in the objects (no mspdbsrv process, no
# shared compiler PDB); the linker still writes one PDB per executable.  /GS is the compiler default
# and is left on; /guard:cf is not given (the field target is built without it).
BASE_CFLAGS = ["/nologo", "/c", "/std:c++20", "/EHsc", "/GR", "/W3", "/Z7", "/Brepro"]
# The cell closest to the field target: optimised, link-time code generation, unreferenced-function
# removal and identical-code folding on, dynamic C runtime.  Its /O2 is a guess, and the toolset
# here is 14.51 where the field target was linked with 14.44.
PRIMARY_CELL = "O2_gl1_ref1_icf1_md"
BASE_LFLAGS = ["/nologo", "/INCREMENTAL:NO", "/DEBUG:FULL", "/SUBSYSTEM:CONSOLE", "/MACHINE:X64",
               "/Brepro", "/PDBALTPATH:%_PDB%", "/MAPINFO:EXPORTS"]


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def version_key(name: str):
    return tuple(int(x) for x in re.findall(r"\d+", name))


# --------------------------------------------------------------------------- toolchain
def locate_toolchain() -> dict:
    """Find cl/link (x64 host, x64 target), the Windows SDK and the DIA SDK.  Highest version wins;
    REFORGE_MSVC_DIR (a ...\\VC\\Tools\\MSVC\\<ver> directory) overrides the search."""
    override = os.environ.get("REFORGE_MSVC_DIR")
    if override:
        msvc_dirs = [override]
    else:
        msvc_dirs = []
        for pf in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                   os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            msvc_dirs += glob.glob(os.path.join(pf, "Microsoft Visual Studio", "*", "*", "VC", "Tools", "MSVC", "*"))
    msvc_dirs = [d for d in msvc_dirs if os.path.isfile(os.path.join(d, "bin", "Hostx64", "x64", "cl.exe"))]
    if not msvc_dirs:
        raise SystemExit("no MSVC toolset with bin\\Hostx64\\x64\\cl.exe found")
    msvc = Path(max(msvc_dirs, key=lambda d: version_key(os.path.basename(d))))
    vs_root = msvc.parents[3]
    kits = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10"
    sdk_versions = [d.name for d in (kits / "Include").iterdir()
                    if (d / "ucrt").is_dir() and (kits / "Lib" / d.name / "ucrt" / "x64").is_dir()]
    if not sdk_versions:
        raise SystemExit("no Windows SDK with ucrt headers and x64 libraries found under %s" % kits)
    sdk = max(sdk_versions, key=version_key)
    dia = vs_root / "DIA SDK"
    tc = {
        "vs_root": str(vs_root),
        "msvc_dir": str(msvc),
        "msvc_toolset_version": msvc.name,
        "candidates_seen": sorted(msvc_dirs),
        "bin_dir": str(msvc / "bin" / "Hostx64" / "x64"),
        "windows_sdk_root": str(kits),
        "windows_sdk_version": sdk,
        "dia_sdk_dir": str(dia) if dia.is_dir() else None,
        "include": [str(msvc / "include"),
                    str(kits / "Include" / sdk / "ucrt"),
                    str(kits / "Include" / sdk / "um"),
                    str(kits / "Include" / sdk / "shared")],
        "lib": [str(msvc / "lib" / "x64"),
                str(kits / "Lib" / sdk / "ucrt" / "x64"),
                str(kits / "Lib" / sdk / "um" / "x64")],
    }
    return tc


def make_env(tc: dict) -> dict:
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    env = {
        "PATH": os.pathsep.join([tc["bin_dir"], os.path.join(sysroot, "System32"), sysroot]),
        "INCLUDE": os.pathsep.join(tc["include"]),
        "LIB": os.pathsep.join(tc["lib"]),
        "SystemRoot": sysroot,
        "TEMP": os.environ.get("TEMP", sysroot + r"\Temp"),
        "TMP": os.environ.get("TMP", os.environ.get("TEMP", sysroot + r"\Temp")),
        "VSLANG": "1033",   # English tool messages, whatever the UI language is
    }
    if tc.get("dia_sdk_dir"):
        env["INCLUDE"] += os.pathsep + os.path.join(tc["dia_sdk_dir"], "include")
        env["LIB"] += os.pathsep + os.path.join(tc["dia_sdk_dir"], "lib", "amd64")
    return env


def describe_toolchain(tc: dict, env: dict) -> dict:
    bin_dir = Path(tc["bin_dir"])
    out = dict(tc)

    def banner(exe):
        r = subprocess.run([str(bin_dir / exe)], env=env, capture_output=True, text=True, errors="replace")
        lines = [ln.strip() for ln in (r.stderr + "\n" + r.stdout).splitlines() if ln.strip()]
        return lines[0] if lines else ""
    out["cl_banner"] = banner("cl.exe")
    out["link_banner"] = banner("link.exe")
    files = {}
    for name in ("cl.exe", "c1xx.dll", "c2.dll", "link.exe", "mspdbcore.dll", "dumpbin.exe", "undname.exe"):
        p = bin_dir / name
        if p.is_file():
            files[name] = {"sha256": sha256_file(p), "size_bytes": p.stat().st_size}
    if tc.get("dia_sdk_dir"):
        p = Path(tc["dia_sdk_dir"]) / "bin" / "amd64" / "msdia140.dll"
        if p.is_file():
            files["msdia140.dll (DIA SDK, amd64)"] = {"sha256": sha256_file(p), "size_bytes": p.stat().st_size}
    out["tool_files"] = files
    out["environment"] = {k: env[k] for k in ("PATH", "INCLUDE", "LIB", "VSLANG")}
    out["host_os"] = " ".join(subprocess.run(["cmd", "/c", "ver"], capture_output=True, text=True).stdout.split())
    out["python"] = sys.version.split()[0]
    return out


# --------------------------------------------------------------------------- matrix
def matrix_cells() -> list[dict]:
    cells = []
    for crt, opt, gl, ref, icf in itertools.product(("md", "mt"), ("Od", "O2"), (0, 1), (0, 1), (0, 1)):
        cell = "%s_gl%d_ref%d_icf%d_%s" % (opt, gl, ref, icf, crt)
        cells.append({
            "cell": cell, "primary": cell == PRIMARY_CELL,
            "opt": opt, "ltcg": bool(gl), "opt_ref": bool(ref), "opt_icf": bool(icf), "crt": crt,
            "cflags": ["/" + opt, "/MD" if crt == "md" else "/MT"] + (["/GL"] if gl else []),
            "lflags": ["/OPT:REF" if ref else "/OPT:NOREF", "/OPT:ICF" if icf else "/OPT:NOICF"] + (["/LTCG"] if gl else []),
        })
    return cells


def program_dirs() -> list[Path]:
    return sorted(p for p in (HERE.parents[1] / "source" / "cpp").iterdir() if p.is_dir() and list(p.glob("*.cpp")))


def source_identity(pdir: Path) -> dict:
    files = []
    snap = hashlib.sha256()
    for p in sorted(pdir.iterdir()):
        if p.suffix.lower() not in (".cpp", ".h"):
            continue
        digest = sha256_file(p)
        files.append({"path_rel": p.name, "sha256": digest, "size_bytes": p.stat().st_size,
                      "role": "cxx_unit" if p.suffix.lower() == ".cpp" else "header"})
        snap.update(("%s\0%s\n" % (p.name, digest)).encode())
    return {"kind": "synthetic_local_files", "language": "c++",
            "entry_cxx_files": [f["path_rel"] for f in files if f["role"] == "cxx_unit"],
            "files": files, "snapshot_sha256": snap.hexdigest()}


def run(cmd, env, cwd, log_path: Path):
    t0 = time.perf_counter()
    r = subprocess.run(cmd, env=env, cwd=str(cwd), capture_output=True, text=True, errors="replace")
    ms = int((time.perf_counter() - t0) * 1000)
    log_path.write_text(r.stdout + ("\n--- stderr ---\n" + r.stderr if r.stderr.strip() else ""), encoding="utf-8")
    return r.returncode, ms


# --------------------------------------------------------------------------- one cell
def build_cell(pdir: Path, cell: dict, tc: dict, env: dict, out_root: Path, subdir="builds") -> dict:
    name = pdir.name
    cdir = out_root / subdir / name / cell["cell"]
    if cdir.exists():
        shutil.rmtree(cdir)
    (cdir / "obj").mkdir(parents=True)
    (cdir / "truth").mkdir()
    (cdir / "analyst").mkdir()
    cl, link = str(Path(tc["bin_dir"]) / "cl.exe"), str(Path(tc["bin_dir"]) / "link.exe")
    src = source_identity(pdir)
    flags, units, objs = [], [], []
    cflags = BASE_CFLAGS + cell["cflags"]
    for unit in src["entry_cxx_files"]:
        obj = cdir / "obj" / (Path(unit).stem + ".obj")
        cmd = [cl] + cflags + ["/Fo" + str(obj), str(pdir / unit)]
        rc, ms = run(cmd, env, cdir, cdir / ("compile_%s.log" % Path(unit).stem))
        units.append({"source_path_rel": unit, "object_path_rel": "obj/" + obj.name, "exit_code": rc, "duration_ms": ms,
                      "object_sha256": sha256_file(obj) if obj.is_file() else None})
        if rc != 0:
            flags.append("COMPILE_UNIT_FAILED")
        objs.append(str(obj))
    exe, pdb, mapf = cdir / (name + ".exe"), cdir / "truth" / (name + ".pdb"), cdir / (name + ".map")
    lflags = BASE_LFLAGS + cell["lflags"]
    link_cmd = [link] + lflags + ["/OUT:" + str(exe), "/PDB:" + str(pdb), "/MAP:" + str(mapf)] + objs
    link_rc, link_ms = (-1, 0)
    if not flags:
        link_rc, link_ms = run(link_cmd, env, cdir, cdir / "link.log")
        if link_rc != 0:
            flags.append("LINK_FAILED")
    artifacts, smoke = {}, None
    if not flags:
        for key, p in (("exe", exe), ("pdb", pdb), ("map", mapf)):
            if not p.is_file():
                flags.append("NO_ARTIFACT")
                continue
            artifacts[key] = {"path_rel": str(p.relative_to(cdir)).replace("\\", "/"),
                              "sha256": sha256_file(p), "size_bytes": p.stat().st_size}
    if not flags:
        # what an analyst gets: the executable alone, in a directory without its PDB
        analyst = cdir / "analyst" / exe.name
        shutil.copyfile(exe, analyst)
        artifacts["analyst_exe"] = {"path_rel": "analyst/" + exe.name, "sha256": sha256_file(analyst),
                                    "size_bytes": analyst.stat().st_size}
        r = subprocess.run([str(analyst)], capture_output=True, cwd=str(cdir / "analyst"), timeout=60)
        smoke = {"exit_code": r.returncode, "stdout_sha256": hashlib.sha256(r.stdout).hexdigest(),
                 "stdout_bytes": len(r.stdout)}
        if r.returncode != 0:
            flags.append("SMOKE_RUN_FAILED")
    receipt = {
        "builder": {"name": BUILDER_NAME, "version": BUILDER_VERSION, "profile_id": PROFILE_ID},
        "job": {"program": name, **{k: cell[k] for k in ("cell", "opt", "ltcg", "opt_ref", "opt_icf", "crt", "primary")}},
        "source": src,
        "toolchain": {k: tc[k] for k in ("msvc_toolset_version", "windows_sdk_version", "cl_banner", "link_banner", "tool_files")},
        "compile": {"flags": cflags, "command_template": "cl " + " ".join(cflags) + " /Fo<obj> <unit>", "units": units},
        "link": {"flags": lflags, "command": " ".join(["link"] + lflags + ["/OUT:" + exe.name, "/PDB:truth/" + pdb.name,
                                                                         "/MAP:" + mapf.name] + [Path(o).name for o in objs]),
                 "exit_code": link_rc, "duration_ms": link_ms},
        "artifacts": artifacts,
        "smoke_run": smoke,
        "flags": flags,
        "status": "SUCCESS" if not flags else "FAILED",
    }
    (cdir / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    return receipt


def layout_reports(pdir: Path, tc: dict, env: dict, out_root: Path) -> list[dict]:
    """The compiler front end's own class layout report, one per translation unit (syntax check only,
    no object file).  Class layout does not depend on the optimisation flags of the matrix."""
    cl = str(Path(tc["bin_dir"]) / "cl.exe")
    ldir = out_root / "layout" / pdir.name
    ldir.mkdir(parents=True, exist_ok=True)
    out = []
    for unit in sorted(pdir.glob("*.cpp")):
        dest = ldir / (unit.stem + ".layout.txt")
        cmd = [cl, "/nologo", "/Zs", "/std:c++20", "/EHsc", "/GR", "/MT", "/d1reportAllClassLayout", str(unit)]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, errors="replace")
        dest.write_text(r.stdout, encoding="utf-8")
        out.append({"unit": unit.name, "exit_code": r.returncode, "path_rel": str(dest.relative_to(out_root)).replace("\\", "/"),
                    "sha256": sha256_file(dest), "size_bytes": dest.stat().st_size, "flag": "/d1reportAllClassLayout"})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="output root (created)")
    ap.add_argument("--programs", nargs="*", help="program directory names (default: all)")
    ap.add_argument("--cells", nargs="*", help="cell ids (default: all 32)")
    ap.add_argument("--jobs", type=int, default=min(6, os.cpu_count() or 2))
    ap.add_argument("--repro-program", default="t06_fold",
                    help="program whose cells are built a second time to compare hashes ('' to skip)")
    args = ap.parse_args(argv)
    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    if not args.programs and not args.cells and (out_root / "builds").is_dir():
        shutil.rmtree(out_root / "builds")      # a full run starts from nothing, so no stale cell survives
    tc = locate_toolchain()
    env = make_env(tc)
    tc = describe_toolchain(tc, env)
    (out_root / "toolchain.json").write_text(json.dumps(tc, indent=1), encoding="utf-8")
    print("toolset %s | SDK %s" % (tc["msvc_toolset_version"], tc["windows_sdk_version"]))
    print("  " + tc["cl_banner"])
    print("  " + tc["link_banner"])
    progs = [p for p in program_dirs() if not args.programs or p.name in args.programs]
    cells = [c for c in matrix_cells() if not args.cells or c["cell"] in args.cells]
    layouts = {p.name: layout_reports(p, tc, env, out_root) for p in progs}
    jobs = [(p, c) for p in progs for c in cells]
    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        receipts = list(ex.map(lambda pc: build_cell(pc[0], pc[1], tc, env, out_root), jobs))
    failed = [r for r in receipts if r["status"] != "SUCCESS"]
    # behaviour control: every cell of a program must print the same bytes
    stdout_by_prog = {}
    for r in receipts:
        if r["smoke_run"]:
            stdout_by_prog.setdefault(r["job"]["program"], set()).add(r["smoke_run"]["stdout_sha256"])
    # reproducibility control: build one program's cells again and compare hashes
    repro = None
    rp = [p for p in progs if p.name == args.repro_program]
    if rp:
        repro = {"program": rp[0].name, "cells": 0, "exe_identical": 0, "pdb_identical": 0, "map_identical": 0, "different": []}
        first = {r["job"]["cell"]: r for r in receipts if r["job"]["program"] == rp[0].name}
        for c in cells:
            again = build_cell(rp[0], c, tc, env, out_root, subdir="repro_check")
            a, b = first[c["cell"]]["artifacts"], again["artifacts"]
            repro["cells"] += 1
            for key in ("exe", "pdb", "map"):
                same = a.get(key, {}).get("sha256") == b.get(key, {}).get("sha256") and key in a
                repro[key + "_identical"] += int(same)
                if not same:
                    repro["different"].append("%s:%s" % (c["cell"], key))
        shutil.rmtree(out_root / "repro_check", ignore_errors=True)
    index = {
        "builder": {"name": BUILDER_NAME, "version": BUILDER_VERSION, "profile_id": PROFILE_ID},
        "programs": [p.name for p in progs], "cells": cells, "layout_reports": layouts,
        "builds": [{"program": r["job"]["program"], "cell": r["job"]["cell"], "status": r["status"], "flags": r["flags"],
                    "dir": "builds/%s/%s" % (r["job"]["program"], r["job"]["cell"]),
                    "exe_sha256": r["artifacts"].get("exe", {}).get("sha256"),
                    "pdb_sha256": r["artifacts"].get("pdb", {}).get("sha256")} for r in receipts],
        "controls": {
            "builds_total": len(receipts), "builds_failed": len(failed),
            "smoke_stdout_variants_per_program": {k: len(v) for k, v in sorted(stdout_by_prog.items())},
            "rebuild_comparison": repro,
        },
    }
    (out_root / "builds_index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    print("built %d cells (%d failed) in %.1f s" % (len(receipts), len(failed), time.perf_counter() - t0))
    print("smoke-run stdout variants per program:", index["controls"]["smoke_stdout_variants_per_program"])
    if repro:
        print("rebuild of %s: exe identical %d/%d, pdb %d/%d, map %d/%d" % (
            repro["program"], repro["exe_identical"], repro["cells"], repro["pdb_identical"], repro["cells"],
            repro["map_identical"], repro["cells"]))
    for r in failed:
        print("FAILED %s %s %s" % (r["job"]["program"], r["job"]["cell"], r["flags"]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
