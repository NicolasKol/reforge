# REFORGE

_Last verified: 2026-12-05_ against this tree. Sources: `pyproject.toml`, `targets/lab.py`, `tests/`, `docker/docker-compose.yml`.

## What REFORGE is

REFORGE builds **auditable ground truth** for reverse-engineering claims about compiled binaries and grades tools
and models against it. It started as a controlled lab: small C programs compiled with GCC at -O0..-O3, ground truth
from DWARF debug info and tree-sitter source parsing, a deterministic join with Ghidra's decompile, and
GOLD/SILVER/BRONZE confidence tiers for scoring LLM function names (conference paper, tag `paper-ac2026`).

The journal extension adds a Windows arm: C++ programs built with MSVC, truth from PDB files, a binary-to-binary
matcher, a proof checker, graded comparisons with BinDiff and Ghidra Version Tracking, and the alignment ported to
PDB/C++.

## Toolbox vs lab

| | `toolbox/` | everything else (lab side) |
|---|---|---|
| Holds | our own tools that work **without truth**: binaries in, claims or verdicts out | builders, oracles, joins, graders, harnesses, reports |
| Tools | FuncMatch_msvc (matcher, Python + Rust port), FuncProve_x64 (equivalence checker) | FuncJudge_msvc / FuncJudge_gcc (graders), FuncTier_gcc (tiers), NameJudge (name scores) |
| Rule | never imports from `oracles`, `bench`, `adapters`, `targets`; never names truth files | may use truth |

The rule is enforced by `tests/test_toolbox_isolation.py` (details in [toolbox.md](docs/toolbox.md)). Tools are named
for what they do, with a binary-type suffix (`_msvc`, `_gcc`, `_x64`); oracles keep `oracle_<source>` names.

## Layout

| Folder | Page | Content |
|---|---|---|
| `targets/` | [targets.md](docs/targets.md) | source programs and per-binary-type builders (ELF/GCC, PE/MSVC) |
| `oracles/` | [oracles.md](docs/oracles.md) | DWARF, PDB, tree-sitter (C and C++) oracles and their joins |
| `adapters/` | [adapters.md](docs/adapters.md) | glue to Ghidra, BinExport, BinDiff, VT, ghidriff, the LLM gateway, an outside RE agent; Docker images |
| `toolbox/` | [toolbox.md](docs/toolbox.md) | FuncMatch_msvc, its Rust port, FuncProve_x64 |
| `bench/` | [bench.md](docs/bench.md) | pipeline CLI, tiers, graders, name scoring, harnesses, lab pipelines, controls, outcome side, reports |
| `ui/` | [ui.md](docs/ui.md) | static read-only lab interface (C lab) |
| `tests/` | below | repo-wide guards |
| `docker/` | below | compose file for the C pipeline |
| `docs/` | [docs/INDEX.md](docs/INDEX.md) | these pages, the glossary and two inspection cheat sheets |

## How to run

Python 3.11 or newer. From the repo root:

```powershell
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest                      # testpaths and import roots come from pyproject.toml; about two minutes
python -m pytest --deselect tests/regression   # without the memory regression test: under half a minute
```

Import roots (`.`, `oracles`, `toolbox/FuncMatch_msvc`, `toolbox/FuncProve_x64`, `adapters/ghidra_decompile`,
`bench/FuncJudge_msvc`, `bench/FuncJudge_gcc`, `bench/NameJudge`, `bench/FuncTier_gcc`) are set for pytest only. For
command lines, either `pip install -e .` or put the roots on `PYTHONPATH`, then use `python -m`:

```powershell
$env:PYTHONPATH = ".;oracles;toolbox/FuncMatch_msvc;toolbox/FuncProve_x64;adapters/ghidra_decompile;bench/FuncJudge_msvc;bench/FuncJudge_gcc;bench/NameJudge;bench/FuncTier_gcc"
```

Main entry points (full options on each page):

| Job | Command |
|---|---|
| C pipeline stages 2–5 | `python -m bench.pipeline <stage> --optimization-level O0` |
| Score stored LLM predictions | `python -m bench.naming.results_store score --all` |
| Match two MSVC builds | `python -m funcmatch_msvc.run_loop <analyst_dir> <out_dir> --pairs OLD:NEW` |
| Check two functions for equivalence | `python -m funcprove_x64.checker_pe_v04 <spec.json> <record.json>` |
| Grade claims against PDB truth | `python -m funcjudge_msvc.grade_pilot grade <claims.jsonl>` |
| Build an OpenTTD stand-in | `python -m targets.binary.pe_x64_msvc.openttd.build_openttd --release 15.3 --config P` |

There is no server: the FastAPI layer was replaced by plain functions and command lines (commit `2769aba`);
`tests/test_no_server.py` guards this.

## Data roots (environment)

Resolved by `targets/lab.py` and a few modules. Nothing large, generated or binary is in git.

| Variable | Default | Points to |
|---|---|---|
| `REFORGE_ARTIFACTS` | `docker/local-files/artifacts` (relative to the working directory) | C pipeline tree (`synthetic/`, `results/`) |
| `REFORGE_LAB` | `lab-corpus` | MSVC lab root |
| `REFORGE_LAB_<NAME>` | `<REFORGE_LAB>/<name>` | one project, e.g. `REFORGE_LAB_OPENTTD` |
| `REFORGE_CONTROLS` | `<REFORGE_LAB>/controls` | recall controls |
| `REFORGE_REPORTS` | `reports` | report output |
| `REFORGE_SCRATCH` | `scratch` | large temporary output |
| `REFORGE_RESULTS`, `REFORGE_TRUTH` | `results`, `truth` | results layout (`bench/results/layout.py`) |
| `REFORGE_GRADER_WHO` | `unspecified` | label in grader logs |
| `REFORGE_MSVC_DIR` | highest installed toolset | MSVC toolset override |
| `REFORGE_BENCH_PYTHON` | current interpreter | Python for grader subprocesses |
| `FUNCMATCH_CACHE` | `./funcmatch_cache` | matcher extraction cache |
| `OPENROUTER_API_KEY` | – | LLM runner only |
| `PILOT_ALIGN_SCRATCH` | `<REFORGE_SCRATCH>/pilot_align` | scratch of the MSVC alignment stages |
| `REFORGE_CD_TOOLBOX` | – | test only: a checkout of the front end's source, to check the port against its pinned hashes |

Some modules set `REFORGE_LAB_OPENTTD` at import (renamed-build controls, the Godot compatibility shim): import
them only in their own process.

## Tests

| File | Guards |
|---|---|
| `tests/test_toolbox_isolation.py` | toolbox never imports or names truth |
| `tests/test_no_server.py` | no server, database or queue packages, ports or clients |
| `tests/test_imports_resolve.py` | every import of a repo module resolves |
| `tests/test_notebooks.py` | the notebooks' imports of repo modules resolve |
| `tests/regression/test_fold_groups.py` | memory bound of the PDB oracle on a large fold group |

## Versions and tags

| Tag | Meaning |
|---|---|
| `paper-ac2026` | code of the conference paper |
| `data-v1.0` | published data release |
| `errata-2026-11-27` | post-publication fixes (corrected numbers come from here) |

These tags are on the history before the lab rebuild. This tree starts from one commit; the steps of the
rebuild between `errata-2026-11-27` and that commit are not published.

## Doc and code disagree (repo level)

- **`docker/docker-compose.yml`** has services `pipeline`, `builder` (both behind profiles), `inspector-box` and
  `ghidra-worker`; no API service and no port 8080. Plain `docker compose up -d` starts only the last two. The
  Ghidra image is `blacktop/ghidra:latest` (unpinned). `.env.example` lists `EXPERIMENT_PREFIX`, which no code reads.
- **`requirements-lock.txt`** lists the environment the test suite and the reproduction checks ran in, without the
  server, database and queue packages the tree no longer uses. It does not cover the MSVC side or the checker.
- **`targets/lab.py:1`** says no file holds a machine path; `oracle_pdb` and `oracle_ts_cpp` hard-code Visual
  Studio and Windows Kits paths.
- Many READMEs, LOCK files and docstrings still say `workers/...`, `data/...`, "the API" or `python X.py`; each page
  lists the ones in its area.

## Not verified here

The commands on these pages were read from the code; they were not run for the documentation.
`tests/test_docs.py` checks that every repo path, module and environment variable the pages name exists.

Checked on 2026-12-05 in a fresh clone with new Python 3.14 environments on Windows: `pip install -r requirements.txt`,
`pip install -r requirements-lock.txt`, `pip install -e .` and `pip install -e toolbox/FuncMatch_msvc` all install, and
the test suite passes. Tests that need gcc, the published data under `docker/local-files/` or angr skip without them.
The Docker images were not rebuilt.

## Dependencies

Everything pipeline stages 2–5 import (`pyelftools`, `pydantic`, `tree-sitter`, `tree-sitter-c`) is pinned in every
`requirements.txt` to the versions the published artifacts were produced with; change them only together with a
re-run of those stages. Some `oracle_dwarf` tests compile fixtures and need a gcc that emits ELF (they skip
otherwise); others run the oracle in memory on the stored debug binaries under `docker/local-files/artifacts/synthetic`
and skip when that tree is absent.

## Published data

Download the [data-v1.0 release](https://github.com/NicolasKol/reforge/releases/tag/data-v1.0) and extract it into
`docker/local-files/`. The scripts in `bench/reports/paper_ac2026/` reproduce the conference analyses from it; no
model call is needed.

## Publication

> Nicolas Koller and Andreas U. Schmidt. *REFORGE: A Method for Benchmarking LLMs' Reverse
> Engineering Capabilities in Decompiled Binary Function Naming.* 23rd International
> Conference on Applied Computing 2026, Lisbon. [arXiv:2607.07738](https://arxiv.org/abs/2607.07738)

```bibtex
@inproceedings{koller2026reforge,
  title     = {{REFORGE}: A Method for Benchmarking {LLMs}' Reverse Engineering
               Capabilities in Decompiled Binary Function Naming},
  author    = {Koller, Nicolas and Schmidt, Andreas U.},
  booktitle = {Proceedings of the 23rd International Conference on Applied Computing},
  year      = {2026},
  note      = {arXiv:2607.07738}
}
```

## License

[MIT](LICENSE)
