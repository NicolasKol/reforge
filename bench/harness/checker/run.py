"""Run the checker over a pair set, then the native cross-checks.

python run.py <data> <set> [--workers 2] [--fuzz 50] [--limit N] [--first <ids file>] [--budget-time S]

--first: pair ids listed in that file (one per line, e.g. from sample.py) run before all others.

For every spec line in <data>/pairs/<set>.jsonl (skipped specs are recorded as such):
  1. checker.py in its own process (hard wall limit = budget + 20 s [+ --hard-extra]; killed -> GAVE_UP(budget:hard-kill));
  2. REFUTED  -> witness replayed natively (replay.replay_witness);
     PROVED / BOUNDED -> native random testing (replay.fuzz, fixed seed);
  3. record written to <data>/runs/<set>/records/<sha1(pair_id)>.json (existing records are kept:
     the run is resumable).
Worker throttle: if <data>/throttle exists, its integer content caps the number of concurrently
running pairs (set by the host-side memory guard throttle.ps1).
"""
import argparse
import hashlib
import os
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from funcprove_x64 import replay

HERE = Path(__file__).resolve().parent
CHECKER = "checker.py"      # --checker: e.g. checker_pe.py for the OpenTTD (PE) pairs
TOOL = HERE.parents[2] / "toolbox" / "FuncProve_x64"      # the checker package; measure_v03.py is a launcher next to this file


def checker_command(name):
    """How to start a checker: a module of funcprove_x64, or a launcher script in this folder."""
    if (TOOL / "funcprove_x64" / name).is_file():
        return [sys.executable, "-m", "funcprove_x64." + name[:-3]]
    return [sys.executable, str(HERE / name)]


CHILD_ENV = dict(os.environ, PYTHONPATH=os.pathsep.join([str(TOOL)] + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]))
CROSSCHECK = True           # --no-crosscheck: native replay / fuzzing need ELF binaries
HARD_EXTRA = 0              # --hard-extra (2026-12-02, Godot): seconds added to the hard wall limit; 0 = as before


def rid(pid):
    return hashlib.sha1(pid.encode()).hexdigest()[:16]


def throttle(data, default):
    f = Path(data) / "throttle"
    try:
        return max(0, int(f.read_text().strip()))
    except Exception:
        return default


RUNNING = [0]    # pairs running in this runner (for the concurrency fields of each record)


def run_one(spec, outdir, fuzz_n, so, conc_start=None):
    recp = outdir / "records" / (rid(spec["pair_id"]) + ".json")
    if recp.exists():
        return
    if "skip" in spec:
        recp.write_text(json.dumps({"pair_id": spec["pair_id"], "family": spec["family"], "test": spec["test"],
                                    "verdict": "SKIPPED", "reason": spec["skip"], "levels": spec.get("levels"),
                                    "variant": spec.get("meta")}, indent=1))
        return
    sp = outdir / "specs" / (rid(spec["pair_id"]) + ".json")
    sp.write_text(json.dumps(spec))
    tmp = outdir / "tmp" / (rid(spec["pair_id"]) + ".json")
    load_start = os.getloadavg()[0]      # 1-minute load of the Docker VM (all containers)
    t0 = time.time()
    try:
        r = subprocess.run(checker_command(CHECKER) + [str(sp), str(tmp)], capture_output=True, text=True,
                           timeout=spec["budget"]["time_s"] + 20 + HARD_EXTRA, cwd=str(HERE), env=CHILD_ENV)
        if tmp.exists():
            rec = json.loads(tmp.read_text())
        else:
            rec = {"pair_id": spec["pair_id"], "verdict": "GAVE_UP",
                   "reason": f"checker-crash rc={r.returncode}: {r.stderr[-400:]}"}
    except subprocess.TimeoutExpired:
        rec = {"pair_id": spec["pair_id"], "verdict": "GAVE_UP", "reason": "budget:hard-kill"}
    rec["wall_s"] = round(time.time() - t0, 2)
    if HARD_EXTRA:
        rec["hard_extra_s"] = HARD_EXTRA
    rec["concurrency"] = {"start": conc_start, "end": RUNNING[0], "vm_load1_start": round(load_start, 2),
                          "vm_load1_end": round(os.getloadavg()[0], 2)}
    for k in ("family", "test", "truth", "levels", "variant", "partner", "tce_identical_image", "same_function_bytes"):
        if k in spec:
            rec[k] = spec[k]
    rec["key"] = "|".join(spec["pair_id"].split("|")[1:6])
    for k in ("route_info",):
        if k in spec:
            rec[k] = spec[k]
    try:
        if not CROSSCHECK:
            pass
        elif rec["verdict"] == "REFUTED":
            rec["replay"] = replay.replay_witness(spec, rec, so)
        elif rec["verdict"] in ("PROVED", "BOUNDED") and fuzz_n:
            rec["fuzz"] = replay.fuzz(spec, rec, n=fuzz_n, seed=1, so=so)
    except Exception as e:  # noqa
        rec["crosscheck_error"] = f"{type(e).__name__}: {e}"
    recp.write_text(json.dumps(rec, indent=1, default=str))
    if tmp.exists():
        tmp.unlink()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("set")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--fuzz", type=int, default=50)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--first", default="")
    ap.add_argument("--checker", default="checker.py")
    ap.add_argument("--no-crosscheck", action="store_true")
    ap.add_argument("--budget-time", type=int, default=0, help="override the wall-clock budget per pair (s); recorded in each record")
    ap.add_argument("--budget-mem", type=int, default=0, help="override the memory budget per pair (MB); recorded in each record")
    ap.add_argument("--hard-extra", type=int, default=0, help="seconds added to the hard wall limit (budget + 20 s), e.g. for loading large binaries with a checker whose clock starts after loading; recorded in each record when non-zero")
    a = ap.parse_args()
    global CHECKER, CROSSCHECK, HARD_EXTRA
    CHECKER, CROSSCHECK, HARD_EXTRA = a.checker, not a.no_crosscheck, a.hard_extra
    data = Path(a.data)
    outdir = data / "runs" / a.set
    for d in ("records", "specs", "tmp"):
        (outdir / d).mkdir(parents=True, exist_ok=True)
    specs = [json.loads(l) for l in open(data / "pairs" / f"{a.set}.jsonl")]
    if a.limit:
        specs = specs[: a.limit]
    if a.budget_time:
        for s_ in specs:
            if "budget" in s_:
                s_["budget"] = dict(s_["budget"], time_s=a.budget_time)
    if a.budget_mem:
        for s_ in specs:
            if "budget" in s_:
                s_["budget"] = dict(s_["budget"], mem_mb=a.budget_mem)
    so = replay.harness() if CROSSCHECK else None
    todo = [s for s in specs if not (outdir / "records" / (rid(s["pair_id"]) + ".json")).exists()]
    if a.first:
        first = {l.strip() for l in open(a.first) if l.strip()}
        todo = [s for s in todo if s["pair_id"] in first] + [s for s in todo if s["pair_id"] not in first]
        print(f"{sum(s['pair_id'] in first for s in todo)} of them from {a.first} first", flush=True)
    print(f"{len(specs)} pairs, {len(todo)} to run", flush=True)
    lock = threading.Lock()
    running = [0]
    done = [0]
    idx = [0]

    def worker():
        while True:
            with lock:
                if idx[0] >= len(todo):
                    return
                if running[0] >= min(a.workers, throttle(data, a.workers)):
                    wait = True
                else:
                    wait = False
                    s = todo[idx[0]]
                    idx[0] += 1
                    running[0] += 1
                    RUNNING[0] = running[0]
                    cstart = running[0]
            if wait:
                time.sleep(2)
                continue
            try:
                run_one(s, outdir, a.fuzz, so, cstart)
            except Exception as e:  # noqa
                print("runner error", s["pair_id"], e, flush=True)
            with lock:
                running[0] -= 1
                RUNNING[0] = running[0]
                done[0] += 1
                if done[0] % 10 == 0:
                    print(f"{done[0]}/{len(todo)} done", flush=True)

    ts = [threading.Thread(target=worker) for _ in range(a.workers)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    print("finished", flush=True)


if __name__ == "__main__":
    main()
