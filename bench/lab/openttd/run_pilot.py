"""
run_pilot.py - the OpenTTD stand-in pilot from built executables to graded baseline, one command.

    python run_pilot.py                       all releases x configurations that have a build receipt
    python run_pilot.py --releases 15.3 --configs P --stages oracle claims

Stages per build (release, config), in order:
  oracle      pdbdump (the spike's, unchanged) + oracle_pilot.py           -> truth/<rel>/<cfg>/truth/
  totals      control_totals.py (stdlib only, independent code)           -> truth/.../control_totals.json
  claims      claims_pilot.py on analyst/<rel>_<cfg>/target.exe only      -> claims/<rel>_<cfg>/
  crosscheck  crosscheck_pilot.py check (layout once per release first)   -> truth/.../crosscheck.json
  grade       grade_pilot.py baseline                                     -> truth/.../claims/grades*.json
Then, per configuration present in both releases:
  pairs       pairs_pilot.py                                              -> truth/pairs/
Then:
  summary     summarize_pilot.py                                          -> reports/pilot_openttd/tables.md
Building is separate (build_openttd.py); it needs minutes per configuration and its own receipts.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc.openttd import build_openttd  # noqa: E402

LAB = build_openttd.LAB
STAGES = ("oracle", "totals", "claims", "crosscheck", "grade", "pairs", "summary")
PDBDUMP = LAB / "tools" / "spike_pdbdump" / "tools" / "pdbdump.exe"
DLL = r"C:\Program Files\Microsoft Visual Studio\18\Insiders\DIA SDK\bin\amd64\msdia140.dll"


def builds(releases, configs):
    out = []
    for rd in sorted((LAB / "truth").iterdir()):
        if not rd.is_dir() or (releases and rd.name not in releases):
            continue
        for cd in sorted(rd.iterdir()):
            r = cd / "build_receipt.json"
            if r.is_file() and (not configs or cd.name in configs) and json.loads(r.read_text(encoding="utf-8")).get("status") == "SUCCESS":
                out.append((rd.name, cd.name))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--releases", nargs="*")
    ap.add_argument("--configs", nargs="*")
    ap.add_argument("--stages", nargs="*", default=list(STAGES))
    ap.add_argument("--mem-need-mb", type=int, default=0, help="before each stage, wait until this much physical and commit memory is free")
    ap.add_argument("--mem-need-commit-mb", type=int, help="commit headroom before each stage; default --mem-need-mb")
    ap.add_argument("--wait-godot-truth", action="store_true",
                    help="before each stage, wait while a Godot truth stage runs (coordinator 2026-12-02)")
    ap.add_argument("--gate-note", help="why the gates differ from the usual ones; written to truth/stage_gates.jsonl")
    ap.add_argument("--drop-raw-dump", action="store_true", help="delete pdb_raw.jsonl after the oracle stage")
    args = ap.parse_args(argv)
    todo = builds(args.releases, args.configs)
    log = []
    for rel, cfg in todo:
        for st in [s for s in STAGES[:5] if s in args.stages]:
            if args.mem_need_mb or args.wait_godot_truth:
                import json as _json
                from targets.binary.pe_x64_msvc.common import memwatch
                t_g, ok, g_seen = time.time(), True, []
                need_commit = args.mem_need_commit_mb or args.mem_need_mb
                if args.wait_godot_truth:
                    ok, _, g_seen = memwatch.wait_while_godot_truth(6 * 3600, log=lambda s: print(s, flush=True))
                m = memwatch.os_memory()
                if ok and args.mem_need_mb:
                    ok, _, m = memwatch.wait_for_memory(args.mem_need_mb, need_commit, 6 * 3600, log=lambda s: print(s, flush=True))
                gl = LAB / "truth" / rel / cfg / "truth"
                gl.mkdir(parents=True, exist_ok=True)
                with open(gl / "stage_gates.jsonl", "a", encoding="utf-8") as f:   # one line per stage gate
                    f.write(_json.dumps({"stage": st, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": ok,
                                         "waited_s": round(time.time() - t_g), "memory": m,
                                         "need_phys_free_mb": args.mem_need_mb, "need_commit_headroom_mb": need_commit,
                                         "wait_godot_truth": bool(args.wait_godot_truth), "godot_truth_seen": g_seen,
                                         "gate_note": args.gate_note}) + "\n")
                if not ok:
                    print("not enough memory for %s %s %s: %s; stopping" % (rel, cfg, st, m), flush=True)
                    return 3
            t0 = time.perf_counter()
            if st == "oracle":
                from oracle_pdb.project import oracle_pilot
                oracle_pilot.process(rel, cfg, PDBDUMP, DLL)
                if args.drop_raw_dump:      # regenerable in ~1 min; ~1 GB per build
                    (LAB / "truth" / rel / cfg / "truth" / "pdb_raw.jsonl").unlink(missing_ok=True)
            elif st == "totals":
                from oracle_pdb.project import control_totals
                control_totals.main(LAB / "truth" / rel / cfg)
            elif st == "claims":
                from bench.lab.openttd import claims_pilot
                claims_pilot.run(LAB / "analyst" / ("%s_%s" % (rel, cfg)) / "target.exe", LAB / "claims" / ("%s_%s" % (rel, cfg)))
            elif st == "crosscheck":
                from bench.lab.openttd import crosscheck_pilot
                crosscheck_pilot.check(rel, cfg)
            elif st == "grade":
                from funcjudge_msvc import grade_pilot
                grade_pilot.baseline(rel, cfg)
            log.append({"release": rel, "config": cfg, "stage": st, "seconds": round(time.perf_counter() - t0, 1)})
            print("%s %s %s %.1f s" % (rel, cfg, st, log[-1]["seconds"]), flush=True)
    if "pairs" in args.stages:
        from bench.lab.openttd import pairs_pilot
        rels = sorted({r for r, _ in todo})
        for cfg in sorted({c for _, c in todo}):
            if len(rels) >= 2 and all((r, cfg) in todo for r in rels[:2]):
                pairs_pilot.run(rels[0], rels[1], cfg)
    if "summary" in args.stages:
        from bench.lab.openttd import summarize_pilot
        summarize_pilot.main([])
    (LAB / "truth" / "run_pilot_log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
