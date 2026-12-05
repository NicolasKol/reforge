# REFORGE

REFORGE is a lab for checking what reverse-engineering tools and language models say about compiled programs.

**Research journal.** My working journal for this project: current results, the assumptions behind them, and explanations that are easier to follow than the papers. Updated as the work goes on. https://nicolaskol.github.io/reforge/

The idea is simple. Build a program with debug information, so the truth about the binary is known: where each
function starts and ends, what it is called, which source lines it came from. Then strip the binary, give the
stripped copy to a tool or a model, and grade its answers against that truth. Every step writes files, so each
result can be traced back to the records it came from.

There are two arms:

- **C, GCC, Linux.** Small C programs built at -O0 to -O3. Truth comes from DWARF debug info and from parsing the
  source; Ghidra decompiles the stripped binary; functions the three views agree on get a GOLD, SILVER or BRONZE
  tier. This is the pipeline used to score LLM function naming.
- **C++, MSVC, Windows.** Larger programs (OpenTTD and Godot as stand-ins). Truth comes from PDB files. This arm
  holds a matcher that pairs the functions of two builds, a checker that tries to prove two compiled functions
  equivalent, and graders that score both.

## What is where

| Folder | Content |
|---|---|
| `targets/` | the programs under study and the scripts that build them |
| `oracles/` | code that reads truth from debug info and source |
| `toolbox/` | our own tools: `FuncMatch_msvc` (matcher, with a Rust port) and `FuncProve_x64` (equivalence checker) |
| `adapters/` | glue to other tools: Ghidra, BinDiff, Version Tracking, ghidriff, an LLM gateway |
| `bench/` | everything that uses truth: the pipeline command line, tiers, graders, experiment drivers, reports |
| `ui/` | the lab's web page: what was built, how truth is derived, what the tools did and how they were graded |
| `docs/` | one page per folder, a glossary and an index |

One rule holds the tree together: nothing in `toolbox/` may read truth or import from the folders that do. A tool
only ever sees what an analyst would see. `tests/test_toolbox_isolation.py` enforces it.

## Getting started

You need Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
python -m pytest
```

The full test run takes about two minutes. Tests that need gcc, the published data or angr skip when those are
missing.

A few commands to get a feel for it:

```bash
# one stage of the C pipeline
python -m bench.pipeline oracle-dwarf --optimization-level O0

# score stored model predictions again
python -m bench.naming.results_store score --all

# pair the functions of two MSVC builds
python -m funcmatch_msvc.run_loop <analyst_dir> <out_dir> --pairs OLD:NEW
```

There is no server and no database. Each command reads files and writes files.

## Data

No binaries, results or other large files are in git. The code finds them through a few environment variables.
Two cover most uses:

- `REFORGE_ARTIFACTS`: the C pipeline's data. Default `docker/local-files/artifacts`.
- `REFORGE_LAB`: the builds and truth of the MSVC arm. Default `lab-corpus`.

To get the published C data, download the
[data-v1.0 release](https://github.com/NicolasKol/reforge/releases/tag/data-v1.0) and extract it into
`docker/local-files/`. The full list of settings is in [docs/overview.md](docs/overview.md).

## Documentation

Start with [docs/INDEX.md](docs/INDEX.md). Each top-level folder has its own page with commands, inputs, outputs
and known traps, and [docs/GLOSSARY.md](docs/GLOSSARY.md) defines the terms.

## Publication

The C arm was first described in:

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

The original notebooks behind the pipeline statistics and the figures are in `bench/reports/thesis/`, with their
outputs as they were produced. They are kept as records and do not run against this tree as they are. Scripts that
reproduce the paper's analyses from the data release are in `bench/reports/paper_ac2026/`.

The code as it stood for the paper is at the tag `paper-ac2026`. The same code with the corrections made after
publication is at `errata-2026-11-27`.

## License

[MIT](LICENSE)
