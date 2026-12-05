"""Per-tier complexity of a stage-5 run, from the command line.

    python -m bench.FuncTier_gcc.tier_complexity --target openttd
    python -m bench.FuncTier_gcc.tier_complexity --target godot --version 4.7.2 --build P_editor
    python -m bench.FuncTier_gcc.tier_complexity <chain run folder> [--target NAME]

Without a run folder, the run is looked up under <lab folder of the target>/truth/<version>/<build>/<run id>,
the lab folder coming from REFORGE_LAB_<TARGET> or REFORGE_LAB (targets/lab.py); --version, --build and
--run-id narrow the search (globs), which must leave exactly one run.

Writes <out>/<target>.json and rewrites <out>/RESULT.md from every JSON in <out>.  <out> defaults to
<REFORGE_RESULTS>/tables/tier_complexity (bench/results/layout.py).  --stdout prints the JSON instead.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bench.results import layout
from targets.lab import lab

from .report import LAB_REFERENCE, render
from .summary import DEFAULT_VIEWS, summarise_run

TABLE_ID = "tier_complexity"


def resolve_run(target: str, version: str, build: str, run_id: str) -> Path:
    base = lab(target) / "truth"
    found = sorted(p for p in base.glob("%s/%s/%s" % (version, build, run_id)) if p.is_dir())
    if len(found) != 1:
        rel = [p.relative_to(base).as_posix() for p in found]
        raise SystemExit("%d runs match truth/%s/%s/%s under the %s lab folder%s; narrow with --version / "
                         "--build / --run-id or pass the run folder" %
                         (len(found), version, build, run_id, target, (": " + ", ".join(rel)) if rel else ""))
    return found[0]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bench.FuncTier_gcc.tier_complexity",
                                 description="Structural complexity of each confidence tier of a stage-5 run")
    ap.add_argument("run_dir", nargs="?", type=Path, help="chain run folder (<version>/<build>/<run id>)")
    ap.add_argument("--target", help="program name (openttd, godot, ...); also picks the lab folder")
    ap.add_argument("--version", default="*", help="glob for the version folder (default *)")
    ap.add_argument("--build", default="*", help="glob for the build folder (default *)")
    ap.add_argument("--run-id", default="chain-msvc-*", help="glob for the run folder (default chain-msvc-*)")
    ap.add_argument("--stage5", type=Path, help="stage-5 folder (default: the run's highest stage5_v<N>, else stage5)")
    ap.add_argument("--views", nargs="+", default=list(DEFAULT_VIEWS))
    ap.add_argument("--out", type=Path, help="output folder (default <REFORGE_RESULTS>/tables/tier_complexity)")
    ap.add_argument("--stdout", action="store_true", help="print the JSON, write nothing")
    a = ap.parse_args(argv)

    if a.run_dir is None:
        if not a.target:
            ap.error("give a run folder or --target")
        run_dir = resolve_run(a.target, a.version, a.build, a.run_id)
    else:
        run_dir = a.run_dir
    if not run_dir.is_dir():
        ap.error("no such run folder: %s" % run_dir)

    doc = summarise_run(run_dir, target=a.target, stage5=a.stage5, views=a.views,
                        progress=lambda m: print(m, file=sys.stderr, flush=True))
    doc["lab_reference"] = LAB_REFERENCE
    if not doc["target"]:
        ap.error("the rows name no test_case; pass --target")
    text = json.dumps(doc, indent=1, sort_keys=False) + "\n"
    if a.stdout:
        sys.stdout.write(text)
        return 0
    out = a.out or layout.table_dir(TABLE_ID)
    out.mkdir(parents=True, exist_ok=True)
    (out / ("%s.json" % doc["target"])).write_text(text, encoding="utf-8", newline="\n")
    docs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out.glob("*.json"))]
    docs = [d for d in docs if d.get("tool") == "tier_complexity"]
    (out / "RESULT.md").write_text(render(docs), encoding="utf-8", newline="\n")
    print("wrote %s.json and RESULT.md in %s" % (doc["target"], out), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
