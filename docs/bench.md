# bench/

_Last verified: 2026-12-05_ against this tree. Sources: the code cited per section; `bench/FuncTier_gcc/join_oracles_to_ghidra_decompile/LOCK.md`; the READMEs under `bench/`.

`bench/` is the lab side: everything that holds or uses truth. It runs the REFORGE pipeline, grades tools and
models against truth, and produces the reports. The toolbox must never import from here.

| Area | What it is |
|---|---|
| `pipeline` | REFORGE stages 2–5 as one command line (files in, files out) |
| `FuncTier_gcc` | Join of the oracles with the Ghidra decompile, high-confidence gates, GOLD/SILVER/BRONZE tiers (C/GCC) |
| `FuncJudge_msvc` | Grader of claims about MSVC binaries against the PDB truth |
| `FuncJudge_gcc` | Grader of tool-evaluation arms against DWARF truth (C/GCC) |
| `NameJudge` | Name scoring (Token F1 and related) |
| `naming` | LLM naming experiments: runner and results store |
| `harness` | Drivers for the MSVC experiments (matcher, diff tools, checker, alignment, parity, tool evaluation) |
| `lab` | Per-project truth pipelines (OpenTTD, Godot) |
| `controls` | Recall controls (history strata, renamed build, model-written programs) |
| `outcome` | Outcome side: scripted player, watcher, save diff |
| `datasets`, `metrics`, `results` | Loaders, DataFrame transforms, results layout |
| `reports` | Conference paper reproduction scripts and thesis notebooks |

---

## pipeline: REFORGE stages from the command line

```powershell
python -m bench.pipeline oracle-dwarf     --optimization-level O0
python -m bench.pipeline oracle-ts
python -m bench.pipeline join-dwarf-ts    --optimization-level O0 [--variant debug]
python -m bench.pipeline ghidra-decompile --optimization-level O0
python -m bench.pipeline ghidra-decompile-one --binary-path <bin> [--output-dir <dir>]
python -m bench.pipeline join-ghidra      --optimization-level O0 [--oracle-variant debug] [--ghidra-variant stripped]
python -m bench.pipeline <stage> --help
```

Options are generated from each stage's request model; most stages also take `--artifacts-root`,
`--write-outputs/--no-write-outputs` and `--test-cases`. Each stage walks `$REFORGE_ARTIFACTS/synthetic` (default
`docker/local-files/artifacts/synthetic`), writes next to its inputs and prints a JSON summary. `ghidra-decompile`
needs the `ghidra-worker` container running (`docker/docker-compose.yml`).

**Doc and code disagree.** The module docstring shows `oracle-ts --optimization-level O0`; the oracle-ts stage has
no such option and argparse rejects it. The docstring omits `ghidra-decompile-one`.

## FuncTier_gcc: final join, gates and tiers (stage 5)

**What.** `join_oracles_to_ghidra_decompile` joins oracle records with Ghidra functions by address overlap and
assigns a tier. Entry: `python -m bench.pipeline join-ghidra`. Version 1.3.

**Gates** (high confidence, in order): oracle not ACCEPT · alignment not MATCH · more than one candidate ·
alignment overlap ratio below 0.95 · not joined strongly · noise function · CFG too small · fatal warning (decompile
timeout or unresolved indirect jump). Join kinds: strong ≥ 0.9 overlap, weak ≥ 0.3, near-ties → MULTI_MATCH.

**Tiers** (`core/diagnostics.py`): no tier without a ground-truth name; GOLD = passes all gates; SILVER = joined
strongly and gold-eligible; BRONZE = joined strongly or weakly; else none.

**Traps.** v1.3 reads Ghidra's inclusive body end (indexes `[start, end+1)`) and refuses a tier without a name;
outputs change against v1.2 and the two must not be mixed (LOCK.md). The tier code ignores join eligibility, so
on MSVC records that the docs call NON_TARGET still get BRONZE (an open doc/code question).
`binning.py:11` says "== 1.0 → GOLD"; the gate is ≥ 0.95. Five gates are C-specific and do not transfer to PE. The PE versions of stages 4–5 are drivers in `bench/harness/align/` (see below); they call this
join and tier code unchanged.

## FuncTier_gcc/tier_complexity: per-tier complexity of a stage-5 run

Reads a stage-5 run (C or MSVC chain) and writes per-tier medians and means of cyclomatic complexity, basic blocks
and decompiled lines.

```powershell
python -m bench.FuncTier_gcc.tier_complexity --target openttd
python -m bench.FuncTier_gcc.tier_complexity --target godot --version 4.7.2 --build P_editor
python -m bench.FuncTier_gcc.tier_complexity <chain run folder> [--views ...] [--out O] [--stdout]
```

Without a run folder it looks under `<lab folder>/truth/<version>/<build>/<run id>` (lab folder from
`REFORGE_LAB_<TARGET>` or `REFORGE_LAB`); the globs must leave exactly one run. Writes `<target>.json` and rewrites
`RESULT.md` in `<REFORGE_RESULTS>/tables/tier_complexity` (`bench/results/layout.py`, `table_dir`). Tests in
`tier_complexity/tests/`.

## FuncJudge_msvc: grader against PDB truth

Lives on the truth side; may import oracles and lab code.

| Module | Usage | Writes |
|---|---|---|
| `funcjudge_msvc.grade_claims` | `python -m funcjudge_msvc.grade_claims <cell_dir>` | `<cell>/claims/grades.json` |
| `funcjudge_msvc.grade_pilot` | `python -m funcjudge_msvc.grade_pilot baseline --release R --config C` · `... grade <claims.jsonl> [--json] [--dev-detail]` | grader logs and `<lab>/truth/<rel>/<cfg>/grading/<stamp>/summary.json` |
| `funcjudge_msvc.grade_godot` | same arguments as `grade_pilot`, Godot lab | as above |
| `funcjudge_msvc.grade_controls` | `grade <claims> [--json]` | recall-control grades (strata NEW / SEEN / UNKNOWN) |
| `funcjudge_msvc.grade_controls_xcheck` | no arguments | cross-check of the controls grader |
| `funcjudge_msvc.grade_pe` | `--list --truth-root --results [--ghidra-old] [--ghidra-new] [--rea]` | `<results>/grade/tables_pe.md` |

**Grades.** Pairs: RIGHT_PAIR, RIGHT_PAIR_FOLDED, WRONG_PAIR, NO_COUNTERPART, thunk variants,
NOT_A_FUNCTION_START_NEW/OLD; loose identity RIGHT_PAIR_LOOSE, AMBIGUOUS_LOOSE; names RIGHT_LOOSE, WRONG_NAME;
extents EXTENT_END_EQUAL/EARLY/LATE. Single-build claims: RIGHT_UNIQUE, RIGHT_FOLDED, RIGHT_THUNK, WRONG_SLOT,
WRONG_OWNER, RIGHT_FUNCTION_START, WRONG_INSIDE_A_FUNCTION, ...

**Rules and traps.** Groups smaller than 25 claims are not graded (`MIN_GROUP=25`); the number removed is reported.
Every consultation is logged (`GRADER_LOG.jsonl`, `truth/grader_log.jsonl`) with `who=$REFORGE_GRADER_WHO`.
`--dev-detail` works only on pairs listed in `truth/dev_pairs.json`. The grader refuses claims whose binary hash
does not match the truth. `grade_godot` grades nothing if `truth/grade_hold.json` exists. `grade_controls` reads its
registry at import time from `$REFORGE_CONTROLS`.
**Doc and code disagree.** `grade_godot.py:13-14` says a stub returns no identity; the stub is registered under a
top-level name that `grade_pilot` no longer imports, so it cannot intercept (not checked at run time).

## FuncJudge_gcc and NameJudge

- `python -m funcjudge_gcc.grade --list <file> --results <dir> [--ghidra-old ghidra-12.0.3] [--ghidra-new ghidra-12.2] [--rea rea-6.10.1] [--pass-b passB] [--out grade]`:
  grades the tool-evaluation arms against DWARF truth → `<results>/grade/` (tables, checks, summary). The stored arm
  reads a hard-coded container path `/files/artifacts/synthetic`. Also runs as the `grade` service in
  `adapters/images/compose.yaml`.
- `namejudge.scoring` (`SCORER_VERSION 2.0.0`): normalised exact match, token precision/recall/F1, triviality, top-k.
  CLI `python -m namejudge.scoring --experiment <id> [--artifacts-path ./docker/local-files/artifacts]`.
  **Doc and code disagree:** docstrings still say `data.scoring`.

## naming: LLM experiments

- `python -m bench.naming.runner --experiment <id> [--matrix thesis|benchmark] [--concurrency 5] [--run-id] [--dry-run] [-v]`;
  needs `OPENROUTER_API_KEY`. Matrices over tiers, -O levels and context levels L0–L2.
- `python -m bench.naming.results_store list | score <experiment_id> | score --all | report <experiment_id> [--run-id] | repair <experiment_id>`.
  Files: `$REFORGE_ARTIFACTS/results/llm/<exp>/results.jsonl` and `scored_results.jsonl`.

## harness: drivers for the MSVC experiments

| Folder | Purpose | Main entry |
|---|---|---|
| `matcher` | grade matcher runs, corrections, tables | `python -m bench.harness.matcher.grade_run <pair folder> --side dev\|heldback --experiment <id>` |
| `matcher_parity` | Python vs Rust byte parity (runs Python at `PYTHONHASHSEED=0`) | `python -m bench.harness.matcher_parity.parity_all <out root>` |
| `difftools` | Ghidra analysis, VT, BinDiff, ghidriff, seeded-cdlist, grading | `python -m bench.harness.difftools.run analyze\|vt\|bindiff\|ghidriff\|all-pairs` (reads `DT_LAB`, `DT_OUT`) |
| `checker` | proof-checker samples, runs, replays, planted faults, reports | `python -m bench.harness.checker.run <data> <set> [--workers 2] [--fuzz 50] ...` |
| `align` | MSVC alignment helpers (TU records → oracle_ts outputs, fold comparison, coverage) | `python -m bench.harness.align.build_ts_outputs --release R --config C --variant V` |
| `align` stage 4 (PE) | Ghidra decompile export from a packed Ghidra program of the analyst exe, then the existing analyzer | `python -m bench.harness.align.stage4_ghidra_pe --gzf G --pre-list F --diff-input-sha S --exe E --truth-exe T --work W [--heap-gb 3 --mem-gb 4]` |
| `align` stage 5 (PE) | Final join, gates and tiers for the three alignment views; v4 streams views, one process per view | `python -m bench.harness.align.stage5_tiers_v4 --align A --ghidra-dir G --inventory I --receipt R --exe-sha S --tag T --work W [--validate-against ...]` (older: `stage5_tiers_pe`, `stage5_tiers_v3`) |
| `align` checks | Invariants and step verdicts of a join v3 run; causes of AMBIGUOUS rows (read-only) | `python -m bench.harness.align.check_alignment --project P --inputs D`; `python -m bench.harness.align.ambiguity_v3 --inputs D --out O` |
| `align` Godot drivers | Night run with memory gate, watchdog and deadline | `godot_night.py`, `godot_stage5_v4.py` (one-off drivers with fixed dates: records, not tools) |
| `tooleval` | Ghidra/REA containers against lab truth | `adapters/images/compose.yaml` |
| `spike` | first Windows slice (build, dump, oracle, crosscheck, claims, grade) | `python -m bench.harness.spike.run_slice [--out] [--stages ...]` |
| `common` | memory-capped runs (Windows job objects), memory waits, judge launcher (`REFORGE_BENCH_PYTHON`) | – |

**Doc and code disagree.** `tooleval/README.md` points to `tooleval/compose.yaml` and to `/tooleval/grader/...` and
`/tooleval/driver/...`; these moved to `adapters/images/compose.yaml`, `funcjudge_gcc.grade` and
`adapters.ghidra_inventory.run_ghidra`. It says all settings have defaults; `LAB_SYNTHETIC` and `RESULTS_DIR` are
required. `difftools/run.py`'s docstring carries a workspace path. `stage4_ghidra_pe.py`'s docstring omits the
required `--diff-input-sha`.

## lab, controls, outcome

- `python -m bench.lab.openttd.run_pilot [--releases] [--configs] [--stages oracle totals claims crosscheck grade pairs summary] [--mem-need-mb] ...`
  OpenTTD truth pipeline. Summaries go to `$REFORGE_REPORTS/pilot_openttd` (its docstring says a workspace tables
  file: stale).
- `python -m bench.lab.godot.pipeline_godot [--releases] [--configs] [--stages oracle totals claims layout crosscheck mutation grade pairs] ...`
  Godot truth pipeline; for the overnight rest use `night_rest_godot.py`.
- `bench/controls/`: recall-control scripts in three parts (history strata, rename experiment, model-written set).
  Docstrings show script-style runs and cite a missing `run_strata.py`; run them with `-m` from the repo root.
- `python -m bench.outcome.outcome snapshot|run|intervention|all [--rva] [--modes control,poke,setting] [--release 15.3] [--config P] [--reps 5] ...`;
  output under `$REFORGE_LAB/outcome`. The `all` stage was never run end to end.

## datasets, metrics, results, reports

- `datasets` and `metrics`: loaders and DataFrame transforms split from the old `data/` module; no CLI.
  **Doc and code disagree:** `datasets/README.md` is titled "data" and lists modules that are not in the folder.
- `results/layout.py`: results root `$REFORGE_RESULTS`, truth root `$REFORGE_TRUTH`, hive-style `key=value` folders;
  `layout_v1.py` describes the published synthetic tree.
- `reports/paper_ac2026/`: scripts that reproduce the conference analyses from the data-v1.0 release
  (`repro_b3.py`, `repro_c2.py`, `c1_semantic.py`, `c1_diag.py`, each given the unzipped `local-files`), and `d1/`
  (Ghidra determinism). The README says to edit the `REPO` path in `d1_run.py`.
- `reports/thesis/`: thesis notebooks with stored outputs; some outputs contain absolute host paths, and some
  notebooks still call `http://localhost:8080`. **Doc and code disagree:** its README is titled "scripts" and points
  to `data/results/`.
