"""
modelset_build.py - part C of the recall controls: build the model-written programs with the Windows
arm spike's builder in the pilot's primary configuration, dump their PDBs, run the PDB oracle and its
cross-checks, and compare the RESULT lines of independent implementations of one specification.

Who calls it: a person.
    .venv\\Scripts\\python.exe modelset_build.py [--programs S1_i1 ...] [--stages build dump oracle crosscheck behaviour]
Reads:  <controls>/modelset/programs/<spec>_i<k>/*.cpp, *.h   (written by implementer agents)
Writes: <controls>/modelset/out/   builds/<program>/<cell>/ (exe, map, truth/pdb + oracle + crosscheck),
                                   layout/<program>/, builds_index.json, tools/pdbdump.exe,
        <controls>/modelset/behaviour.json   RESULT lines per program and agreement per specification

Every stage uses the spike's own functions (build_msvc.build_cell, layout_reports; dump_all.main;
oracle.process_cell; crosscheck.process_cell), imported unchanged.  Only the program folder differs.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc import build_msvc  # noqa: E402

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
PROGRAMS = CONTROLS / "modelset" / "programs"
OUT = CONTROLS / "modelset" / "out"
CELL = build_msvc.PRIMARY_CELL       # O2_gl1_ref1_icf1_md, the pilot's primary configuration
STAGES = ("build", "dump", "oracle", "crosscheck", "behaviour")


def program_dirs(names):
    ps = sorted(p for p in PROGRAMS.iterdir() if p.is_dir() and list(p.glob("*.cpp")))
    return [p for p in ps if not names or p.name in names]


def stage_build(progs):
    tc = build_msvc.locate_toolchain()
    env = build_msvc.make_env(tc)
    tc = build_msvc.describe_toolchain(tc, env)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "toolchain.json").write_text(json.dumps(tc, indent=1), encoding="utf-8")
    cell = [c for c in build_msvc.matrix_cells() if c["cell"] == CELL][0]
    layouts = {}
    for p in progs:
        # layout_reports writes into OUT/layout/<name>
        layouts[p.name] = build_msvc.layout_reports(p, tc, env, OUT)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        receipts = list(ex.map(lambda p: build_msvc.build_cell(p, cell, tc, env, OUT), progs))
    idx_path = OUT / "builds_index.json"
    old = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.is_file() else {"builds": []}
    keep = [b for b in old["builds"] if b["program"] not in {p.name for p in progs}]
    builds = keep + [{"program": r["job"]["program"], "cell": r["job"]["cell"], "status": r["status"], "flags": r["flags"],
                      "dir": "builds/%s/%s" % (r["job"]["program"], r["job"]["cell"]),
                      "exe_sha256": r["artifacts"].get("exe", {}).get("sha256"),
                      "pdb_sha256": r["artifacts"].get("pdb", {}).get("sha256")} for r in receipts]
    builds.sort(key=lambda b: b["program"])
    idx = {"builder": {"name": build_msvc.BUILDER_NAME, "version": build_msvc.BUILDER_VERSION},
           "cells": [cell], "builds": builds, "programs_dir": str(PROGRAMS)}
    idx_path.write_text(json.dumps(idx, indent=1), encoding="utf-8")
    for r in receipts:
        print("%-8s %s %s" % (r["job"]["program"], r["status"], " ".join(r["flags"])))
    return receipts


def stage_dump():
    from oracle_pdb import dump_all
    return dump_all.main(["--out", str(OUT)])


def ok_cells(progs):
    idx = json.loads((OUT / "builds_index.json").read_text(encoding="utf-8"))
    names = {p.name for p in progs}
    return [(b["program"], OUT / b["dir"]) for b in idx["builds"] if b["status"] == "SUCCESS" and b["program"] in names]


def stage_oracle(progs):
    from oracle_pdb import oracle
    res = {}
    for name, cdir in ok_cells(progs):
        rep = oracle.process_cell(cdir, str(PROGRAMS))
        res[name] = {"verdict": rep["verdict"], "functions": rep["function_counts"]}
        print("%-8s oracle %s %s" % (name, rep["verdict"], rep["function_counts"]))
    return res


def stage_crosscheck(progs):
    from oracle_pdb import crosscheck
    res = {}
    for name, cdir in ok_cells(progs):
        out = crosscheck.process_cell(cdir, str(OUT / "layout" / name), str(PROGRAMS))
        res[name] = {"unexplained": out["unexplained_total"],
                     "A": len(out["A_exception_table"]["unexplained"]), "B": len(out["B_map_file"]["unexplained"]),
                     "C": len(out["C_class_layout"]["unexplained"])}
        print("%-8s crosscheck unexplained A %d B %d C %d" % (name, res[name]["A"], res[name]["B"], res[name]["C"]))
    return res


def stage_behaviour(progs):
    """Run each analyst copy (the executable without PDB) and compare RESULT lines per specification."""
    per = {}
    for name, cdir in ok_cells(progs):
        exe = cdir / "analyst" / (name + ".exe")
        r = subprocess.run([str(exe)], capture_output=True, cwd=str(exe.parent), timeout=60)
        lines = [l for l in r.stdout.decode("utf-8", "replace").splitlines() if l.startswith("RESULT ")]
        per[name] = {"exit_code": r.returncode, "result_lines": lines,
                     "result_sha256": hashlib.sha256("\n".join(lines).encode()).hexdigest()}
    by_spec = collections.defaultdict(dict)
    for name, v in per.items():
        by_spec[name.split("_")[0]][name] = v
    agreement = {}
    for spec, impls in sorted(by_spec.items()):
        variants = collections.Counter(v["result_sha256"] for v in impls.values())
        names = sorted(impls)
        # line-level disagreement: for each line index, do all implementations agree?
        n = max(len(impls[k]["result_lines"]) for k in names)
        differing = []
        for i in range(n):
            vals = {k: (impls[k]["result_lines"][i] if i < len(impls[k]["result_lines"]) else None) for k in names}
            if len(set(vals.values())) > 1:
                differing.append({"index": i, "lines": vals})
        agreement[spec] = {"implementations": names, "distinct_outputs": len(variants),
                           "line_counts": {k: len(impls[k]["result_lines"]) for k in names},
                           "differing_lines": differing}
        print("%s: %d implementations, %d distinct RESULT outputs, %d differing line positions" % (
            spec, len(names), len(variants), len(differing)))
    out = {"per_program": per, "agreement": agreement}
    (CONTROLS / "modelset" / "behaviour.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--programs", nargs="*")
    ap.add_argument("--stages", nargs="*", default=list(STAGES), choices=STAGES)
    a = ap.parse_args(argv)
    progs = program_dirs(a.programs)
    summary_path = CONTROLS / "modelset" / "pipeline_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    if "build" in a.stages:
        rec = stage_build(progs)
        summary.setdefault("build", {}).update({r["job"]["program"]: {"status": r["status"], "flags": r["flags"]} for r in rec})
    if "dump" in a.stages:
        summary["dump_rc"] = stage_dump()
    if "oracle" in a.stages:
        summary.setdefault("oracle", {}).update(stage_oracle(progs))
    if "crosscheck" in a.stages:
        summary.setdefault("crosscheck", {}).update(stage_crosscheck(progs))
    if "behaviour" in a.stages:
        b = stage_behaviour(program_dirs(None))
        summary["behaviour"] = {s: {k: v for k, v in d.items() if k != "differing_lines"} | {"n_differing": len(d["differing_lines"])}
                                for s, d in b["agreement"].items()}
    summary_path.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
