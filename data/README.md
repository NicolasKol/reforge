# data

Evaluation schemas, metrics, and reproducible analysis notebooks for pipeline outputs.

## Purpose

Provides read-only Pydantic models for deserializing oracle artifacts, scoring functions for LLM predictions, and a suite of Jupyter notebooks that quantify pipeline behavior across multiple dimensions.

## Notebooks

| Notebook | Purpose |
|----------|---------|
| `PIPELINE_candidate_ambiguity.ipynb` | Measures alignment ambiguity (1:1, 1:N mappings) |
| `PIPELINE_counts.ipynb` | Function counts and verdict distributions across optimization levels |
| `PIPELINE_data_quality.ipynb` | Data completeness, missing fields, schema validation |
| `PIPELINE_decompiler_quality.ipynb` | Ghidra output quality metrics and proxy indicators |
| `PIPELINE_ghidra_yield.ipynb` | Decompiler yield (functions recovered vs expected) |
| `PIPELINE_opt_induced_uncertainty.ipynb` | Examines how optimization level affects ambiguity and verdict stability |
| `PIPELINE_transitions.ipynb` | Verdict transitions across build variants |

## Modules

- `schema.py` — Lightweight Pydantic models for oracle outputs
- `loader.py` — Loads experiment data from filesystem or API
- `scoring.py` — Token-based precision/recall/F1 for function name predictions
- `metrics.py` — Aggregated metrics and summary statistics
- `reporting.py` — Report generation helpers
- `binning.py` — Binning and grouping utilities
- `enums.py` — Shared enumerations
- `experiments.py` — Experiment configuration helpers
- `noise_lists.py` — Known noise patterns and exclusion lists
- `paths.py` — Path resolution utilities

## Scored results: do not mix generations

`scored_results.jsonl` files written before the post-publication fixes
(branch `fix/post-publication-errata`) and files scored afterwards are **not
comparable** and must never be combined in one analysis:

- `metadata.stable_key` changed. Old keys have an empty column slot
  (`t02…|…/arith.c|29||run_arith_tests`) and, for 43 rows, name another test
  case; new keys carry the column (`…|29|6|run_arith_tests`, `-1` when DWARF
  has none). Old and new keys never compare equal, so a mixed set silently
  loses its cross-optimization pairs.
- Old files contain 259 rows scored against an empty ground-truth name
  (Token F1 = 0 by construction) and 43 rows scored against another program's
  function. New scoring leaves a row without ground truth out and reports it
  (`unscorable_no_ground_truth`).
- `metadata.confidence_tier`, `overlap_ratio`, `bb_count`, `cyclomatic` are
  wrong or null in old files. Take tier and structure from
  `joined_functions.jsonl`.

The pipeline artifacts themselves say which generation they are:
`oracle_report.json` / `oracle_functions.json` carry `oracle_version`
(`v0.1` published, `v0.1.2` fixed) and `join_report.json` carries
`joiner_version` (`v1.2` published, `v1.3` fixed).

Re-score **every** experiment that enters an analysis after regenerating
`joined_functions.jsonl`. Every lookup is keyed on
`(test_case, opt, dwarf_function_id)`: a `dwarf_function_id` alone is a DIE
offset and repeats across binaries.

## Usage

```python
from data.loader import load_experiment
from data.scoring import score_experiment

exp = load_experiment("exp01_funcnaming_gpt4omini_gold_O0")
scored = score_experiment(exp.rows)
```
