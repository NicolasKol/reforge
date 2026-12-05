"""
parity_all.py - Rust pilot step 3: for every pair the tool loop has run (from the run.json files under
lab-corpus\\tool_loop\\runs, read-only), run the Python v2 matcher (profile_py.py, PYTHONHASHSEED=0) and the Rust
matcher, each under tool_loop\\capped_run2.py (same harness, same limits, one at a time), then compare outputs.

Comparison per output file: sha256 equality, and as sets of rows keyed on (a, b, step/route, evidence label, conf)
(pairs.jsonl: a, b, step, pattern, conf, full evidence dict; claims files: the whole parsed row).
No grader, no truth: only the two programs' outputs are read.

    python -X utf8 -B parity_all.py <out root> [--only SUBSTR] [--skip-godot] [--godot-only] [--rust-only]
Writes <out root>\\parity.jsonl (one row per pair) and per pair <out root>\\{py,rs}\\<pair>\\...
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import glob
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from bench.harness.common import judges
from targets.lab import lab_root

RUNS = lab_root() / "tool_loop" / "runs"
CACHE = lab_root() / "tool_loop" / "cache"
PY = judges.python()
CAPPED = judges.REPO / "bench" / "harness" / "common" / "capped_run2.py"
PROFILE = Path(__file__).resolve().parent / "profile_py.py"
RUST = judges.REPO / "toolbox" / "FuncMatch_msvc" / "rs" / "target" / "release" / "funcmatch_msvc.exe"
FILES = ["pairs.jsonl", "claims_pairs_step.jsonl", "claims_pairs_conf.jsonl", "claims_fuzzy_curve.jsonl",
         "claims_pairs_noO_step.jsonl", "claims_fuzzy_alone.jsonl"]
GB = 1024 ** 3


class MEMSTATUS(ctypes.Structure):
    _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def avail_gb():
    m = MEMSTATUS()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / GB


def pairs_from_runs():
    seen = {}
    for p in sorted(glob.glob(str(RUNS / "**" / "run.json"), recursive=True)):
        try:
            j = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:
            continue
        if "old" not in j or "sha_old" not in j:
            continue
        k = (j["old"], j["sha_old"][:12], j["new"], j["sha_new"][:12])
        seen.setdefault(k, []).append(str(Path(p).parent.relative_to(RUNS)))
    out = []
    for (fo, so, fn, sn), where in seen.items():
        po, pn = CACHE / ("%s_%s.pkl" % (fo, so)), CACHE / ("%s_%s.pkl" % (fn, sn))
        out.append({"old": fo, "new": fn, "old_pkl": str(po), "new_pkl": str(pn), "runs": where,
                    "caches_present": po.exists() and pn.exists()})
    return out


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def row_key(fname, r):
    if fname == "pairs.jsonl":
        return json.dumps(r, sort_keys=True)
    return json.dumps(r, sort_keys=True)


def compare(dpy, drs):
    res = {}
    for f in FILES:
        a, b = Path(dpy) / f, Path(drs) / f
        if not a.exists() or not b.exists():
            res[f] = {"missing_py": not a.exists(), "missing_rs": not b.exists()}
            continue
        ra = [json.loads(l) for l in a.read_text(encoding="utf-8").splitlines()]
        rb = [json.loads(l) for l in b.read_text(encoding="utf-8").splitlines()]
        sa, sb = {row_key(f, r) for r in ra}, {row_key(f, r) for r in rb}
        res[f] = {"bytes_equal": sha(a) == sha(b), "rows_py": len(ra), "rows_rs": len(rb),
                  "set_equal": sa == sb, "only_py": len(sa - sb), "only_rs": len(sb - sa)}
    return res


def capped(rundir, cmd, hard_gb, env):
    rundir.mkdir(parents=True, exist_ok=True)
    full = [str(PY), "-X", "utf8", "-B", str(CAPPED), str(rundir), "--soft-gb", str(hard_gb - 2), "--hard-gb",
            str(hard_gb), "--min-avail-gb", "0.5", "--min-commit-gb", "6", "--"] + cmd
    t0 = time.time()
    p = subprocess.run(full, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    wall = time.time() - t0
    rec = json.loads((rundir / "capped_run.json").read_text(encoding="utf-8"))
    return {"rc": p.returncode, "child_exit": rec.get("exit_code"), "wall_s_outer": round(wall, 2),
            "wall_s": rec.get("wall_seconds"), "peak_job_gb": rec.get("peak_job_memory_gb"),
            "peak_pagefile_gb_proc": rec.get("peak_pagefile_gb_largest_process"),
            "peak_ws_gb_proc": rec.get("peak_working_set_gb_largest_process"), "stop_reason": rec.get("stop_reason"),
            "pauses": len(rec.get("pauses", [])), "hard_paging_minutes": rec.get("hard_paging_minutes")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_root")
    ap.add_argument("--only", default="")
    ap.add_argument("--skip-godot", action="store_true")
    ap.add_argument("--godot-only", action="store_true")
    ap.add_argument("--rust-only", action="store_true", help="reuse existing Python outputs")
    ap.add_argument("--py-ref", default="", help="compare Rust against this existing Python output dir instead")
    ap.add_argument("--py-root", default="", help="reuse Python outputs and run records of an earlier parity root")
    ap.add_argument("--hard-gb", type=float, default=8.0)
    ap.add_argument("--need-gb", type=float, default=6.0, help="free memory required before each run")
    a = ap.parse_args()
    root = Path(a.out_root)
    root.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONHASHSEED="0")
    todo = pairs_from_runs()
    for t in todo:
        godot = t["old"].startswith("4.7.")
        if (a.skip_godot and godot) or (a.godot_only and not godot) or (a.only and a.only not in t["old"] + "__" + t["new"]):
            continue
        name = "%s__%s" % (t["old"], t["new"])
        row = dict(t, pair=name, time=time.strftime("%Y-%m-%dT%H:%M:%S"))
        if not t["caches_present"]:
            row["skipped"] = "cache missing"
            print(json.dumps(row), flush=True)
            with open(root / "parity.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            continue
        dpy, drs = root / "py" / name, root / "rs" / name
        if a.py_root:
            dpy = Path(a.py_root) / "py" / name
            row["py_root"] = a.py_root
            for l in open(Path(a.py_root) / "parity.jsonl", encoding="utf-8"):
                old = json.loads(l)
                if old.get("pair") == name and "py_run" in old:
                    row["py_run"] = old["py_run"]
        for which in (["rs"] if (a.rust_only or a.py_ref or a.py_root) else ["py", "rs"]):
            while avail_gb() < a.need_gb:
                print("waiting for memory: %.1f GB free" % avail_gb(), flush=True)
                time.sleep(30)
            row["avail_gb_before_" + which] = round(avail_gb(), 2)
            if which == "py":
                cmd = [str(PY), "-X", "utf8", "-B", str(PROFILE), t["old_pkl"], t["new_pkl"], str(dpy)]
                row["py_run"] = capped(root / "capped" / ("py_" + name), cmd, a.hard_gb, env)
            else:
                cmd = [str(RUST), t["old_pkl"], t["new_pkl"], str(drs)]
                row["rs_run"] = capped(root / "capped" / ("rs_" + name), cmd, a.hard_gb, env)
        row["parity"] = compare(a.py_ref or dpy, drs)
        row["all_bytes_equal"] = all(v.get("bytes_equal") for v in row["parity"].values())
        row["all_sets_equal"] = all(v.get("set_equal") for v in row["parity"].values())
        print(json.dumps({k: row.get(k) for k in ("pair", "all_bytes_equal", "all_sets_equal")} |
                         {"py_wall": (row.get("py_run") or {}).get("wall_s"), "rs_wall": row["rs_run"].get("wall_s"),
                          "py_peak": (row.get("py_run") or {}).get("peak_job_gb"), "rs_peak": row["rs_run"].get("peak_job_gb")}),
              flush=True)
        with open(root / "parity.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()
