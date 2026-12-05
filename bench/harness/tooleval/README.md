# tooleval — score reverse-engineering tools against REFORGE's lab truth

Containers for Ghidra (any pinned release) and for REA (`rea-agents`), drivers
that run them on a list of lab binaries without network access, and a grader
that joins what each tool claims to the lab's ground truth.

Nothing here is used by the pipeline, and nothing here changes it:
`docker/docker-compose.yml`, the pipeline's Ghidra script and the stored
artifacts are read, never written.

## Run

From the repository root:

```
docker compose -f tooleval/compose.yaml build      # all images
docker compose -f tooleval/compose.yaml up         # analyse tooleval/binaries.txt with every arm, then grade
```

`up` starts four services: `ghidra-12.0.3`, `ghidra-12.2`, `rea` (in parallel)
and `grade` (after the three have finished). Each analysis is skipped if its
`meta.json` already exists, so `up` can be repeated.

Settings come from the environment; defaults are in `compose.yaml`:

| variable | meaning | default |
|---|---|---|
| `LAB_SYNTHETIC` | lab tree `<program>/<level>/{stripped,debug}/…`, mounted read-only | the 2026-11-27 re-run in the main checkout |
| `RESULTS_DIR` | the only writable folder | `reports/rea_eval/results` |
| `BINLIST` | list of binaries, relative to `tooleval/` | `binaries.txt` (60 stripped ELF) |
| `G122_VERSION`, `G122_BUILD_DATE`, `G122_SHA256`, `G122_JDK_IMAGE` | the "newer" Ghidra | 12.2 on JDK 25 |
| `G1203_*` | the "older" Ghidra | 12.0.3 on JDK 21 |
| `NODE_VERSION`, `NODE_SHA256`, `REA_VERSION`, `REA_INTEGRITY` | REA and its Node | 6.10.1 on Node 24.22.3 |
| `APT_SNAPSHOT` | snapshot.ubuntu.com timestamp for apt packages | `20261120T000000Z` |

Another Ghidra release is the same definition with other values, for example

```
G122_VERSION=12.1.4 G122_BUILD_DATE=20260921 \
G122_SHA256=ddac49f903da9d5bac833e5cc79395098b9c33cfd3279be5f31bd00387d2d4db \
G122_JDK_IMAGE=eclipse-temurin:21.0.10_7-jdk-noble@sha256:cfa5cae8f739b7b0113cd9410874718456b79a4f459e203aa0c5b6e7dcd1d7b2 \
docker compose -f tooleval/compose.yaml run --rm --no-deps ghidra-12.2
```

which builds `reforge-tooleval/ghidra:12.1.4` and writes to `<results>/ghidra-12.1.4/`.

Variant arms and other inputs (each writes to a folder of its own and leaves the default arms alone):

```
# stock Ghidra with one analysis option changed (not the pipeline's invocation)
docker compose -f tooleval/compose.yaml run --rm --no-deps ghidra-12.2 \
  python3 /tooleval/driver/run_ghidra.py --list /tooleval/binaries.txt \
  --out /results/ghidra-12.2-noEH --set-option "GCC Exception Handlers=false"

# REA with the same analyzer disabled
docker compose -f tooleval/compose.yaml run --rm --no-deps \
  -e "REA_GHIDRA_DISABLED_ANALYZERS=GCC Exception Handlers" rea \
  python3 /tooleval/driver/run_rea.py --list /tooleval/binaries.txt --out /results/rea-6.10.1-noEH

# grade another pair of Ghidra arms into another folder
docker compose -f tooleval/compose.yaml run --rm --no-deps grade \
  python3 /tooleval/grader/grade.py --list /tooleval/binaries.txt --results /results \
  --ghidra-old ghidra-12.2-noEH --out grade_noEH

# Windows PE: point LAB_SYNTHETIC at a tree <program>/<cell>/analyst/<program>.exe (no PDB in it),
# RESULTS_DIR at a folder that holds truth/<program>/<cell>/oracle_functions.json, BINLIST at binaries.win.txt,
# run the three arms, then
#   python3 /tooleval/grader/grade_pe.py --list /tooleval/binaries.win.txt --truth-root /results/truth --results /results
```

In Git Bash prefix commands that carry container paths with `MSYS_NO_PATHCONV=1`.

## What is where

```
compose.yaml                 services, pins, mounts (network_mode: none for every run)
docker/ghidra.Dockerfile     JDK image + Ghidra archive (SHA-256 checked) + the pipeline's script and worker
docker/rea.Dockerfile        + Node (SHA-256 checked) + rea-agents (npm integrity checked), update check off
ghidra_scripts/ExportBodyRanges.java   every body range per function (the pipeline's script keeps min/max only)
ghidra_scripts/ProbeAnalysisOptions.java   pre-script: print or set analysis options (variant arms only)
driver/run_ghidra.py         analyzeHeadless exactly as the pipeline invokes it, then the pipeline's worker
driver/run_rea.py            REA: unwind reader by CLI, Ghidra provider through one scripted MCP session per binary
driver/mcp_client.py         minimal MCP stdio client (no model)
grader/truth.py              truth per binary; half-open ranges; entry from the debug build's symbol table
grader/claims.py             neutral claim record + one adapter per tool output (the only place ends are converted)
grader/score.py              tool-agnostic scoring
grader/calls.py              direct call edges from objdump (secondary oracle for caller/callee labels)
grader/grade.py              tables, row files, checks
grader/grade_pe.py           the same inventory comparison for Windows PE with PDB truth
checks/compare_stored.py     does a Ghidra build reproduce the stored pipeline output?
checks/explain_misses.py     missed starts against how each function is referenced; the few cases tables only count
checks/probe_matching.py     feasibility probe for REA's cross-build function matching
binaries.txt, binaries.smoke.txt, binaries.win.txt
```

## Claim record

`<results>/grade/claims/<arm>/<program>__<level>.jsonl`, one JSON object per line:

| field | content |
|---|---|
| `binary_sha256` | SHA-256 of the analysed file; with `address` it is the join key |
| `kind` | `function` (a function starts at `address`; `ranges` is its extent if the tool states one) or `code_range` (the tool names a range of code without calling it a function) |
| `address` | integer virtual address |
| `ranges` | list of `[start, end)` pairs, **half-open**, or null |
| `value` | tool payload that is not a label (name, caller and callee lists) |
| `tool`, `tool_version`, `route` | who said it and how it was asked |
| `labels` | what the tool says about its own claim |

Address conventions (each checked on every record by the adapter, which aborts on a contradiction):
DWARF truth `high` is exclusive; Ghidra body ends are inclusive; REA body ends
through Ghidra are inclusive; REA unwind-range ends are exclusive.

## Results layout

```
<results>/ghidra-<v>/<program>/<level>/   raw.jsonl, body_ranges.jsonl, ghidra_decompile/ (the pipeline's five files), meta.json
<results>/rea-<v>/<program>/<level>/      unwind.json, overview.json, procedures.json, functions.jsonl, evidence.jsonl.gz, meta.json
<results>/grade/                           tables.md, checks.md, summary.json, truth_rows.csv, claim_rows.csv, diff_*.csv, call_rows.csv, claims/
```
