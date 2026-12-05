# adapters/

_Last verified: 2026-12-05_ against this tree. Sources: the code cited per section; `adapters/ghidra_decompile/analyzer_ghidra_decompile/LOCK.md` and `README.md`; `adapters/llm/README.md`; `adapters/images/compose.yaml`.

`adapters/` is glue to other people's tools (Ghidra, BinExport, BinDiff, Ghidra Version Tracking, ghidriff, an
LLM gateway, an outside RE agent). It never holds truth. Most adapters run inside Docker images defined in
`adapters/images/`.

| Adapter | Wraps | Used by |
|---|---|---|
| `ghidra_decompile` | Ghidra headless decompiler on stripped ELF (REFORGE stage 4) | `bench.pipeline ghidra-decompile`, `ghidra_inventory` |
| `ghidra_inventory` | Ghidra analysis + BinExport + saved project, function inventories | `bench/harness/difftools`, tool evaluation |
| `ghidra_vt` | Ghidra Version Tracking | `bench/harness/difftools` |
| `bindiff` | BinDiff 8 on BinExport files | `bench/harness/difftools` |
| `ghidriff` | ghidriff 1.0.0 (Version Tracking diff) | `bench/harness/difftools` |
| `llm` | OpenRouter chat API, prompt templates, top-k parser | `bench/naming` |
| `rea` | an outside agentic RE tool, graded through its JSON output | `bench/harness/tooleval` |
| `images` | Dockerfiles and compose file for the tool images | all of the above |

The proof checker's own container is in `toolbox/FuncProve_x64/docker/`, not here.

---

## ghidra_decompile (`analyzer_ghidra_decompile`)

**What.** Turns Ghidra's headless decompile of one stripped ELF into five files: `report.json`, `functions.jsonl`,
`variables.jsonl`, `cfg.jsonl`, `calls.jsonl`. `ANALYZER_VERSION v1`, `SCHEMA_VERSION 1.0`.
Binary verdicts ACCEPT/WARN/REJECT; function verdicts OK/WARN/FAIL (`policy/verdict.py`).

**Run.** Library call `run_ghidra_decompile(binary_path, profile, output_dir, raw_jsonl_path)`; from the command
line through the pipeline: `python -m bench.pipeline ghidra-decompile --optimization-level O0` (or
`ghidra-decompile-one`). Without a raw JSONL it runs `analyzeHeadless` inside the container `reforge-ghidra-worker`
(service `ghidra-worker` in `docker/docker-compose.yml`) with the post-script `ExportDecompJsonl.java`, 600 s timeout.

**Traps.**
- Ghidra's `body_end_va` is the **inclusive** last byte (`ExportDecompJsonl.java:101`); DWARF and PDB ranges are
  end-exclusive. The join must add one (fixed in join v1.3; see [bench.md](bench.md)).
- Host paths are mapped to the container through a `local-files/` path segment → `/files`.
- The per-function decompile timeout is hard-coded to 30 s in Java; the profile's `decompile_timeout` is not passed.
- The worker image is `blacktop/ghidra:latest`, **unpinned**.

**Doc and code disagree.** LOCK §4 lists reject/warn reasons (`GHIDRA_CRASH`, `GHIDRA_TIMEOUT`,
`NO_FUNCTIONS_FOUND`, `JSONL_PARSE_ERROR`, `GHIDRA_NONZERO_EXIT`, `MISSING_SECTIONS`) that do not exist in
`verdict.py`. LOCK §9.4 says `is_library_like` ORs `is_thunk`; the code ORs `is_import`. LOCK §9.3 promises an
18-name compiler-aux set with `__do_global_ctors_aux`; the code has 17 names without it. LOCK §10 describes
`inline_likely` as a small-size heuristic; the code needs a fat-function flag and size thresholds. LOCK §2 says
Ghidra ≥ 11.0; the image is `latest`. README's link to `../../ghidra_scripts/` should be `../ghidra_scripts/`.
`runner.py:6` still mentions "the API endpoint".

## ghidra_inventory

**What.** Stock-Ghidra analysis for tool evaluation and the diff tools.

| Script | Usage | Output |
|---|---|---|
| `run_ghidra.py` | `python -m adapters.ghidra_inventory.run_ghidra --list <file> --out <dir> [--no-ranges] [--force] [--set-option NAME=VALUE ...]` | per binary `raw.jsonl`, `body_ranges.jsonl`, `ghidra_decompile/`, `meta.json` |
| `analyze.sh` | `analyze.sh <build> <exe path in container>` | `functions.jsonl`, `program.BinExport`, `summary.json`, then `program.gzf`, `functions_final.jsonl` |
| `analyze_seeded.sh` | `analyze_seeded.sh <build> <exe> <seed file>` (labelled config seeded-cdlist) | as above plus `seed_result.json` |
| `listfuncs.sh` | `listfuncs.sh <build>` | re-lists functions from `program.gzf` |
| `heap.sh` | `heap.sh <GB> <script> [args...]` | runs a script with a patched Ghidra heap |
| `measure.py` | `python3 measure.py <meta.json> [k=v ...] -- <cmd>` | wall time, peak RSS, cgroup peak |

The `.sh` scripts expect the mounts made by `bench/harness/difftools/run.py` (image `reforge-difftools:1`).

**Traps.**
- **PDB analyzers are switched off** (`DisablePdbAnalyzers.java`) so Ghidra never reads truth.
- **BinExport promotes undefined code to functions** and that change is saved, so `functions_final.jsonl` is the
  inventory every tool works on.
- **Heap.** `analyzeHeadless` hard-codes `MAXMEM=2G` and ignores the environment; only `heap.sh` changes it. The
  difftools driver also passes `-e MAXMEM=...`, which has no effect.
- `ExportBodyRanges` writes inclusive ends, like the decompile exporter.
- `run_ghidra.py:4` cites the old `workers/...` path.

## ghidra_vt

`vt.sh <old build> <new build> <default|aggressive> <out dir>`: imports both saved projects without analysis, runs
Ghidra's `AutoVersionTrackingScript`, and dumps matches as RVAs with `DumpVTSession.java` → `matches.jsonl`.
`aggressive` applies `SetAggressiveVTOptions.java` (lower minimum length and correlator thresholds). VT needs a
large heap on big programs: the frozen 2 GB heap runs out of memory on game-like OpenTTD pairs; a larger heap is a
labelled config (`vt-heap8g`). `SetAggressiveVTOptions.java` cites a `../CONFIG.md` that is not in the repo.

## bindiff

`bindiff.sh <old> <new> <out> [noaddrnames]` runs BinDiff 8 with its shipped default configuration.
`neutralize_names.py <in.BinExport> <out.BinExport> <report.json>` replaces address-derived names
(`UndefinedFunction_<hex>`, `thunk_FUN_<hex>`) with zeros of the same length.

**Trap (address-name).** Without neutralising, BinDiff's name-hash step pairs functions that merely sit at the same
address, which inflates its results on builds with stable layout. Report "as shipped" and "names neutralised"
separately.

## ghidriff

`ghidriff.sh <old> <new> <out> <time limit s>` runs `gd_run.py` (ghidriff 1.0.0 `VersionTrackingDiff`,
`--no-symbols --no-threaded`, one worker) on the saved projects → `pre_decomp.jsonl`, `matches.jsonl`. A substitute
for Diaphora, which needs IDA Pro. `gd_run.py` cites a "CONFIG.md deviation 1" that is not in the repo.

## llm

`model_router.call_llm(...)` posts to the OpenRouter API (`https://openrouter.ai/api/v1`); the API key is a
parameter, no environment variable is read here. `prompt.render_prompt` does plain string replacement of
`{{ c_raw }}`, `{{ calls }}`, `{{ cfg_summary }}`, `{{ variables }}` in `prompt_templates/`.
`response_parser.parse_topk_response` keeps at most 3 names. The runner that calls these is `bench/naming/runner.py`.

**Doc and code disagree.** `adapters/llm/README.md` documents `python -m workers.llm.runner --api-base
http://localhost:8080`, results fetched from "the API", and Jinja2 templates. None of that exists any more.
Module docstrings still say `workers.llm`.

## rea

`python -m adapters.rea.run_rea --list <file> --out <dir> [--force]`: runs an outside agentic RE tool in two routes
(an unwind-range listing; one MCP stdio session per binary) and writes `unwind.json`, `overview.json`,
`procedures.json`, `evidence.jsonl.gz`, `functions.jsonl`, `meta.json`. The tool is a system under test graded
through its output, never a dependency.

## images

`adapters/images/compose.yaml` (project `reforge-tooleval`, `network_mode: none`): services `ghidra-12.0.3`,
`ghidra-12.2`, `rea`, `grade` (`python -m funcjudge_gcc.grade`). Requires `LAB_SYNTHETIC` and `RESULTS_DIR`.
`ghidra.Dockerfile` checks the Ghidra zip by SHA-256 and installs apt packages from a snapshot.
`difftools.Dockerfile` builds on the Ghidra 12.0.3 image and adds BinExport (built from a pinned commit),
BinDiff 8 and ghidriff 1.0.0:

```powershell
docker build -t reforge-difftools:1 - < adapters/images/difftools.Dockerfile
```

Stale comments: `difftools.Dockerfile:4` points to an old checkout path; `rea.Dockerfile:6` cites an untracked
`versions.env` (versions are in `compose.yaml`); `tooleval.requirements.txt:1` cites `workers/*`.
