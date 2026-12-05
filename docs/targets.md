# targets/

_Last verified: 2026-12-05_ against this tree. Sources: the code cited per section; `targets/source/refs.json`; the builders' `matrix.json`, `README.md` and `LOCK*.md`.

`targets/` holds what is reverse engineered: **source** programs (`targets/source/`) and the **binary** builders per
binary type (`targets/binary/<type>/`). `targets/lab.py` resolves the data roots (see the environment table in
[overview.md](overview.md)).

## targets/source

| Folder | Content | Used for |
|---|---|---|
| `c/test/t01..t15` | 15 synthetic C programs, each with a `manifest.json` (cross-file calls, macros, static duplicates, function pointers, recursion and inlining, switch parsers, loops, strings, libm, state machines, goto, anonymous aggregates, deep nesting) | REFORGE's controlled lab (conference paper), the proof-checker benchmark |
| `c/simple_programs` | 12 small C programs | Not part of the experiments |
| `cpp/t01_virtual..t07_vfold` | 7 small C++ programs (virtual calls, reflection, message tables, globals, strings, identical-code folding, virtual folding) | MSVC spike builds and PDB oracle tests |
| `model_written` | Specs only (`COMMON.md`, `S1..S6`, `SPEC_HASHES.txt`, `gen/make_v2_blob.py`); no code | Recall control: programs written by models from these specs |
| `refs.json` | Pinned upstream commits of the stand-in projects (OpenTTD 15.2, 15.3, 16.0-RC1; Godot 4.7.1, 4.7.2) | Builders |

Stand-in project sources are not in the repo; the builders check them out by these refs into the lab root.

**Doc and code disagree.** `c/README.md` is still titled "C-Programs" (the pre-renovation folder name).

## targets/binary/elf_x64_gcc (C, GCC, ELF)

**What.** Builds every C test program at -O0..-O3 in three variants: debug (`-g`), release, stripped
(`strip --strip-all`), 12 cells per program; also writes the preprocessed `.i` files the tree-sitter oracle reads.
Base flags `-std=c11 -Wno-error -fno-omit-frame-pointer -mno-omit-leaf-frame-pointer -no-pie`. GCC 12.2 in a
`python:3.11-slim` (Bookworm) image. Builder `builder_synth_v2`.

**Run.**

```powershell
python worker.py <job.json> ...          # in the builder container (docker compose --profile build)
python worker.py                          # every job in <ARTIFACTS_PATH>/build_jobs/
python worker.py --from-dir <src> --name <name> --category <cat> [--opt O0 O1 O2 O3]
```

Environment: `BUILDER_WORKSPACE` (default `/tmp/reforge_builds`), `ARTIFACTS_PATH` (default `/files/artifacts`).
Output: `<ARTIFACTS_PATH>/synthetic/<name>/...`. 120 s timeout per build.

**Doc and code disagree.** `builder/README.md` says `builder_synth_v1`, version 1.0.0; `worker.py` is
`builder_synth_v2` (see `LOCK_v2.md`). The Dockerfile comment still says "builder_synth_v1".

## targets/binary/pe_x64_msvc (C++, MSVC, PE + PDB)

Windows only; needs Visual Studio with the MSVC toolsets. The stand-in toolset is 14.51; the field target's toolset
14.44 cannot link OpenTTD with LTCG (internal compiler error), so 14.44 builds exist only without LTCG.

### build_msvc.py: small C++ programs, 32-cell matrix

`python -m targets.binary.pe_x64_msvc.build_msvc --out <dir> [--programs ...] [--cells ...] [--jobs N] [--repro-program t06_fold]`.
Cells: CRT md/mt × Od/O2 × /GL × /OPT:REF × /OPT:ICF = 32; primary cell `O2_gl1_ref1_icf1_md`. Base flags
`/std:c++20 /EHsc /GR /W3 /Z7 /Brepro`. Highest installed toolset unless `REFORGE_MSVC_DIR` is set.
**Trap:** a full run deletes `<out>/builds` first.
**Doc and code disagree:** the docstring says it reads `programs/<name>/*.cpp` next to the file; the code reads
`targets/source/cpp` (`programs/` holds only `matrix.json` and `hashes.json`).

### openttd/build_openttd.py: OpenTTD stand-in builds

`python -m targets.binary.pe_x64_msvc.openttd.build_openttd --release 15.3 --config P [--jobs 4] [--toolset 14.44] [--mem-gate ...]`

| Config | Meaning (from `CONFIGS`) |
|---|---|
| `P` | primary: `/O2 /Ob2`, LTCG on all project objects, `/OPT:REF,ICF` |
| `noltcg` | as P, link-time code generation off |
| `noicf` | as P, identical-code folding off |
| `Od` | as P, unoptimised (`/Od /Ob0`) |
| `Piltcg` | as P, linked with `/LTCG:INCREMENTAL` |
| `Pnogl1`, `Pcg1` | further P variants (see `CONFIGS`) |
| `Pnoassert` | as P, assertions off pinned (the 15.2/15.3 default) |
| `Piltcgnoassert` | as Piltcg, assertions off |
| `Piltcgnoassertnogs` | as Piltcgnoassert, stack-cookie checks off (`/GS-`) on OpenTTD's units |

A non-default toolset adds a `-msvc14.44` suffix to the build folder. Memory gates (`--mem-need-mb` and related)
wait for free memory before heavy steps.

**Traps.** No `/Brepro` for OpenTTD: a rebuild changes the binary hash, and the truth must be regenerated with it.
OpenTTD 16.0-RC1 turns assertions on by default; pair it with 15.3 only through a `noassert` config for a clean
source-change pair.

### godot/build_godot.py: Godot stand-in builds

`python -m targets.binary.pe_x64_msvc.godot.build_godot --release 4.7.2 --config P --target editor [...]`.
Configs `P`, `noltcg`, `Od`, `Piltcg`; targets `editor` and `template_release`. Toolsets 14.44 (default) and 14.51.
`godot/link_gate.py` is the linker SCons calls: it waits for free memory and swaps `/LTCG` for `/LTCG:INCREMENTAL`
under `Piltcg`. `REFORGE_GODOT_SCONS_JSON` is required by the SCons site file (set by the builder).

**Traps (all MSVC builders).** Docstrings show `python build_*.py`; the scripts import `targets.lab`, so run them
with `-m` from the repo root. `common/memwatch.py` sums memory machine-wide. Godot links need a lot of memory
(`LINK_NEED_PHYS_MB` 9000).
