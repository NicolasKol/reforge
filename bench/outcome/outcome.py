"""One command for the outcome side. See OUTCOME_SIDE.md for the stages."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

from bench.outcome.oside import build, scenarios                      # noqa: E402
from bench.outcome.oside.runner import Runner                          # noqa: E402

OUT = build.OUT


def run_one(bid_info: dict, sc: dict, tag: str, interval_ms=None) -> dict:
    rd = OUT / "runs" / bid_info["build_id"] / f"{tag}_{time.strftime('%Y%m%d_%H%M%S')}"
    r = Runner(sc, rd, Path(bid_info["template"]), bid_info["exe_sha256"], interval_ms=interval_ms)
    return r.run()


def main():
    from bench.outcome.oside.server import lower_own_priority
    lower_own_priority()   # runner and samplers below normal priority (shared machine)
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["snapshot", "run", "intervention", "all"])
    ap.add_argument("--rva", type=lambda x: int(x, 0), default=None)
    ap.add_argument("--value", type=int, default=0)
    ap.add_argument("--modes", default="control,poke,setting")
    ap.add_argument("--release", default="15.3")
    ap.add_argument("--config", default="P")
    ap.add_argument("--scenario", default="basic")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--interval-ms", type=float, default=None)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--skip-runs", action="store_true", help="reuse the latest runs, redo the analyses only")
    a = ap.parse_args()
    info = build.snapshot(a.release, a.config)
    if a.stage == "snapshot":
        print(json.dumps(info, indent=1)); return
    if a.stage == "all":
        from bench.outcome.oside import pipeline
        s = pipeline.all_(a.release, a.config, seed=a.seed, skip_runs="--skip-runs" in sys.argv)
        print(json.dumps({k: (v if k in ("build",) else "see summary file") for k, v in s.items()}, indent=1))
        return
    if a.stage == "intervention":
        out = {}
        for mode in a.modes.split(","):
            sc = scenarios.intervention(seed=a.seed, mode=mode, rva=a.rva, value=a.value)
            out[mode] = run_one(info, sc, f"I_{mode}{a.value}")
        print(json.dumps(out, indent=1))
        return
    kw = {"seed": a.seed, "reps": a.reps}
    if a.interval_ms is not None and a.scenario.startswith("live"):
        kw["interval_ms"] = a.interval_ms
    sc = getattr(scenarios, a.scenario)(**kw)
    print(json.dumps(run_one(info, sc, a.tag or a.scenario), indent=1))


if __name__ == "__main__":
    main()
