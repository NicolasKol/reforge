# REFORGE lab

A read-only, local interface for looking at REFORGE pipeline data: the corpus,
the eight confidence gates, single functions across `-O0`…`-O3`, and where a
dataset came from.

It reads exported JSON bundles from its own folder. It cannot upload programs,
run the pipeline, call a model or reach the network; fonts and all other assets
are bundled locally.

## In the repository

The branch of the pipeline repository carries what the app needs to run:
`npm install`, then `npm run dev`. Two folders are kept locally and are not on
the branch: `data/replay/` (the replay overlay, input to a new export) and
`gan-harness/` (notes from the build round).

Paths recorded in the exported files are relative to this folder. They describe
the layout the files were exported from: the lab as a sibling folder of the
pipeline repository (`../reforge`). A new export needs that layout and the
artifact tree, which is not under version control; the exporter refuses to
write into the repository that holds the artifact tree.

## Commands

Requirements: Node ≥ 24 (the exporter is TypeScript run directly by Node) and
npm. Python is needed only to convert a replay pickle.

```bash
npm install
```

Export the datasets listed in `datasets.config.json` to `public/data/`:

```bash
npm run export
```

Run the tests (they need the exported bundles; the parity tests are the acceptance bar):

```bash
npm test
```

Start the app on http://127.0.0.1:5173:

```bash
npm run dev
```

Other:

```bash
npm run typecheck
```

```bash
npm run build
```

```bash
npm run preview
```

### Exporter options

```bash
node tools/export-bundle.ts --only published
```

```bash
node tools/export-bundle.ts --only published --artifact-root D:/other/artifacts
```

`--config <file>` and `--out-dir <dir>` are also accepted. A root given with
`--artifact-root` is relative to where you run the command; roots in the config
are relative to the config file.

The exporter only reads its inputs. It stops with the offending path when a
file does not have the shape it expects (a joined row without exactly the 61
known fields, a verdict, match kind, tier or reject reason outside the
pipeline's enums, a duplicate function id, a missing or unknown joiner
version, two translation units whose `.i` files share a basename); things that
are worth knowing but not wrong are counted and written into the bundle's
provenance notes. Bundles are written through a temporary file, so an
interrupted export leaves the previous bundle intact.

On Windows, stop `npm run dev` before exporting: the dev server can keep
`public/data/index.json` open, and the export then fails on its last step with
`EPERM … rename index.json.tmp -> index.json` (the bundles are already written
by then, the index is not).

Exit codes: `0` everything exported, `1` the export failed, `2` a configured
dataset was skipped because its replay overlay is missing (the others are
exported and the index lists only what was written).

The exporter refuses, before writing anything, an `--out-dir` that lies inside
an artifact root or anywhere inside the git repository that holds it (paths
are resolved through junctions and symlinks first). It also refuses a
translation-unit name from the artifact tree that is not a plain file name,
so nothing outside the tree can be read into a bundle. `pickle_to_replay.py`
has no such guard: point its `--out` at `data/replay/` in this folder.

After changing what the exporter puts into a bundle, bump `EXPORTER_VERSION`
in `tools/exporter.ts` and export again; a test holds the bundles on disk to
the current version.

### The fix-branch replay dataset

Dataset two is not read from the artifact tree. It is an in-memory replay of
stages 2a → 3 → 5 with the fix branch
(`journal_work/review/scripts/fixbranch/replay.py`), stored as a pickle. The
converter turns such a pickle into a JSON overlay that replaces the joined rows
and the alignment when a bundle is exported; Ghidra output, Tree-sitter output
and sources still come from the artifact tree.

```bash
python tools/pickle_to_replay.py --pickle <replay.pkl> --out data/replay/fix-branch-replay.json
```

Use a Python that can unpickle the file (the review venv works:
`journal_work/review/.venv/Scripts/python.exe`). Unpickling executes code: only
convert pickles you produced yourself.

The overlay currently in `data/replay/` was converted from `final_pins.pkl`
(patched oracle run with the pinned pyelftools 0.32 / pydantic 2.12.5, stage 3
recomputed). That pickle sits in a session scratch directory that a reboot can
clear; the overlay JSON in this folder is the durable copy. If the overlay is
missing, `npm run export` skips the dataset, says so, and exits with code 2.

### Scores

Scores are computed in Python and exported next to the bundles; the app computes no statistic.

```bash
npm run rescore
```

runs `tools/rescore.py` for every dataset in `public/data/index.json` and writes
`public/data/<id>.scores.json` and `public/data/scores-index.json`. It needs a Python with
numpy, pandas and scipy. Set `REFORGE_LAB_PYTHON` to that interpreter (the review venv works:
`journal_work/review/.venv/Scripts/python.exe`), or run it directly:

```bash
<python> -B tools/rescore.py [--dataset <id>] [--out-dir <dir>] [--repo <pipeline repo>] [--artifact-root <dir>]
```

Run it again after every `npm run export`: a scores file records the generation time of the
bundle it belongs to, and the tests fail when the two differ.

Two kinds, chosen from the dataset kind:

- `stored-as-published` (published artifacts): the stored scores verbatim, with the tier of the
  experiment a prediction was collected in and the stored `metadata.stable_key`, as the thesis
  notebook used them, so the published figures reproduce. Nothing is corrected: 259 predictions
  scored against an empty name, 43 against another function's name, 43 wrong stable keys and
  41 wrong metadata tiers are counted in the file's notes.
- `rescored` (replay): each of the 4,837 stored predictions scored again with the pipeline
  scorer (`data/scoring.py`, imported from the pipeline repo, never copied) against the
  ground-truth name of the dataset's own row; tier and stable key are that row's. A prediction
  whose row has no name or no tier is listed under `unscorable`. Tiered functions without a
  stored prediction are listed under `missing_predictions`; no model is called.

The tool only reads the pipeline repo and the artifact tree, and refuses an output directory
inside either. It writes nothing unless the imported scorer reproduces every stored score from
the stored names (4,837 of 4,837; best-of-3 on 4,835 of 4,835) and the bundle's predictions
are the stored ones.

The statistics are ports of `RESULTS_thesis_figures.ipynb`, `TEST_thesis_analysis.ipynb` and
`TEST_case_analysis.ipynb`: percentile bootstrap with 10,000 resamples and seed 42, one-sided
Wilcoxon signed-rank, Holm over the seven models. Two paired cohorts are exported:
`all_levels` (the notebook's: a stable key present at all four levels) and `o0_o3` (present at
-O0 and -O3, as the paper's text says).

Schema and validator: `src/core/scores.ts`. Shares and rates are fractions, not percentages.
Join score rows to bundle rows by `key`; in the published dataset `stable_key` is the stored
key, not the bundle's.

## What is where

```
datasets.config.json     datasets: id, label, artifact root, replay overlay, limitation sentences
tools/exporter.ts        artifact tree (+ overlay) → bundle; pure library, tested on a fixture tree
tools/cli.ts             the CLI as a library (runExport → exit code); writes public/data/<id>.json and index.json
tools/export-bundle.ts   two-line entry point that node runs
tools/pickle_to_replay.py  replay pickle → overlay JSON
tools/rescore.py         bundle + stored scored_results.jsonl → <id>.scores.json and scores-index.json
src/core/scores.ts       scores schema and its runtime validator
data/replay/             replay overlays (input to the exporter; kept locally, not on the repository branch)
public/data/             exported bundles (generated; what the app loads)
src/core/bundle.ts       bundle schema, keys
src/core/gates.ts        the eight gates, match kind, tier, stage-3 verdict — one pure module
src/core/stats.ts        parity check, yield, failure matrix, tier transitions, function grouping
src/core/charts.ts       chart data: funnel, alignment points, ECDFs, tier trajectories, candidate ambiguity
src/core/metrics.ts      selectors over a scores file for the Metrics and Function views (no statistics)
src/state/scoresState.ts scores loading states: none exported, unusable, loaded
src/state/gateView.ts    Gates-view reducer and selectors (no React)
src/views/               Corpus, Gates, Function, Provenance, Metrics
src/components/          tier chips, gate strip, and the charts (hand-written SVG)
tests/                   gates, parity, gate-view state and readouts, chart numbers, scores, metrics selectors and scores states, exporter, CLI, routing and function grouping
gan-harness/             spec, rubric, evaluator feedback and generator state from the ECC build round (a record; not used by the app; kept locally, not on the repository branch)
```

Every dataset listed in `datasets.config.json` is required by the tests: a
missing bundle fails the suite with a message to run `npm run export`.

`npm run dev` binds to 127.0.0.1:5173 and refuses to start if that port is
taken (`strictPort`), so a second copy does not silently appear on another
port.

## The bundle

One JSON file per dataset, `schema_version: 1` (`src/core/bundle.ts`):

- `functions`: every `joined_functions.jsonl` row with its 61 stored fields
  under their pipeline names, plus `key` = `test_case|opt|dwarf_function_id`
  (unique) and `stable_key` = `test_case|decl_file|decl_line|decl_column|name`
  (lower-cased name; identity across levels).
- `alignment[key]`: the stage-3 entry — verdict, reasons and the full candidate
  list in stage-3 order — or a non-target marker.
- `decompiled[key]`: Ghidra's C for the joined function.
- `programs[]`: source files, and the Tree-sitter functions with their `.i`
  text and the source lines they map back to (through the GCC line markers,
  with the pipeline's own origin-map rules).
- `predictions.by_key[key][model]`: the names each model proposed, in the
  model's order (an empty answer keeps its rank as an empty string). No scores
  and no model-reported confidences.
- `provenance`: artifact root, pipeline repo commit/branch/dirty paths, replay
  source and hashes, versions found in the inputs, counts, generation time,
  exporter notes. `policy`: joiner version and the tier rule that goes with it.

Two things about keys that the data taught: the stable key is **not** unique
within a level (a `static inline` header function has one DWARF entry per
translation unit; declarations repeat per unit), and rows without a name have
no stable key at all. The Function view shows several entries per level side
by side and lists nameless rows on their own.

## The gate module

`src/core/gates.ts` mirrors `policy/verdict.py` (`classify_match_kind`,
`is_high_confidence`), `core/diagnostics.py` (`_assign_confidence_tier`) and
the stage-3 verdict (`select_best`, `detect_header_replication`, the verdict
block of `run_join`). Every constant is a parameter; `publishedParams()` holds
the pipeline's values.

`tests/parity.test.ts` requires that, at those values, the module reproduces
the stored `confidence_tier`, `is_high_confidence`, `hc_reject_reason`,
`ghidra_match_kind` and `align_verdict` for every row of every exported
dataset. The Provenance view runs the same check in the browser and prints the
result.

Adjustable in the Gates view: the gate-4 overlap ratio, the gate-3 candidate
maximum, the strong and weak address-join ratios, the stage-3 MATCH threshold
and near-tie epsilon, a switch per gate, and the v1.3 rule that a tier needs a
ground-truth name.

Under the gate-4 and gate-5 controls the view prints, computed from the rows,
the interval around the current value in which no tier changes and how many
rows change beyond each end (published data: gate 4 changes nothing anywhere
in (0.757576, 1]); under gate 5 also how many of the rows it alone rejects
are shorter than the smallest function it accepts (published: 37 of 39, under
11 bytes; replay: 0 of 2).

Not adjustable, because the inputs are not in the artifacts: the address-join
overlap itself and its near-tie rule (the Ghidra candidate list is not stored),
and eligibility for gold. The known join defect of the published artifacts is
therefore **not** corrected by any control here; the fix exists only as the
replay dataset.

Yield is shown under two denominators: rows eligible for gold at that level,
and the fixed inventory of distinct functions eligible at `-O0` (215), counted
once each.

## Charts

Six charts, redrawn from the analysis notebooks in the lab's own style. Their
numbers come from pure selectors in `src/core/charts.ts` (counts, shares and
empirical distribution functions only — no tests, no intervals, no quantile
methods); `tests/charts.test.ts` pins every number on both datasets. The
components are hand-written SVG in `src/components/`, without a chart library.

Gates view — these follow the controls and keep the published parameters
visible:

- **Confidence funnel** (`FunnelChart`): rows eligible for gold, then what is
  left after each gate in ladder order, per level and in total, with the rows
  each gate removed. A row leaves at its first failing gate that is switched
  on. A switched-off gate reads `off (n)`: it removes nothing, and `n` rows
  still in the funnel fail it. Ticks and a column show the published
  parameters once a setting is changed.
- **Alignment decision space** (`AlignmentScatter`): one mark per alignment
  pair, gap count (log scale of gap + 1) against overlap ratio. Shape is the
  level; fill and colour are the verdict under the current settings; a ring
  marks a verdict that differs from the published one. The 591 pairs at gap 0
  and ratio 1.0 are counted, not drawn. Marks are links into the Function view.
- **ECDF of overlap ratio** (`EcdfChart`): per level, with the stage-3 MATCH
  threshold and the share of pairs strictly below it.

Corpus view — stored tiers:

- **Tier transitions** (`TierTransitions`): -O0→-O1, -O1→-O2, -O2→-O3 as
  matrices over GOLD / SILVER / BRONZE / absent, and the ranked trajectory
  signatures; a cell or a signature lists its functions. Counting rule: a
  function is a stable key that carries a tier at one level at least; its
  state at a level is the tier of its row there; with several rows at a level
  the most frequent tier counts and, on equal counts, the higher one; absent
  means no row with a tier at that level. In both datasets 10 of the 215
  functions have more than one tiered row at a level and their rows always
  agree, so the rule decides nothing. Rows without a name have no stable key
  and are left out (published: 39 rows, 37 of them tiered; replay: none).
- **Candidate ambiguity** (`AmbiguityChart`): share of alignment pairs with
  one candidate, with several and the stage-3 reason
  `HEADER_REPLICATION_COLLISION`, and with several for other reasons — the
  rule of `PIPELINE_candidate_ambiguity.ipynb`.
- **Decompiler output on GOLD functions**: ECDFs of `placeholder_type_rate`
  and `insn_to_c_ratio` per level.

A level is told apart by colour and, never by colour alone, by a dash pattern
(lines) or a shape (points); the four level colours are in `src/styles.css`.

## Metrics view

Shows the scores file of the current dataset (see "Scores"). The view computes
no statistic: every mean, interval, p-value, count and ECDF step is read from
the file. `src/core/metrics.ts` selects, joins and orders; `tests/metrics.test.ts`
pins what it hands out on both datasets.

The scores index is read with the page, the scores file when the Metrics or the
Function view is opened; both are checked with the validators of
`src/core/scores.ts`. Three outcomes are told apart on the page: no scores
exported for the dataset, a scores file that cannot be used (the validator's
message is shown; scores made from another export of the bundle count as
unusable), and loaded. The navigation marks "Metrics" when the dataset has no
scores.

At the top: what the scores are (stored as published, or rescored), the counts
from the file's provenance, and the file's own notes. Then four panels, with
the models always in the order of their all-tier mean:

- **Model × level**: per model n, mean top-1 F1 with its interval, median,
  share above 0 and exact-match rate, and per level the mean, exact-match rate
  and n; a tier filter. Beside it the paired -O0 → -O3 difference with its
  interval on one axis around 0 (positive: worse at -O3), for the functions
  predicted at all four levels or at -O0 and -O3. The paired table always uses
  all tiers.
- **Per-function pairs**: F1 at -O0 against F1 at -O3, one panel per model,
  one mark per distinct pair of values with its area by the number of
  functions; same cohort switch. A mark lists its functions. A pair is
  resolved to a bundle row through the score rows (model, stable key, -O0 →
  `key`), never by comparing stable keys.
- **Top-k uplift**: the file's ECDF steps per model, one model in front, and
  the uplift table.
- **Per program**: mean top-1 and mean best-of-3 F1 per program, pooled or for
  one model.

The Function view shows, under each model's names, the top-1 and best-of-3 F1
of that answer, labelled as stored or rescored, and says where a stored score
was taken against an empty or another function's name.

## Not in this version

- Upload and pipeline execution (need Docker with GCC and Ghidra).
- Agreement statistics across models (such as Kendall's W) and the notebook's
  wider test family (Friedman, slopes) are not exported and not shown. Scores
  and the paired tests are: see "Scores" and "Metrics view".
- `cfg.jsonl`, `calls.jsonl`, `variables.jsonl` are not in the bundle; rows
  carry the per-function CFG numbers the join already copied.
- Prompt and response text of the model calls.

Nothing here is under version control; that decision is open.
