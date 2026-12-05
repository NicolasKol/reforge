"""
stage4_ghidra_pe.py - stage 4 (Ghidra decompile) on an MSVC/PE build: the existing ExportDecompJsonl.java and the
existing analyzer_ghidra_decompile, with the PE adaptations of the Windows spike (ghidra_pe_trial.py).

    python -m bench.harness.align.stage4_ghidra_pe --gzf <program.gzf> --pre-list <functions.jsonl>
           --exe <analyst target.exe> --truth-exe <truth exe> --work <dir> [--heap-gb 3 --mem-gb 4]

What it runs:
  1. one container of the pinned image (never pulls): analyzeHeadless imports the packed Ghidra program of the
     exact analyst executable WITHOUT re-analysing it (-noanalysis) and runs ExportDecompJsonl.java (unchanged).
     The packed program is the diff-tools analysis of the same exe (Ghidra 12.0.3, PDB analyzers disabled),
     reused at the coordinator's request; the exe sha256 recorded by that run must equal the analyst exe's.
  2. analyzer_ghidra_decompile.runner on the raw export, unchanged except for its ELF check (in memory: MZ
     check, as in the spike), writing report.json / functions.jsonl / variables.jsonl / cfg.jsonl / calls.jsonl.
  3. tags (additional file inventory_route.jsonl): Ghidra's own analysis found the function (its pre-export
     list) or the BinExport export promoted it afterwards ("UndefinedFunction_", ~2.8k on OpenTTD).
A host memory guard kills the container when free physical memory drops below --stop-free-gb.
"""
from __future__ import annotations

import argparse
import collections
import ctypes
import hashlib
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "adapters" / "ghidra_decompile" / "ghidra_scripts" / "ExportDecompJsonl.java"
IMAGE = "reforge-tooleval/ghidra:12.0.3"
CONTAINER = "reforge-stage4-pe"


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def mem():
    class M(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("tp", ctypes.c_ulonglong),
                    ("ap", ctypes.c_ulonglong), ("tf", ctypes.c_ulonglong), ("af", ctypes.c_ulonglong),
                    ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]
    m = M()
    m.dwLength = ctypes.sizeof(M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ap / 1e9, m.af / 1e9


def docker(*a, **kw):
    return subprocess.run(["docker", *a], capture_output=True, text=True, **kw)


def export(work: Path, heap_gb: int, mem_gb: int, stop_free_gb: float):
    if docker("image", "inspect", IMAGE).returncode != 0:
        raise SystemExit("image %s is not present locally; this script does not pull" % IMAGE)
    docker("rm", "-f", CONTAINER)
    sh = ("set -e; sed -i 's/^MAXMEM=2G$/MAXMEM=%dG/' /ghidra/support/analyzeHeadless; "
          "grep -q '^MAXMEM=%dG$' /ghidra/support/analyzeHeadless; mkdir -p /tmp/proj; "
          "/ghidra/support/analyzeHeadless /tmp/proj s4 -import /w/program.gzf -noanalysis "
          "-scriptPath /w/scripts -postScript ExportDecompJsonl.java /w/raw.jsonl -deleteProject "
          "> /w/headless.log 2>&1" % (heap_gb, heap_gb))
    t0 = time.time()
    p = subprocess.Popen(["docker", "run", "--rm", "--name", CONTAINER, "--memory", "%dg" % mem_gb,
                          "-v", "%s:/w" % work, IMAGE, "bash", "-c", sh])
    guard = {"free_gb_min": 99.0, "commit_free_gb_min": 99.0, "killed_for_memory": None, "container_peak_mb": 0}

    def watch():
        while p.poll() is None:
            f, c = mem()
            guard["free_gb_min"] = round(min(guard["free_gb_min"], f), 2)
            guard["commit_free_gb_min"] = round(min(guard["commit_free_gb_min"], c), 2)
            s = docker("stats", "--no-stream", "--format", "{{.MemUsage}}", CONTAINER).stdout.strip()
            if s:
                v = s.split("/")[0].strip()
                mb = float(v[:-3]) * (1024 if v.endswith("GiB") else 1) if v.endswith(("GiB", "MiB")) else 0
                guard["container_peak_mb"] = max(guard["container_peak_mb"], round(mb))
            if f < stop_free_gb:
                guard["killed_for_memory"] = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "free_gb": round(f, 2)}
                docker("kill", CONTAINER)
                return
            time.sleep(10)
    th = threading.Thread(target=watch, daemon=True)
    th.start()
    rc = p.wait()
    th.join(timeout=15)
    return {"returncode": rc, "seconds": round(time.time() - t0, 1), "image": IMAGE,
            "image_id": docker("image", "inspect", "-f", "{{.Id}}", IMAGE).stdout.strip(),
            "heap_gb": heap_gb, "mem_cap_gb": mem_gb, "stop_free_gb": stop_free_gb, **guard}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--gzf", required=True)
    ap.add_argument("--pre-list", required=True, help="Ghidra's function list before the BinExport export")
    ap.add_argument("--diff-input-sha", required=True, help="input.sha256 of the diff-tools run that made the gzf")
    ap.add_argument("--exe", required=True)
    ap.add_argument("--truth-exe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--heap-gb", type=int, default=3)
    ap.add_argument("--mem-gb", type=int, default=4)
    ap.add_argument("--stop-free-gb", type=float, default=2.5)
    ap.add_argument("--skip-export", action="store_true")
    a = ap.parse_args(argv)
    work = Path(a.work)
    (work / "scripts").mkdir(parents=True, exist_ok=True)
    exe_sha, truth_sha = sha256_file(a.exe), sha256_file(a.truth_exe)
    diff_sha = Path(a.diff_input_sha).read_text().split()[0]
    if not (exe_sha == truth_sha == diff_sha):
        raise SystemExit("executables differ: analyst %s truth %s diff-tools input %s" % (exe_sha, truth_sha, diff_sha))
    rec = {"analyst_exe": a.exe, "exe_sha256": exe_sha, "truth_exe_sha256_equal": True, "diff_tools_input_sha256_equal": True,
           "gzf": a.gzf, "gzf_sha256": sha256_file(a.gzf), "export_script_sha256": sha256_file(SCRIPT)}
    if not a.skip_export:
        shutil.copyfile(a.gzf, work / "program.gzf")
        shutil.copyfile(SCRIPT, work / "scripts" / SCRIPT.name)
        f, c = mem()
        rec["memory_at_start_gb"] = {"phys_free": round(f, 2), "commit_free": round(c, 2)}
        rec["export"] = export(work, a.heap_gb, a.mem_gb, a.stop_free_gb)
        (work / "program.gzf").unlink(missing_ok=True)
        if rec["export"]["returncode"] != 0:
            (work / "stage4_receipt.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
            raise SystemExit("export failed: %s" % rec["export"])
    raw = work / "raw.jsonl"
    rec["raw_jsonl_sha256"] = sha256_file(raw)

    # ---- analyzer, unchanged apart from the ELF check (the spike's adaptation)
    import analyzer_ghidra_decompile.runner as arun

    def validate_pe(path):
        with open(path, "rb") as f:
            head = f.read(2)
        return (head == b"MZ", "EM_X86_64" if head == b"MZ" else None, None if head == b"MZ" else "not MZ")
    real = arun.validate_elf
    arun.validate_elf = validate_pe
    try:
        rep, funcs, gvars, gcfg, gcalls = arun.run_ghidra_decompile(a.exe, output_dir=work / "ghidra", raw_jsonl_path=str(raw))
    finally:
        arun.validate_elf = real
    # ---- inventory route tag
    pre = {json.loads(x)["rva"] for x in open(a.pre_list, encoding="utf-8") if x.strip()}
    base = int(getattr(rep, "image_base", 0) or 0, 16) if isinstance(getattr(rep, "image_base", 0), str) else int(getattr(rep, "image_base", 0) or 0)
    routes = collections.Counter()
    with open(work / "ghidra" / "inventory_route.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for g in funcs:
            d = g.model_dump(mode="json")
            entry = int(d["entry_va"], 16) if isinstance(d.get("entry_va"), str) else int(d.get("entry_va") or 0)
            route = "ghidra_analysis" if entry - base in pre else "binexport_promoted"
            routes[route] += 1
            f.write(json.dumps({"function_id": d.get("function_id"), "entry_va": d.get("entry_va"), "inventory_route": route}) + "\n")
    rec["analyzer"] = {"verdict": str(getattr(rep, "binary_verdict", getattr(rep, "verdict", None))),
                       "reasons": [str(x) for x in getattr(rep, "reasons", [])], "functions": len(funcs),
                       "function_verdicts": dict(collections.Counter(str(g.verdict) for g in funcs)),
                       "inventory_route": dict(routes), "image_base": getattr(rep, "image_base", None),
                       "adaptation": "validate_elf replaced in memory by an MZ check reporting EM_X86_64 (ghidra_pe_trial.py)"}
    (work / "stage4_receipt.json").write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    print(json.dumps(rec, indent=1, default=str))


if __name__ == "__main__":
    main()
