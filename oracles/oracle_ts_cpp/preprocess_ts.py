"""
preprocess_ts.py - stage 2b, streaming: per TU  /P -> .i -> tree-sitter-cpp -> facts + origin map -> delete .i

    python preprocess_ts.py --release 15.3 --config P [--jobs 4] [--only N]
    python preprocess_ts.py --project godot --release 4.7.2 --config P_editor [--sample N --seed S]

Since align-msvc-v0.3.0 the build layout comes from oracle_ts_cpp.project (OpenTTD unchanged; Godot added).
Each record also carries the working directory /P ran in ("cwd"), which the join needs to resolve relative
#line paths (Godot compiles without /FC).

Writes (scratch, C:):  <SCRATCH>/<rel>_<cfg>/tu/<stem>.json.gz   one record per TU (facts, functions, origin map)
                       <SCRATCH>/<rel>_<cfg>/preprocess_receipt.json
The .i file exists only while its TU is processed.  build_ts_outputs.py turns the per-TU records into
oracle_ts_report.json / oracle_ts_functions.json / extraction_recipes.json (as written, and per deviation).

The origin map is join_dwarf_ts.core.origin_map.build_origin_map, imported unchanged, run with no excluded
prefixes (exclusion and path normalisation are applied in the join, see common.py), and stored run-length
encoded: [i_line_start, i_line_end_inclusive, path_index, original_line_at_start].
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import subprocess
import sys
import time
from multiprocessing import Pool
from pathlib import Path

from oracle_ts_cpp.common import SCRATCH, sha256_bytes, sha256_file
from oracle_ts_cpp.msvc_env import long_path
from oracle_ts_cpp.tu_list import tu_stem

from join_dwarf_ts.core.origin_map import build_origin_map  # noqa: E402  (unchanged)


def origin_segments(text: str, tu_path: str):
    om = build_origin_map(text, tu_path, excluded_prefixes=())
    paths, pidx, segs = [], {}, []
    cur = None
    for i, o in enumerate(om.forward):
        if o is None:
            cur = None
            continue
        p, ln = o
        k = pidx.get(p)
        if k is None:
            k = pidx[p] = len(paths)
            paths.append(p)
        if cur is not None and cur[2] == k and cur[1] == i - 1 and cur[3] + (i - cur[0]) == ln:
            cur[1] = i
        else:
            cur = [i, i, k, ln]
            segs.append(cur)
    return {"origin_available": om.origin_available, "n_total_lines": om.n_total_lines, "paths": paths, "segments": segs}


def peak_ws_mb():
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                    ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = wintypes.HANDLE
    gpmi = ctypes.WinDLL("psapi").GetProcessMemoryInfo
    gpmi.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    gpmi(k.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return round(pmc.PeakWorkingSetSize / 1e6)


def work(arg):
    t, env, idir, odir, cmd, cwd = arg
    from oracle_ts_cpp.ts_cpp import parse_and_index, parser_version
    stem = tu_stem(t)
    outp = Path(odir) / (stem + ".json.gz")
    if outp.is_file():
        return {"stem": stem, "skipped": "done"}
    ip = Path(idir) / (stem + ".i")
    tu_path = stem + ".i"
    t0 = time.perf_counter()
    p = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, errors="replace")
    t_pp = time.perf_counter() - t0
    rec = {"stem": stem, "tu_path": tu_path, "object": t["object"], "source": t["source"], "cwd": cwd,
           "p_exit_code": p.returncode, "p_output_tail": (p.stdout + p.stderr).strip()[-1500:], "seconds_preprocess": round(t_pp, 2)}
    if p.returncode != 0 or not ip.is_file():
        rec["status"] = "PREPROCESS_FAILED"
    else:
        src = ip.read_bytes()
        rec["i_bytes"] = len(src)
        rec["tu_hash"] = sha256_bytes(src)
        t1 = time.perf_counter()
        tu, funcs = parse_and_index(src, tu_path)
        rec["seconds_parse_index"] = round(time.perf_counter() - t1, 2)
        rec["parser"] = parser_version()
        rec.update(tu)
        rec["functions"] = funcs
        rec["origin"] = origin_segments(src.decode("utf-8", errors="replace"), tu_path)
        rec["status"] = "OK"
        del src
    ip.unlink(missing_ok=True)
    tmp = outp.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(rec, f, separators=(",", ":"))
    os.replace(tmp, outp)
    return {"stem": stem, "status": rec["status"], "i_bytes": rec.get("i_bytes"), "n_functions": len(rec.get("functions", [])),
            "n_errors": len(rec.get("parse_errors", [])), "pp": rec["seconds_preprocess"], "parse": rec.get("seconds_parse_index"),
            "record_bytes": outp.stat().st_size, "worker_peak_ws_mb": peak_ws_mb()}


def main(argv=None):
    from oracle_ts_cpp.project import get
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="openttd")
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", type=int, default=0, help="first N TUs only (trial)")
    ap.add_argument("--sample", type=int, default=0, help="N TUs drawn at random (seed) - for estimates")
    ap.add_argument("--seed", type=int, default=20261204)
    ap.add_argument("--work-root", default=None)
    a = ap.parse_args(argv)
    P = get(a.project)
    tdir = P.truth_dir(a.release, a.config)
    work_root = Path(a.work_root) if a.work_root else (SCRATCH / ("%s_%s" % (a.release, a.config)) if a.project == "openttd"
                                                       else SCRATCH / ("%s_%s_%s" % (a.project, a.release, a.config)))
    idir, odir = work_root / "i_tmp", work_root / "tu"
    idir.mkdir(parents=True, exist_ok=True)
    odir.mkdir(parents=True, exist_ok=True)
    env, envinfo = P.env(a.release, a.config)
    if not all(v["equals_build_receipt"] for v in envinfo["tool_hash_check"].values()):
        raise SystemExit("toolset differs from the build receipt: %s" % envinfo["tool_hash_check"])
    tus, unmatched = P.load_tus(a.release, a.config)
    n_all = len(tus)
    if a.only:
        tus = tus[:a.only]
    if a.sample:
        import random
        tus = sorted(random.Random(a.seed).sample(tus, min(a.sample, len(tus))), key=lambda t: t["object_rel"])
    bexe, bpdb = P.built_exe_pdb(a.release, a.config)
    pairs = {P.exe_name: (tdir / P.exe_name, bexe), P.pdb_name: (tdir / P.pdb_name, bpdb)}
    guard = {}
    for name, (tp, bp) in pairs.items():
        guard[name] = {"truth_before": sha256_file(tp), "build_before": sha256_file(bp)}
    cwd0 = P.cwd(a.release, a.config, idir)
    t0 = time.time()
    results = []
    with Pool(a.jobs) as pool:
        for r in pool.imap_unordered(work, [(t, env, str(idir), str(odir), P.p_command(t, idir / (tu_stem(t) + ".i")), cwd0)
                                            for t in tus]):
            results.append(r)
    for name, (tp, bp) in pairs.items():
        guard[name]["truth_after"] = sha256_file(tp)
        guard[name]["build_after"] = sha256_file(bp)
        guard[name]["unchanged"] = len({guard[name][k] for k in ("truth_before", "build_before", "truth_after", "build_after")}) == 1
    cl = tus[0]["command"].split()[0] if tus else None
    rec = {"project": a.project, "release": a.release, "config": a.config, "n_tus": len(tus), "n_tus_in_build": n_all,
           "sample": {"n": a.sample, "seed": a.seed} if a.sample else None, "unmatched_project_compilands": unmatched,
           "cl_as_recorded": cl, "cl_long_path": long_path(cl) if cl and a.project == "openttd" else envinfo.get("bin_dir"),
           "environment": envinfo, "cwd": cwd0,
           "p_flags_rule": "tu_list.py / project.py docstrings", "seconds": round(time.time() - t0, 1), "hash_guard": guard,
           "results": sorted(results, key=lambda r: r["stem"])}
    (work_root / ("preprocess_receipt.json" if not a.sample else "preprocess_receipt_sample.json")).write_text(
        json.dumps(rec, indent=1), encoding="utf-8")
    bad = [r for r in results if r.get("status") not in ("OK", None)]
    print(json.dumps({"tus": len(tus), "failed": len(bad), "seconds": rec["seconds"], "hash_guard_unchanged":
                      all(g["unchanged"] for g in guard.values())}))


if __name__ == "__main__":
    main()
