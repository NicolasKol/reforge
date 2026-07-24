#!/usr/bin/env python3
"""
d1_run.py — orchestrate the D1 Ghidra determinism check (reviewer R2.5).

Runs the Reforge pipeline's Ghidra decompilation stage TWICE over all stripped
binaries, replicating the pipeline's exact invocation (see
workers/analyzer_ghidra_decompile/runner.py::_invoke_ghidra_headless):

    /ghidra/support/analyzeHeadless /ghidra/projects <proj> \
        -import <binary> -scriptPath /files/ghidra/scripts \
        -postScript ExportDecompJsonl.java <out.jsonl> -deleteProject

Environment: standalone container from blacktop/ghidra:12.0.3 (the exact
Ghidra/Java versions recorded in the original pipeline reports: Ghidra 12.0.3,
Java 21.0.10), with docker/local-files mounted at /files like the compose
ghidra-worker service. No -max-cpu or other flags are added, deliberately:
the measurement should characterize the pipeline stage as it actually ran.

Phases (idempotent; already-existing outputs are skipped):
    python d1_run.py run      # pass A over all binaries, then pass B
    python d1_run.py merge    # merged_a.jsonl / merged_b.jsonl with test_case/opt keys
    python d1_run.py status   # progress overview

After merge, compare with the analysis script (needs pandas):
    python d1_ghidra_determinism.py compare \
        --run-a out/merged_a.jsonl --run-b out/merged_b.jsonl \
        --field c_raw --key-fields test_case,opt,entry_va --normalize
"""
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(r"E:\MOVING_BOX\Documents\UNI\Thesis\Source\reforge")
LOCAL_FILES = REPO / "docker" / "local-files"
SYNTHETIC = LOCAL_FILES / "artifacts" / "synthetic"
D1_DIR = LOCAL_FILES / "artifacts" / "d1"          # container: /files/artifacts/d1
OUT_DIR = Path(__file__).parent / "out"            # merged files + logs on host

CONTAINER = "reforge-d1-ghidra"
IMAGE = "blacktop/ghidra:12.0.3"
OPTS = ["O0", "O1", "O2", "O3"]
ANALYSIS_TIMEOUT = 600  # seconds, same as Profile.analysis_timeout


def binaries():
    """Yield (test_case, opt, host_path, container_path) for all stripped binaries."""
    for case_dir in sorted(SYNTHETIC.iterdir()):
        if not case_dir.is_dir():
            continue
        case = case_dir.name
        for opt in OPTS:
            b = case_dir / opt / "stripped" / "bin" / case
            if b.is_file():
                yield case, opt, b, f"/files/artifacts/synthetic/{case}/{opt}/stripped/bin/{case}"


def ensure_container():
    """Start the pinned Ghidra container if not already running."""
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER],
                       capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip() == "true":
        return
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    subprocess.run([
        "docker", "run", "-d", "--name", CONTAINER,
        "-v", f"{LOCAL_FILES}:/files",
        IMAGE, "sleep", "infinity",
    ], check=True)
    subprocess.run(["docker", "exec", CONTAINER, "mkdir", "-p", "/ghidra/projects"], check=True)
    # record exact versions for the paper's methods sentence
    v = subprocess.run(["docker", "exec", CONTAINER, "cat", "/ghidra/Ghidra/application.properties"],
                       capture_output=True, text=True)
    (OUT_DIR / "container_versions.txt").write_text(v.stdout, encoding="utf-8")


def decompile(case, opt, container_bin, run_id):
    """One analyzeHeadless invocation, pipeline-identical. Returns (ok, seconds)."""
    out_container = f"/files/artifacts/d1/run_{run_id}/{case}__{opt}.decomp.jsonl"
    out_host = D1_DIR / f"run_{run_id}" / f"{case}__{opt}.decomp.jsonl"
    if out_host.exists() and out_host.stat().st_size > 0:
        return True, 0.0  # idempotent skip
    proj = f"d1_{case}_{opt}_{run_id}"
    cmd = ["docker", "exec", CONTAINER,
           "/ghidra/support/analyzeHeadless",
           "/ghidra/projects", proj,
           "-import", container_bin,
           "-scriptPath", "/files/ghidra/scripts",
           "-postScript", "ExportDecompJsonl.java", out_container,
           "-deleteProject"]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=ANALYSIS_TIMEOUT)
    dt = time.time() - t0
    ok = out_host.exists() and out_host.stat().st_size > 0
    if not ok:
        log = OUT_DIR / f"fail_{case}_{opt}_{run_id}.log"
        log.write_text(f"exit={r.returncode}\n--- stdout ---\n{r.stdout}\n--- stderr ---\n{r.stderr}",
                       encoding="utf-8")
    return ok, dt


def cmd_run():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ensure_container()
    bins = list(binaries())
    print(f"{len(bins)} stripped binaries (expected 60)")
    for run_id in ("a", "b"):
        (D1_DIR / f"run_{run_id}").mkdir(parents=True, exist_ok=True)
        print(f"=== pass {run_id.upper()} ===", flush=True)
        for i, (case, opt, _h, cbin) in enumerate(bins, 1):
            ok, dt = decompile(case, opt, cbin, run_id)
            tag = "ok" if ok else "FAIL"
            skip = " (cached)" if ok and dt == 0.0 else f" {dt:.0f}s"
            print(f"[{run_id}:{i:02d}/{len(bins)}] {case}/{opt}: {tag}{skip}", flush=True)
    print("run phase complete")


def cmd_merge():
    """Concatenate per-binary JSONL into one file per run, adding test_case/opt.

    Function records only; the per-binary summary trailers are collected
    separately into summaries_<run>.jsonl (they carry ghidra/java versions).
    """
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for run_id in ("a", "b"):
        src = D1_DIR / f"run_{run_id}"
        files = sorted(src.glob("*.decomp.jsonl"))
        n_fn = 0
        with open(OUT_DIR / f"merged_{run_id}.jsonl", "w", encoding="utf-8") as w, \
             open(OUT_DIR / f"summaries_{run_id}.jsonl", "w", encoding="utf-8") as s:
            for f in files:
                case, opt = f.stem.replace(".decomp", "").split("__")
                for line in f.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    rec["test_case"], rec["opt"] = case, opt
                    if rec.get("_type") == "function":
                        w.write(json.dumps(rec) + "\n")
                        n_fn += 1
                    else:
                        s.write(json.dumps(rec) + "\n")
        print(f"run_{run_id}: {len(files)} files, {n_fn} function records -> merged_{run_id}.jsonl")


def cmd_status():
    bins = list(binaries())
    for run_id in ("a", "b"):
        done = len(list((D1_DIR / f"run_{run_id}").glob("*.decomp.jsonl"))) if (D1_DIR / f"run_{run_id}").exists() else 0
        print(f"run_{run_id}: {done}/{len(bins)}")
    fails = list(OUT_DIR.glob("fail_*.log"))
    if fails:
        print(f"failures logged: {[f.name for f in fails]}")


if __name__ == "__main__":
    {"run": cmd_run, "merge": cmd_merge, "status": cmd_status}.get(
        sys.argv[1] if len(sys.argv) > 1 else "status", cmd_status)()
