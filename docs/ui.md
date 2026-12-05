# ui/

_Last verified: 2026-12-05_ against this tree. Sources: `ui/package.json`, `ui/datasets.config.json`, `ui/src/state/data.ts`, `ui/tools/*.py`, `ui/src/views/`.

**What.** A static, read-only web interface over the REFORGE pipeline artefacts of the C lab (package name
`reforge-lab`): views **Corpus**, **FunctionView**, **Gates**, **Metrics**, **Provenance**. It has no backend: it
fetches `data/index.json`, per-dataset bundles and `scores-index.json` from its own `public/data/` folder.

**Not this UI.** A newer lab UI prototype (stations Targets, Truth, Lab, Tools; DuckDB-WASM; shows the MSVC
results) is not in the repo yet. This page documents only what is in `ui/`.

## Run

Node 24 or newer.

```powershell
cd ui; npm install
npm run export -- [--config datasets.config.json] [--only <dataset>] [--out-dir <dir>] [--artifact-root <dir>]
npm run dev          # http://127.0.0.1:5173
npm run build        # type check, then a static dist/ (git-ignored)
npm run preview      # http://127.0.0.1:4173
npm test             # vitest
npm run rescore -- --dataset <name> [--data-dir ui/public/data] [--out-dir] [--repo] [--artifact-root] [--kind]
```

## Inputs and outputs

- **Datasets** (`datasets.config.json`): `published` reads `../docker/local-files/artifacts`; `fix-replay` reads the
  same root plus a replay overlay `data/replay/fix-branch-replay.json` (not tracked; the export stops with exit 2 if
  it is missing).
- `npm run export` writes the bundles the app reads; `public/data/` is not tracked.
- `tools/pickle_to_replay.py --pickle <file> --out <file>` turns a replay pickle into an overlay. Unpickling runs
  code: use only pickles you made.
- `tools/rescore.py` rescores stored predictions for the Metrics view (needs numpy, pandas, scipy;
  `REFORGE_LAB_PYTHON` picks the interpreter).

## Limits and traps

- **`npm run rescore` is broken on this branch.** `tools/rescore.py` imports `<repo>/data/scoring.py`, which moved
  to `bench/NameJudge/namejudge/scoring.py`; it stops with "does not exist".
- **The default export folder is probably refused.** The exporter refuses an output folder inside the git
  repository that holds the artefact root, and its default (`ui/public/data`) is inside this repository. The UI was
  written as a separate repository; give `--out-dir` a folder outside the repo, then copy or point the app to it.
  (Read from the code, not run.)
- `pickle_to_replay.py` cites a source script in the workspace that is not in the repo.
- The UI covers the C lab only; MSVC results are not wired in.
