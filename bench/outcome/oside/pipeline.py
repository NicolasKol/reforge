"""`outcome.py all`: everything from one command, for the current lab build of a release/config.

Order (one server at a time, every start logged in outcome/server_ledger.jsonl):
  1 snapshot the build (hash-checked)            5 live run, watcher 20 ms
  2 analyst cell map from the stripped exe       6 analyses: lockstep, repeatability, live (+ coarser intervals)
  3 truth: PDB data, types, functions (2 readers) 7 intervention: cell found by the analyst rule, claims written,
  4 two lockstep runs (same seed and script)        5 runs, graded       8 function tracer (truth only)
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import build, experiments, infer, repeat, scenarios, varmap
from .records import RecordLog
from .runner import Runner


def _run(info, sc, tag, interval_ms=None):
    rd = build.OUT / "runs" / info["build_id"] / f"{tag}_{time.strftime('%Y%m%d_%H%M%S')}"
    Runner(sc, rd, Path(info["template"]), info["exe_sha256"], interval_ms=interval_ms).run()
    return rd


def all_(release: str, config: str, seed: int = 12345, skip_runs: bool = False) -> dict:
    info = build.snapshot(release, config)
    bid = info["build_id"]
    bdir, tdir = build.OUT / "build" / bid, build.OUT / "truth" / bid
    summary = {"build": info}
    if not (bdir / "varmap.json").exists():
        varmap.build(bdir / "template" / "target.exe", bdir / "varmap.json")
    if not (tdir / "functions.json").exists():
        from .truth import pdbinfo
        summary["pdb_crosscheck"] = pdbinfo.build(tdir, tdir / "_raw")
    runs = build.OUT / "runs" / bid
    def latest(tag):
        # runs made by `all` are tagged LA/LB/V; this session's hand-run equivalents were L3/L2/V20b
        alt = {"LA": ["LA", "L3"], "LB": ["LB", "L2"], "V": ["V", "V20b"]}[tag]
        for t in alt:
            found = sorted(runs.glob(f"{t}_*"))
            if found:
                return found[-1]
        raise FileNotFoundError(tag)
    if not skip_runs:
        _run(info, scenarios.lockstep_main(seed=seed), "LA")
        _run(info, scenarios.lockstep_main(seed=seed), "LB")
        _run(info, scenarios.live_main(seed=seed, interval_ms=20), "V", interval_ms=20)
    la, lb, v = latest("LA"), latest("LB"), latest("V")
    summary["lockstep"] = experiments.run_lockstep(la, bdir, tdir)
    from .truth.symbolize import Truth
    summary["repeat"] = {"saves": repeat.compare_saves(la, lb), "image": repeat.compare_image(la, lb, Truth(tdir), labels=4)}
    summary["live"] = experiments.run_live(v, bdir, tdir, la, multipliers=(1, 5, 25))
    # intervention: the analyst rule finds the cell, the claims are written before the runs
    rd = infer.RunData(la, json.loads((bdir / "varmap.json").read_text()))
    cell = infer.find_setting_cell(rd, "set_growth", int(300e6))
    idir = build.OUT / "intervention" / bid
    idir.mkdir(parents=True, exist_ok=True)
    if cell and not (idir / "claims.jsonl").exists():   # claims are written once, before the runs
        cell_rva, byte_rva, ev = cell
        xr = varmap.xrefs(bdir / "template" / "target.exe", {byte_rva})[byte_rva]
        log = RecordLog(idir / "claims.jsonl", f"intervention@{bid}", info["exe_sha256"], time.perf_counter_ns())
        log.write("claim", "cell_holds_setting", address=byte_rva, locator={"space": "image", "module": "target.exe", "cell_rva": byte_rva},
                  value={"setting": "town_growth_rate (console name)"}, route="infer:find_setting_cell:v1", attrs=ev)
        log.write("claim", "mechanism_readers", address=byte_rva, locator={"space": "image", "module": "target.exe", "cell_rva": byte_rva},
                  value={"reader_functions": sorted({x["func"] for x in xr if not x["write"]})}, route="analyst:static-xref:v1")
        for pid, val, crit in (("P1", 0, "houses_after - houses_before: poke <= setting0 + 2 and control >= poke + 10"),
                               ("P2", 4, "houses_after - houses_before: poke4 >= control + 5 and |poke4 - setting4| <= max(3, 0.3*setting4)")):
            log.write("claim", "prediction", address=byte_rva, value={"intervention": f"write {val} at day 2", "criterion": crit},
                      route="analyst:prediction:v1", attrs={"id": pid})
        log.close()
    if cell:
        byte_rva = cell[1]
        if not skip_runs:
            for mode, val in (("control", 0), ("poke", 0), ("setting", 0), ("poke", 4), ("setting", 4)):
                _run(info, scenarios.intervention(seed=seed, mode=mode, rva=byte_rva, value=val), f"I_{mode}{val}")
        from .truth import intervention
        summary["intervention"] = intervention.grade(build.OUT, bid)
    if not skip_runs:
        from .truth import funcov_run
        funcov_run.main(str(build.OUT), bid)
    (build.OUT / f"summary_{bid}.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary
