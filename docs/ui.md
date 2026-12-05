# ui/

_Last verified: 2026-12-06_ against this tree. Sources: `ui/package.json`, `ui/vite.config.ts`, `ui/src/`, `ui/data/`.

**What.** The lab's web page: a static site with seven stations (Targets, Truth, Lab, Tools, Judgement, Proof,
Next) that walks through what was built, how truth is derived, what the tools did and how they were graded. It has
no backend. The page reads the JSON files in `ui/data/` and makes no request to any other host. The Lab station
runs its queries in the browser with DuckDB-WASM.

The published page is built from this folder and served by GitHub Pages from the `gh-pages` branch.

## Build and run

Node 24 (built with 24.14; other versions were not tried).

```bash
cd ui
npm ci
npm run dev        # local development server
npm run build      # type check, then a static dist/ (git-ignored)
npm run preview    # serve dist/ locally
npm run check      # the Lab's counts agree with the data files
```

The build uses a relative base path, so `dist/` works from any sub-path, for example under `/reforge/` on GitHub
Pages. The output is about 38 MB, of which 34 MB is the DuckDB engine.

## Data

`ui/data/` is a snapshot of 18 JSON files (2.6 MB). Vite copies them unchanged into the root of `dist/`.

| Files | Content |
|---|---|
| `lab_published.json`, `lab_corrected.json` | the function records of the 15 C test programs, as published and as corrected; the Lab's gate game works on these rows |
| `lab_openttd.json`, `lab_godot.json` | count tables of the same gates on the two C++ stand-ins |
| `targets.json`, `truth.json`, `pairs.json`, `tools.json`, `grades.json`, `coverage.json`, `seeded.json`, `godot.json`, `godot_run.json`, `judgement.json`, `proof.json`, `story.json`, `next.json` | the figures and texts of the other stations |
| `manifest.json` | hashes of the other files; the page does not load it |

The snapshot is exported from stored lab results that are not in this repository, so it cannot be rebuilt from the
tree. To change a number on the page, the export has to be run where the results live and the files replaced here.

## Publishing

```bash
cd ui && npm ci && npm run build
```

Then the content of `ui/dist/`, plus an empty `.nojekyll` file, is committed as the only content of the `gh-pages`
branch. GitHub Pages serves that branch.

## Limits

- Tested in a Chromium browser only. Safari, Firefox, touch input and reduced-motion settings were not tested.
- The field-test figures compare the matcher with a community address list for a commercial game. That is
  agreement, not accuracy; the page says so where the figures appear.
