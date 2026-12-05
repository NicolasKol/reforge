# scripts

## State of these notebooks

These are the thesis notebooks with their stored outputs, kept as records. Six of them (`EXEC_builder_test`,
`EXEC_experiment_config`, `TEST_case_analysis`, `TEST_function_trajectories`, `TEST_thesis_analysis` and
`THESIS_FINAL/RESULTS_thesis_figures`) fetched their data from the HTTP API at `http://localhost:8080`. That API no
longer exists, so they cannot be re-executed as they are. The same data now comes from functions
(`bench/datasets/queries.py`, `bench/naming/results_store.py`) and from the stage command line
(`python -m bench.pipeline`). Stored outputs show the paths of the machine the notebooks ran on.

The rest of this page describes the layout before the renovation (`data/results/`, `scripts/`).

Experimental notebooks for ad-hoc analysis, testing, and thesis-specific evaluations.

## Notebooks

| Notebook | Purpose |
|----------|---------|
| `EXEC_builder_test.ipynb` | Execute builder pipeline programmatically |
| `EXEC_experiment_config.ipynb` | Execute experiment configuration and runs |
| `TEST_case_analysis.ipynb` | Individual test case deep-dive |
| `TEST_function_trajectories.ipynb` | Function behavior across optimization levels |
| `TEST_thesis_analysis.ipynb` | Thesis benchmark analysis and figure generation |

EXEC notebooks provide programmatic pipeline execution as an alternative to API calls via curl or browser. TEST notebooks are for exploratory analysis. For reproducible pipeline evaluation, see `data/results/PIPELINE_*.ipynb` notebooks.
