# oracles/

_Last verified: 2026-12-05_ against this tree. Sources: the code cited per section; each oracle's `LOCK.md` and `README.md`; `pyproject.toml` (import roots).

An **oracle** reads one artefact that carries truth by construction (debug info or source) and writes per-function
records with a verdict and reason codes. A **join** aligns two oracles' records. Oracles keep `oracle_<source>`
names. `oracles/` is an import root, so packages import as `oracle_dwarf`, `oracle_pdb`, `join_dwarf_ts`, ...
For command lines, run from the repo root with `.` and `oracles` on `PYTHONPATH` (or install with `pip install -e .`,
which is untested).

| Package | Reads | Writes | Version strings |
|---|---|---|---|
| `oracle_dwarf` | debug ELF (GCC, -O0..-O3) | `oracle_report.json`, `oracle_functions.json` | `ORACLE_VERSION v0.1.2`, schema 0.3 |
| `oracle_ts` | preprocessed C `.i` files (tree-sitter-c) | `oracle_ts_report.json`, `oracle_ts_functions.json`, `extraction_recipes.json` | `v0`, schema 0.1 |
| `join_dwarf_ts` | the two above + `.i` files | `alignment_pairs.json`, `alignment_report.json` | `JOINER_VERSION v0`, schema 0.2 |
| `oracle_pdb` | PDB dump + executable (MSVC) | functions, publics, vtables, classes, fold groups, report | `v0.0.2-spike`, schema `0.3+pdb.1` |
| `oracle_ts_cpp` | MSVC `/P`-preprocessed C++ TUs (tree-sitter-cpp) | per-TU records | `align-msvc-v0.1.0` |
| `join_pdb_ts` | PDB line oracle + tree-sitter-cpp records | `alignment_pairs.json.gz`, report | profile `join-pdb-ts-v0` |
| `oracle_model` | – | read models and enums only | – |

Verdicts: oracles ACCEPT/WARN/REJECT (binary and function level); joins MATCH/AMBIGUOUS/NO_MATCH (plus tags such
as `PC_LINE_GAP`). The third join, oracles ↔ Ghidra decompile, lives in `bench/FuncTier_gcc` (see
[bench.md](bench.md)).

---

## oracle_dwarf (C/GCC truth)

**Run.** `python -m bench.pipeline oracle-dwarf --optimization-level O0` (walks `$REFORGE_ARTIFACTS/synthetic`), or
the library call `run_oracle(binary_path, profile, output_dir)`.

**Behaviour.** Ranges are half-open `[low, high)`. `DW_AT_abstract_origin` and `DW_AT_specification` are followed
(at most 8 hops) for name and declaration only, never for ranges; the abstract instance stays REJECT/MISSING_RANGE;
inlined subroutines are out of scope. Unreadable range lists fail the binary with `DWARF_PARSE_ERROR`.

**Traps.** pyelftools is pinned at 0.32; a newer version silently changed range-list handling in the past. Before v0.1.2 the concrete DIE of a partly inlined function entered nameless and was scored
against an empty name (errata B1).

**Doc and code disagree.** `README.md` documents `docker compose up api` and `POST http://localhost:8080/oracle/run`;
there is no `api` service and no HTTP layer. It calls LOCK.md "the v0 scope contract"; LOCK.md is v0.1/v0.1.2.
`LOCK_v0.2.md` is an older delta. `requirements.txt:2` cites `workers/oracle_dwarf/LOCK.md`.

## oracle_ts (C source truth)

**Run.** `python -m oracle_ts.runner <inputs.i ...> -o <dir> [-v]` (without `-o` nothing is written), or
`python -m bench.pipeline oracle-ts --optimization-level O0`. Pins: tree-sitter 0.25.2, tree-sitter-c 0.24.1.

**Trap (TU gate).** The code WARNs a translation unit unless its root is empty (`policy/verdict.py`, `gate_tu`); the
docs say REJECT on any parse error. The published C numbers come from the code rule. This is an open decision.

**Doc and code disagree.** README says "embedded in API". LOCK changelog v0.1.1 is not reflected in
`__version__ = 0.1.0`.

## join_dwarf_ts

**Run.** `python -m bench.pipeline join-dwarf-ts --optimization-level O0`, or
`run_join_from_paths(dwarf_dir, ts_dir, preprocess_dir, profile, output_dir)` which returns `(pairs, report)`.
Profile `join-dwarf-ts-v0`: overlap 0.7, epsilon 0.02, minimum 1 line. Joins through GCC `#line` markers;
`<built-in>`, `<command-line>` and system headers map to nothing.

**Doc and code disagree.** README shows `run_join_dwarf_ts(...)` returning `(report, pairs)`; that function does not
exist. LOCK.md documents an endpoint `POST /join/run`.

## oracle_pdb (MSVC truth)

**What.** Function records from a PDB, checked against the executable (RSDS GUID and age), with fold groups for
identical-code folding (`fold_groups: [{rva, function_ids}]`). RVAs, end-exclusive. REJECT reasons
`MISSING_RANGE`, `NO_LINE_ROWS_IN_RANGE`; WARN `MULTI_FILE_RANGE`, `NON_PROJECT_SOURCE_DOMINANT`, `NAME_MISSING`.
Binary REJECT `PDB_DOES_NOT_MATCH_EXECUTABLE` or `NO_FUNCTION_RECORDS`.

| Module | Usage |
|---|---|
| `oracle_pdb.oracle` | `python -m oracle_pdb.oracle <cell_dir> [--programs-dir targets/source/cpp]`; reads `<cell>/truth/pdb_raw.jsonl`, `build_receipt.json`, `<program>.exe` |
| `oracle_pdb.dump_all` | `--out <dir> [--jobs 6]`; builds `pdbdump.exe` against the DIA SDK (`msdia140.dll`) |
| `oracle_pdb.crosscheck` | `<cell_dir> --layout-dir <dir> [--programs-dir]` → `truth/crosscheck.json` |
| `oracle_pdb.mutation_check` | `<cell dir>...` (prints only) |
| `oracle_pdb.project.oracle_pilot` | `--release R --config C [--pdbdump] [--dll] [--redump]` (project scale, `v0.1.1-pilot`) |
| `oracle_pdb.project.control_totals` | `<truth dir>` → `truth/control_totals.json` |
| `oracle_pdb.lines` | `--release R --config C [--project P] [--raw FILE] [--out D]` (alignment stage 2a, `v0.2.0-align`) |

**Traps.**
- Windows only (DIA SDK). **Machine-specific defaults:** `oracle_pilot --dll` defaults to a Visual Studio 18
  Insiders path; `lines.py` and `oracle_pilot` hard-code the Windows Kits 10 path.
- Data root: `$REFORGE_LAB_OPENTTD` or `$REFORGE_LAB/openttd` (`targets/lab.py`); `project/godot_compat.py`
  repoints `REFORGE_LAB_OPENTTD` to the Godot lab. `REFORGE_DROP_RAW_DUMP` drops the raw dump after use.
- Frozen code: the project oracle and the fold-group output are checked byte-identical by
  `tests/regression/test_fold_groups.py` and the renovation reruns.

**Doc and code disagree.** `oracle.py`'s docstring lists five outputs; the code also writes `oracle_publics.json`.
It shows `python oracle_pdb/oracle.py`; the package import needs `-m` or `oracles` on the path. `lines.py`'s
docstring calls the file `oracle_pdb_lines.py` and lists `--no-line-rows-kind`, which has no argparse entry. Several
docstrings cite workspace reports not in the repo.

## oracle_ts_cpp and join_pdb_ts (MSVC source-to-binary alignment, stages 2b–3)

| Step | Usage |
|---|---|
| 2b preprocess + parse | `python -m oracle_ts_cpp.preprocess_ts --release R --config C [--project P] [--jobs 4] [--only N] [--sample N] [--work-root D]`: per TU `cl /P` → `.i` → tree-sitter-cpp → record, then the `.i` is deleted; writes `<scratch>/<rel>_<cfg>/tu/<stem>.json.gz` and `preprocess_receipt.json` |
| 2b outputs | `python -m bench.harness.align.build_ts_outputs ...` (variants such as `as_written`, `D_all_defs_lambdas`) |
| 3 join | `python -m join_pdb_ts.join_pdb_ts --release R --config C --variant V [--evidence line_rows\|line_rows_innermost] [--collapse-replicas] [--tag T] [--equivalence-sample N] [--nested] [--error-spans]` → `<truth>/<rel>/<cfg>/align-msvc-v0.1.0/join/<name>/alignment_pairs.json.gz` |
| 3 tags (v0.2.0) | `python -m join_pdb_ts.join_tagged --release R --config C` → `fold_groups.json`, `tu_gate.json` |
| analysis | `python -m join_pdb_ts.analyze --release R --config C --runs ... [--out] [--compare A B]` |

`join_pdb_ts` reuses `join_dwarf_ts`'s origin map, candidate scoring, verdicts, thresholds and schema unchanged,
scoring through an inverted index. `--nested` and `--error-spans` are the measured deviations D5 and D6.

**Traps.** **Hard-coded** `VS_ROOT` (Visual Studio 18 Insiders) and `SDK_ROOT` (Windows Kits 10) in
`oracle_ts_cpp/common.py:28-29`; scratch from `$PILOT_ALIGN_SCRATCH`. Path contract: lowercase with backslashes.
As written, only root-level `function_definition` nodes are extracted, which misses most C++ code (deviation D1).

**v0.3.0 chain.** `oracles/oracle_ts_cpp/project.py` holds what differs per stand-in (`get("openttd")`: CMake/Ninja, `/FC`;
`get("godot")`: SCons, `compile_commands.json`, relative `#line` paths resolved against the build tree).
`oracle_pdb/lines.py` streams (same output on OpenTTD, lower peak memory; I35). The one-pass join writes every
view (as written, D2, D1, D3, D4, D5, D6) with replicas scored once:

```powershell
python -m join_pdb_ts.join_v3 --project godot --release 4.7.2 --config P_editor --inputs <dir> --out <dir>
python -m join_pdb_ts.join_v3 --project openttd --release 15.3 --config P --inputs <v0.1.0 dir> --out <scratch> --compare-v2 <v0.2.0 alignment_pairs.json.gz>
```

On OpenTTD it equals v0.2.0 on every target (I35). Stage 4/5 drivers on PE: see [bench.md](bench.md).

## oracle_model

Read-only vocabulary (`enums.py`: oracle and alignment verdicts, including `NON_TARGET`) and pydantic read models
(`read_models.py`), split from the old `data/` module. Used by `bench/datasets`, `bench/metrics` and the notebooks.
No CLI.
