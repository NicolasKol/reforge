# Reforge

A modular pipeline for controlled reverse engineering experiments. Reforge compiles synthetic C programs into ELF binaries under a defined build matrix, extracts DWARF-based ground truth, decompiles stripped variants, and evaluates LLM-generated source recovery against that ground truth.

## Overview

The system is composed of domain-specific workers coordinated through a FastAPI orchestration layer:

| Component | Role |
|-----------|------|
| **API** (`app/`) | HTTP interface; routes requests to workers |
| **Builder** (`workers/builder/`) | Compiles C source to ELF across optimization levels and variants (debug, release, stripped) |
| **Oracle TS** (`workers/oracle_ts/`) | Parses preprocessed C translation units with tree-sitter; indexes functions and structural nodes |
| **Oracle DWARF** (`workers/oracle_dwarf/`) | Extracts function boundaries, line mappings, and per-function verdicts from debug DWARF info |
| **Join DWARF-TS** (`workers/join_dwarf_ts/`) | Aligns DWARF and tree-sitter function inventories using GCC line directives |
| **Analyzer Ghidra Decompile** (`workers/analyzer_ghidra_decompile/`) | Headless decompilation of stripped binaries; extracts CFG, calls, variables, and function metadata |
| **Join Oracles to Ghidra** (`workers/join_oracles_to_ghidra_decompile/`) | Merges oracle outputs with Ghidra decompilation to construct experiment substrate |
| **LLM** (`workers/llm/`) | Async experiment runner for LLM-assisted function naming and source recovery |
| **Data Module** (`data/`) | Evaluation schemas, scoring functions, and reproducible analysis notebooks |


## Quick Start

### Local Development Setup

Requires **Python 3.11+**.

```bash
# Create and activate virtual environment
python -m venv .venv

# Linux / macOS
source .venv/bin/activate

# Windows (PowerShell)
Set-ExecutionPolicy -ExecutionPolicy Bypass -Scope Process
.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt

# Run tests
python -m pytest data/tests/ app/tests/ workers/ -q
```

A pinned lockfile (`requirements-lock.txt`) is available for reproducible installs.
Everything pipeline stages 2–5 import (`pyelftools`, `pydantic`, `tree-sitter`,
`tree-sitter-c`) is pinned in every `requirements.txt` to the versions the published
artifacts were produced with; change them only together with a re-run of those stages.

Some `oracle_dwarf` tests compile fixtures and need a gcc that emits ELF (they skip
otherwise); others run the oracle in memory on the stored debug binaries under
`docker/local-files/artifacts/synthetic` and skip when that tree is absent.

### Pre-built Data (no LLM calls needed)

Download the [data-v1.0 release](https://github.com/NicolasKol/reforge/releases/tag/data-v1.0), extract into `docker/local-files/`, and run the notebooks directly.

### Docker (full pipeline)

```bash
cp docker/.env.example docker/.env   # edit with your credentials
cd docker
docker compose up -d
curl http://localhost:8080/health
```

API documentation is available at `http://localhost:8080/docs`.

## Structure

- `app/` — FastAPI orchestration layer ([README](app/README.md))
- `workers/` — Domain-specific processing workers (each with README and LOCK.md)
- `data/` — Evaluation module with notebooks ([README](data/README.md))
- `C-Programs/` — Synthetic test programs ([README](C-Programs/README.md))
- `scripts/` — Notebooks to help run the pipeline and Experimental notebooks ([README](scripts/README.md))
- `docker/` — Docker Compose configuration

## Evaluation Notebooks

The `data/results/` directory contains reproducible pipeline evaluation notebooks:

- **PIPELINE_candidate_ambiguity** — Alignment ambiguity 
- **PIPELINE_counts** — Function counts and verdict distributions
- **PIPELINE_data_quality** — Data completeness and schema validation
- **PIPELINE_decompiler_quality** — Ghidra output quality metrics
- **PIPELINE_ghidra_yield** — Decompiler yield analysis
- **PIPELINE_opt_induced_uncertainty** — Optimization effects on ambiguity and stability
- **PIPELINE_transitions** — Verdict transitions across build variants

Test notebooks to investigate join criteria: `data/results/join_health`


Notebook with selected Thesis Figures: `data/results/THESIS_FINAL`

Standalone scripts reproducing the camera-ready paper analyses (§4.3/Figure 4 and §4.4) against the data-v1.0 release: [`data/results/paper_camera_ready`](data/results/paper_camera_ready/README.md)


See [data/README.md](data/README.md) for details.

## Scope and Contracts

Each worker defines its own scope lock (`LOCK.md`) specifying supported inputs, outputs, non-goals, and extension points. Refer to those files and per-worker READMEs for implementation details.

## Publication

This pipeline and the data-v1.0 release underpin:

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

## Acknowledgements

Part of thesis research on LLM-assisted binary analysis.
