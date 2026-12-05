"""
run_slice.py - the Windows-arm slice end to end, one command:

    C++ source -> PE + PDB + map (MSVC) -> raw PDB dump (DIA) -> PDB oracle -> cross-checks
               -> claims of the method under test -> grades -> summary tables

Who calls it: a person (or run_slice.ps1, which first makes the venv):
    python run_slice.py [--out DIR] [--stages build dump oracle crosscheck claims grade summary]
                        [--summary-dir DIR]
Reads:  targets/source/cpp/, the installed Microsoft toolset
Writes: everything under --out (default <repo>/docker/local-files/win_arm, which git ignores) and
        the summary files under --summary-dir (default <out>/summary).

Each stage only reads what earlier stages wrote, so any stage can be re-run alone.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

STAGES = ("build", "dump", "oracle", "crosscheck", "claims", "grade", "summary")
REPO = HERE.parents[2]
DEFAULT_OUT = REPO / "docker" / "local-files" / "win_arm"


def _oracle(args):
    cdir, programs = args
    from oracle_pdb import oracle
    rep = oracle.process_cell(cdir, programs)
    return cdir, rep["verdict"], rep["function_counts"]["total"]


def _crosscheck(args):
    cdir, layout, programs = args
    from oracle_pdb import crosscheck
    out = crosscheck.process_cell(cdir, layout, programs)
    return cdir, out["unexplained_total"]


def _claims(args):
    cdir = args
    from funcmatch_msvc.front import baseline as claims_vslot
    return cdir, claims_vslot.process_cell(cdir)


def _grade(cdir):
    from funcjudge_msvc import grade_claims
    return cdir, grade_claims.process_cell(cdir)


def cells(out_root):
    index = json.loads((out_root / "builds_index.json").read_text(encoding="utf-8"))
    return [(b, out_root / b["dir"]) for b in index["builds"] if b["status"] == "SUCCESS"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--stages", nargs="*", default=list(STAGES), choices=STAGES)
    ap.add_argument("--summary-dir", default=None)
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args(argv)
    out_root = Path(args.out).resolve()
    programs = str(REPO / "targets" / "source" / "cpp")
    py = sys.executable
    t_all = time.perf_counter()

    def stage(name):
        print("\n=== %s" % name, flush=True)
        return time.perf_counter()

    if "build" in args.stages:
        t = stage("build")
        rc = subprocess.run([py, str(REPO / "targets" / "binary" / "pe_x64_msvc" / "build_msvc.py"), "--out", str(out_root), "--jobs", str(args.jobs)]).returncode
        if rc:
            return rc
        print("    %.1f s" % (time.perf_counter() - t))
    if "dump" in args.stages:
        t = stage("dump (DIA)")
        rc = subprocess.run([py, str(REPO / "oracles" / "oracle_pdb" / "dump_all.py"), "--out", str(out_root), "--jobs", str(args.jobs)]).returncode
        if rc:
            return rc
        print("    %.1f s" % (time.perf_counter() - t))
    todo = cells(out_root)
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs) as ex:
        if "oracle" in args.stages:
            t = stage("oracle")
            res = list(ex.map(_oracle, [(str(c), programs) for _, c in todo]))
            bad = [r for r in res if r[1] != "ACCEPT"]
            print("    %d binaries, %d not ACCEPT, %d function records, %.1f s" % (
                len(res), len(bad), sum(r[2] for r in res), time.perf_counter() - t))
            for r in bad:
                print("    NOT ACCEPTED:", r[0])
        if "crosscheck" in args.stages:
            t = stage("crosscheck")
            res = list(ex.map(_crosscheck, [(str(c), str(out_root / "layout" / b["program"]), programs) for b, c in todo]))
            print("    %d binaries, %d unexplained disagreements in total, %.1f s" % (
                len(res), sum(r[1] for r in res), time.perf_counter() - t))
        if "claims" in args.stages:
            t = stage("claims (method under test)")
            res = list(ex.map(_claims, [str(c) for _, c in todo]))
            print("    %d binaries, %d claims, %.1f s" % (len(res), sum(r[1] for r in res), time.perf_counter() - t))
        if "grade" in args.stages:
            t = stage("grade")
            res = list(ex.map(_grade, [str(c) for _, c in todo]))
            print("    %d binaries graded, %.1f s" % (len(res), time.perf_counter() - t))
    if "summary" in args.stages:
        t = stage("summary")
        from bench.harness.spike import summarize
        dest = Path(args.summary_dir).resolve() if args.summary_dir else out_root / "summary"
        summarize.run(out_root, dest)
        print("    written to %s, %.1f s" % (dest, time.perf_counter() - t))
    print("\nall requested stages done in %.1f s" % (time.perf_counter() - t_all))
    return 0


if __name__ == "__main__":
    sys.exit(main())
