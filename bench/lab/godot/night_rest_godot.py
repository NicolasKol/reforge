"""
night_rest_godot.py - the driver's held steps for the P_editor pair, nothing else (coordinator 2026-12-02 ~20:20,
night shift step 2): pairs truth, the pair claims and their grade, the baseline grades.

It is the tail of priority_godot.main step 4 (pairs truth, pair claims, grade pair claims) and its cutoff branch
(grade baseline per release), without the parts that must not run tonight: no target decision, no ladder (builds,
Docker/WSL stop, tree drop on BUILD_FAILED), no publish (godot_analyst is frozen evidence), no tree drop (held by the
coordinator), no optional truth (optional_cutoff.json).  Added: the pipeline's own baseline grade stage
(grade_pilot.baseline, TRUTH_STAGES' last stage, not yet run for P_editor), and every grade_godot run in its own
capped child with the same memory gate as the truth stages.

  1. pairs truth     pipeline_godot.py --releases 4.7.1 4.7.2 --configs P_editor --stages pairs
                     (its own capped child, gate and pipeline lock; stage_cap.json cannot name the pairs stage, which
                     has no release, so cap and physical gate go through the pipeline's existing --stage-cap-mb and
                     --mem-need-mb: the editor envelope of crosscheck, 20,480 / 12,842; commit gate = cap + 4,096)
  2. pair claims     claims_pairs_godot.py on the two analyst-side claims files (no truth; seconds)
  3. grade pairs     grade_godot.py grade <pair claims> --json
  4. baseline        pipeline_godot.py --stages grade, 4.7.2 then 4.7.1; then grade_godot.py grade <claims.jsonl> --json
                     for each release
Stops at the first failure (no retry); a failed step is diagnosed before anything is changed.  Peaks of the grade
children go to <lab>/truth/night_rest_memory.jsonl; events to <lab>/truth/overnight_godot.log.  The paging stop is
stage_watch_v2.py (stage_watch.py plus this script's children).

    python -X utf8 night_rest_godot.py [--from pairs|pair_claims|grade_pairs|baseline]
"""
from __future__ import annotations

from oracle_pdb.project import godot_compat  # noqa: F401,I001  (first in any Godot process: points the pilot modules at the Godot lab)

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc.godot import build_godot  # noqa: E402  (LAB, guards; puts the pilot modules on sys.path)

LAB = build_godot.LAB
PY = sys.executable
CFG = "P_editor"
OLD, NEW = "4.7.1", "4.7.2"
NOWIN = 0x08000000
VERSION = "night_rest.1"
CAP_MB = 20480                      # crosscheck's editor envelope (stage_cap.json, coordinator ~13:55)
NEED_PHYS_MB = 12842                # the physical gate every P_editor stage passed at
NEED_COMMIT_MB = CAP_MB + build_godot.GUARD_COMMIT_MB
MEM_LOG = LAB / "truth" / "night_rest_memory.jsonl"
STEPS = ("pairs", "pair_claims", "grade_pairs", "baseline")
PAIR_CLAIMS = LAB / "claims" / ("pairs_%s_%s_%s.jsonl" % (OLD, NEW, CFG))


def log(event, **kw):
    with open(LAB / "truth" / "overnight_godot.log", "a", encoding="utf-8") as f:
        f.write(json.dumps(dict({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, "version": VERSION}, **kw)) + "\n")


def claims_of(rel):
    return LAB / "claims" / ("%s_%s" % (rel, CFG)) / "claims.jsonl"


def pipeline(what, args):
    t0 = time.time()
    r = subprocess.run([PY, "-X", "utf8", str(HERE / "pipeline_godot.py")] + args +
                       ["--stage-cap-mb", str(CAP_MB), "--mem-need-mb", str(NEED_PHYS_MB)],
                       capture_output=True, text=True, errors="replace", creationflags=NOWIN, cwd=str(HERE))
    tail = [x for x in (r.stdout + r.stderr).strip().splitlines() if x.strip()][-6:]
    log("step", what=what, exit=r.returncode, seconds=round(time.time() - t0), tail=tail)
    return r.returncode


def grade_capped(what, rel, claims):
    """grade_godot.py grade <claims> --json in its own capped child, after the memory gate."""
    from targets.binary.pe_x64_msvc.godot import cutoff
    from targets.binary.pe_x64_msvc.common import memwatch
    from bench.lab.godot import stagerun
    for hold in ("truth_hold.json", "grade_hold.json"):
        if (LAB / "truth" / hold).is_file():
            log("note", what="%s not started: truth/%s present" % (what, hold))
            return 9
    ok, waited, m = memwatch.wait_for_memory(NEED_PHYS_MB, NEED_COMMIT_MB, 6 * 3600, log=cutoff.GateWaitLogger(
        LAB / "truth" / "overnight_godot.log", "night_rest_%s" % what))
    if not ok:
        log("note", what="%s not started: memory gate not met after 6 h (%s)" % (what, m))
        return 3
    tag = "night_rest_%s" % what
    logp = LAB / "truth" / "stage_logs" / (tag + ".log")
    cmd = [PY, "-X", "utf8", str(Path(__file__).resolve()), "--in-child", "--stages", what, "--releases", rel,
           "--configs", CFG, "--claims", str(claims)]
    t_run = time.strftime("%Y-%m-%dT%H:%M:%S")
    r = stagerun.run_capped(cmd, CAP_MB, logp, cwd=str(HERE))
    own = None
    if MEM_LOG.is_file():
        for ln in MEM_LOG.read_text(encoding="utf-8").splitlines():
            x = json.loads(ln)
            if x.get("kind") == "own_peak" and x.get("what") == what and x.get("t", "") >= t_run:
                own = x
    rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": "run", "what": what, "release": rel, "config": CFG,
           "claims": str(claims), **r, "gate": {"need_phys_mb": NEED_PHYS_MB, "need_commit_mb": NEED_COMMIT_MB,
                                               "waited_s": waited, "memory_at_start": m},
           "own_peak": own, "memory_after": memwatch.os_memory()}
    with open(MEM_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    tail = [x for x in logp.read_text(encoding="utf-8", errors="replace").strip().splitlines() if x.strip()][-3:]
    log("step", what=what, exit=r["exit_code"], seconds=r["seconds"], peak_job_commit_mb=r["peak_job_commit_mb"],
        own_peak_ws_mb=(own or {}).get("peak_working_set_mb"), cap_reached=r["cap_reached"], log=str(logp), tail=tail)
    return 0 if r["exit_code"] == 0 else (6 if r["cap_reached"] else 7)


def child(what, claims):
    """In the capped child: record own peak at exit, then grade_godot unchanged."""
    import atexit
    import ctypes
    from ctypes import wintypes

    from targets.binary.pe_x64_msvc.common import memwatch as mw

    def write():
        pmc = mw.PMC()
        pmc.cb = ctypes.sizeof(mw.PMC)
        if mw.psapi.GetProcessMemoryInfo(wintypes.HANDLE(ctypes.windll.kernel32.GetCurrentProcess()), ctypes.byref(pmc), pmc.cb):
            with open(MEM_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": "own_peak", "what": what,
                                    "peak_working_set_mb": pmc.PeakWorkingSetSize // 2**20,
                                    "peak_private_mb": pmc.PeakPagefileUsage // 2**20}) + "\n")
    atexit.register(write)
    from funcjudge_msvc import grade_godot
    return grade_godot.main(["grade", str(claims), "--json"])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", choices=STEPS, default="pairs")
    ap.add_argument("--in-child", action="store_true")
    ap.add_argument("--stages")
    ap.add_argument("--releases")
    ap.add_argument("--configs")
    ap.add_argument("--claims")
    a = ap.parse_args(argv)
    if a.in_child:
        return child(a.stages, a.claims)
    todo = STEPS[STEPS.index(a.start):]
    t = {rel: LAB / "truth" / rel / CFG / "truth" for rel in (OLD, NEW)}
    missing = [str(p / n) for p in t.values() for n in ("crosscheck.json", "mutation_check.json") if not (p / n).is_file()]
    holds = [h for h in ("truth_hold.json", "grade_hold.json") if (LAB / "truth" / h).is_file()]
    if missing or holds:
        log("note", what="night_rest not started", missing_truth=missing, holds=holds)
        return 2
    log("night_rest_start", steps=list(todo), cap_mb=CAP_MB, need_phys_mb=NEED_PHYS_MB, need_commit_mb=NEED_COMMIT_MB,
        why="coordinator ~20:20: run the held driver steps tonight (pairs truth, pair-claim grades, baseline grades); "
            "no publish, no tree drop, no builds")
    if "pairs" in todo:
        if pipeline("pairs truth %s %s %s" % (OLD, NEW, CFG), ["--releases", OLD, NEW, "--configs", CFG, "--stages", "pairs"]) != 0:
            log("note", what="NIGHT_REST STOPPED: pairs truth failed; see the step line and stage_logs/pairs_all_pairs.log")
            return 1
        out = LAB / "truth" / "pairs" / ("%s_%s_%s.json" % (OLD, NEW, CFG))
        if not out.is_file():
            log("note", what="NIGHT_REST STOPPED: pairs truth exited 0 but %s is missing" % out)
            return 1
        res = json.loads(out.read_text(encoding="utf-8"))
        log("pairs_truth_done", file=str(out), pair_grades=res.get("pair_grades"),
            release_difference=res.get("release_difference_name_unique_pairs"), names_old=res.get("names_old"),
            names_new=res.get("names_new"))
    if "pair_claims" in todo:
        t0 = time.time()
        r = subprocess.run([PY, "-X", "utf8", str(HERE / "claims_pairs_godot.py"), str(claims_of(OLD)), str(claims_of(NEW)),
                            str(PAIR_CLAIMS)], capture_output=True, text=True, errors="replace", creationflags=NOWIN, cwd=str(HERE))
        log("step", what="pair claims (analyst side)", exit=r.returncode, seconds=round(time.time() - t0),
            tail=(r.stdout + r.stderr).strip().splitlines()[-3:])
        if r.returncode != 0:
            log("note", what="NIGHT_REST STOPPED: claims_pairs_godot failed")
            return 1
    if "grade_pairs" in todo:
        if grade_capped("grade_pairs", NEW, PAIR_CLAIMS) != 0:
            log("note", what="NIGHT_REST STOPPED: pair-claim grade failed; see stage_logs/night_rest_grade_pairs.log")
            return 1
    if "baseline" in todo:
        for rel in (NEW, OLD):
            if pipeline("pipeline grade stage %s %s" % (rel, CFG), ["--releases", rel, "--configs", CFG, "--stages", "grade"]) != 0:
                log("note", what="NIGHT_REST STOPPED: pipeline grade stage %s failed; see stage_logs/%s_%s_grade.log" % (rel, rel, CFG))
                return 1
            if grade_capped("grade_baseline_%s" % rel, rel, claims_of(rel)) != 0:
                log("note", what="NIGHT_REST STOPPED: baseline grade %s failed; see stage_logs/night_rest_grade_baseline_%s.log" % (rel, rel))
                return 1
    log("night_rest_done", steps=list(todo))
    return 0


if __name__ == "__main__":
    sys.exit(main())
