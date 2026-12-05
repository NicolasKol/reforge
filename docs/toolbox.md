# toolbox/

_Last verified: 2026-12-05_ against this tree. Sources: the code cited per section; `tests/test_toolbox_isolation.py`; `toolbox/FuncMatch_msvc/MANIFEST.json`.

`toolbox/` holds only our own tools that run on a target **without truth**: binaries in, claims or verdicts out.
The grader (FuncJudge_msvc) is *not* here: it holds truth and lives in `bench/FuncJudge_msvc` (see
[bench.md](bench.md)).

**Isolation rule (enforced by `tests/test_toolbox_isolation.py`).** For each folder under `toolbox/`:
1. no import of `oracles`, `bench`, `adapters`, `targets`, `tests`, or of any oracle, judge or tier package;
2. no string constant (outside docstrings and the tool's own tests) containing `truth`, `.pdb`, `.map`,
   `oracle_functions`, `grader_log` or `dwarf`, except entries listed in the tool's own allow-list (`toolbox/FuncProve_x64/tests/truth_words_allowed.json`)
   (FuncProve_x64 may say `dwarf` in `checker.py`);
3. importing every module must open nothing in the repo outside the tool's folder (skipped if a third-party package
   is missing);
4. no Cargo path dependency outside the crate.

There is no README or LOCK.md inside any toolbox folder.

---

## FuncMatch_msvc: cross-build function matcher (Python)

**What it does.** Pairs the functions of two stripped MSVC x64 executables (for example two releases of one
program) and writes claims: "address A in the old build is address B in the new build", with the step and a
confidence class. Version 3.0.0. Output is stated byte-identical to `tool_loop-v2` (2026-12-02) at
`PYTHONHASHSEED=0` (`MANIFEST.json`).

**Inputs.** An analyst folder with one subfolder per build, `<release>_<config>/target.exe`. No PDB, no truth.

**Outputs** (per pair, under `<out>/<old>_<new>_<cfg>/`, `pair_<f1>__<f2>/` or `xcfg_<rel>_<c1>_<c2>/`):
`pairs.jsonl`, `claims_pairs_step.jsonl`, `claims_pairs_conf.jsonl`, `claims_fuzzy_curve.jsonl`,
`claims_pairs_noO_step.jsonl` (all steps but O), `claims_fuzzy_alone.jsonl`, `claims_keys.jsonl`,
`claims_keys_hash.jsonl`, `claims_names_<folder>.jsonl`, `run.json`. A claim is
`{binary_sha256, kind, address (RVA), value, route, attrs}`; pair claims carry `attrs.counterpart`.

**Steps** (`funcmatch_msvc/match.py:11-44`, default order `V H S T G I C D F O`):
V same virtual-slot name · H unique masked code hash · S same string set · T string used by exactly one function
on each side · G same vtable set · I same import set · C call-graph propagation · D data propagation · F fuzzy
weighted Jaccard over 3-grams, mutual best · O address order between neighbouring pairs (relies on link order).
Confidence classes GOLD/SILVER/BRONZE come from a per-step rule (`match.py:370-381`), not from REFORGE's tier gates.

**Run.**

```powershell
# matcher on a release pair, all configs found in the analyst folder
python -m funcmatch_msvc.run_loop <analyst_dir> <out_dir> --old 15.2 --new 15.3
# any two builds, explicitly
python -m funcmatch_msvc.run_loop <analyst_dir> <out_dir> --pairs 15.3_P:16.0-RC1_Pnoassert
# same release, two configurations
python -m funcmatch_msvc.run_loop <analyst_dir> <out_dir> --cross-config 15.3:P:noicf
# feature extraction only (cached)
python -m funcmatch_msvc.extract <target.exe> <cache_dir>
# vslot-name baseline front end on one build cell
python -m funcmatch_msvc.front.baseline <cell_dir>
```

Options of `run_loop`: `--configs`, `--old` (default 15.2), `--new` (15.3), `--cross-config REL:CFG1:CFG2,...`,
`--pairs OLD:NEW,...`, `--match-params '{json}'`, `--ident-params '{json}'`, `--cache` (default
`$FUNCMATCH_CACHE` or `./funcmatch_cache`). Entry point `funcmatch-msvc` after `pip install -e toolbox/FuncMatch_msvc` (the tool's own package, with its
pinned dependencies).
Run from the repo root so the import roots in the root `pyproject.toml` apply (or install the package).

**Limits and traps.**
- **Hash seed.** Step T iterates Python sets of strings, so output can depend on `PYTHONHASHSEED`. The tool does
  not set it; byte-identity holds at seed 0 and is enforced only by the parity harness
  (`bench/harness/matcher_parity/`). Run with `PYTHONHASHSEED=0` for reproducible output.
- **Cache.** Extraction caches are pickles named `<folder>_<sha12>.pkl`, `EXTRACT_VERSION = 5`; a cache with
  another version is re-extracted silently.
- **Tuning pair.** Defaults were tuned on OpenTTD 15.2_P → 15.3_P; results on that pair cannot rank the tool.
- **Order step O** carries most wrong pairs on changed code; `claims_pairs_noO_step.jsonl` is written for that reason.
- Dependencies are pinned in `MANIFEST.json` (capstone 5.0.7, pefile 2024.8.26, numpy 2.5.5);
  `toolbox/FuncMatch_msvc/tests/test_manifest.py` checks the hashes of the code files and defaults.

**Doc and code disagree** (code wins):
- `run_loop.py:4` shows `python run_loop.py` and `--cross-config P:noicf`; the module must be run with `-m` and the
  option needs `REL:CFG1:CFG2`.
- `run_loop.py:10` lists `claims_pairs.jsonl`; the code writes `claims_pairs_step.jsonl` and five more files not
  listed. `run_loop.py:7` refers to "the README layout"; there is no README.
- `extract.py:9` says `<cache>/<folder>.pkl`; the code writes `<folder>_<sha12>.pkl`. `extract.py:4-5` says the
  external front end is imported unchanged; it is now ported into `funcmatch_msvc.front`.
- `ident.py:7-17` documents seven key routes; the defaults also use `cref` and `tab`, and there is a `hash` route.

## FuncMatch_msvc/rs: Rust port of the matcher

**What it does.** Runs the same matcher steps on the Python extractor's caches, byte-identical to Python at
`PYTHONHASHSEED=0` on Windows, and much faster.

**Build and run.** No build instruction is in the repo. The parity harness expects
`rs/target/release/funcmatch_msvc.exe`, so:

```powershell
cd toolbox/FuncMatch_msvc/rs; cargo build --release
./target/release/funcmatch_msvc.exe <old.pkl> <new.pkl> <out_dir> [--variants full,noO,fuzzy_alone]
```

Edition 2024 (Rust 1.85 or newer; no toolchain file). Any other argument panics. `--strorder <x.pkl> <out.txt>`
is a check aid.

**Inputs/outputs.** Reads `extract.py` pickles with its own pickle reader (asserts `extract_version == 5`; an
unknown pickle opcode panics). Writes the six matcher files and `profile_rs.json`. It does **not** write keys,
names or `run.json`, and always uses default parameters (no `--match-params`).

**Traps.** Line endings are always CRLF, which matches Python only on Windows. Step T emulates CPython's string
hash at seed 0 (`pyset.rs`); `TOOL_LOOP_RS_T_ORDER=sorted` switches that off as a check. Parity is asserted
outside the toolbox, by `bench/harness/matcher_parity/parity_all.py`.

**Doc and code disagree.** `main.rs:1,9` calls the binary `tool_loop_rs` and "not a frozen tool"; the binary is
`funcmatch_msvc`, and `MANIFEST.json` pins the Rust file hashes. `pyset.rs:9` cites `py/check_strorder.py`; the
file is `bench/harness/matcher_parity/check_strorder.py`.

---

## FuncProve_x64: bounded equivalence checker

**What it does.** Decides whether two compiled x86-64 functions behave the same, using angr symbolic execution,
and returns a verdict with reasons. Package version 0.4.1. Three checkers, each with its own version string:

| Module | Front end | Version string |
|---|---|---|
| `funcprove_x64.checker` | ELF (GCC), prototype from the reference DWARF | `proof_check/0.3` |
| `funcprove_x64.checker_pe` | PE (MSVC) | `proof_check_pe/0.2` |
| `funcprove_x64.checker_pe_v04` | PE, equality modulo layout | `proof_check_pe/0.4` |

**Verdicts.** PROVED · BOUNDED (narrowed: cut by bound, in-bounds, address or string narrowing) · REFUTED (with a
witness) · GAVE_UP (budget, error, no completed path, solver timeout, vacuous: every path faults on both sides) ·
UNSUPPORTED (for example an unmodelled library call, `UNSUPPORTED(libc:<name>)`). The PE checkers cap PROVED to
BOUNDED when image pointers are normalised or image writes occur; 0.4 records `cap_reasons`.

**Inputs.** A JSON spec: `pair_id`, `sides.{A,B}` (`binary`, `addr`, and for ELF `imports`, `globals`, `objects`,
`streams`, `functions`), `proto` (ELF), `budget` (`time_s`, `explore_share`, `solver_timeout_ms`, `visit_bound`,
`mem_mb`, `max_states`, `addr_limit`). PE: `addr` is an absolute VA.

**Outputs.** One JSON record per pair; a line `pair_id verdict reason time_s` on stdout.

**Run** (no argparse; two positional arguments):

```powershell
python -m funcprove_x64.checker_pe_v04 <spec.json> <record_out.json>
```

The harness (`bench/harness/checker/run.py`) launches the same with `PYTHONPATH=toolbox/FuncProve_x64`.
Container: `toolbox/FuncProve_x64/docker/Dockerfile` (Debian trixie, gcc 14.2, binutils 2.44).

**Limits and traps.**
- PROVED is relative to the written definition: writable globals at their initial values, faults on both sides
  counted equal, library functions as models (OUTPUT, EXACT, EXACT(IEEE), UF, HEAP, EXIT). Never unconditional.
- Time limits are wall-clock, so counts move with machine load.
- Float returns are not compared on PE (xmm0 is never compared, `checker_pe.py:21`).
- Native replay cross-check (`replay.py`, `native/`) is Linux/ELF only (gcc, `LD_PRELOAD`, `$PROOF_NATIVE_DIR`,
  default `/tmp/proof_native`). There is no native cross-check for PE.
- Calling `check_pe()` directly skips the image-write cap that `main()` adds; use the module entry point.
- The Dockerfile installs `requirements.txt` (unpinned angr) rather than `requirements.lock` (angr 10.0.7,
  z3-solver 5.3.3.0, psutil 7.2.2).

**Doc and code disagree.** The docstrings show `python checker.py ...`; the modules import their package and must
run with `-m`. `checker.py:5-6` points to a README that does not exist. `checker_pe.py:1` says 0.1; the code says
0.2. `checker_pe_v04.py` cites `checker_pe_v03.py` and workspace reports not in the repo. `procs.py:3` says three
kinds of model and lists more; `procs.py:6` says `trace.py`, the file is `outtrace.py`. The Dockerfile mentions
tree-sitter for source mutation; no module imports it.
