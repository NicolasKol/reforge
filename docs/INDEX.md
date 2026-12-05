# Documentation index

_Last verified: 2026-12-05_ against this tree.

## Pages

| File | Content |
|---|---|
| [../README.md](../README.md) | what the repository is and how to start |
| [overview.md](overview.md) | reference: layout, commands, data folders and their environment variables, tests, known doc and code disagreements |
| [toolbox.md](toolbox.md) | FuncMatch_msvc, its Rust port, FuncProve_x64; the isolation rule |
| [adapters.md](adapters.md) | Ghidra decompile and inventory, Version Tracking, BinDiff, ghidriff, LLM gateway, an outside RE agent, images |
| [oracles.md](oracles.md) | DWARF, tree-sitter (C and C++) and PDB oracles; the source-to-binary joins |
| [targets.md](targets.md) | source programs; GCC and MSVC builders and their configurations |
| [bench.md](bench.md) | pipeline command line, FuncTier_gcc, FuncJudge_msvc and FuncJudge_gcc, NameJudge, naming, harnesses, lab, controls, outcome side, reports |
| [ui.md](ui.md) | the lab web page in `ui/`: build, data snapshot, publishing |
| [GLOSSARY.md](GLOSSARY.md) | every term the pages use, defined once |
| [INSPECTOR_BOX_CHEATSHEET.md](INSPECTOR_BOX_CHEATSHEET.md) | commands for inspecting a binary by hand in the inspector container (one stale line about MinIO; the example binary is not in the repo) |
| [MANUAL_ANALYSIS.md](MANUAL_ANALYSIS.md) | a generic guide to checking a DWARF alignment by hand |

## READMEs and scope contracts inside the tree

These moved with their code and were not rewritten. Where one disagrees with the code, the code wins and the page
named in the last column says what is true now.

| File | Status | Current description |
|---|---|---|
| `adapters/ghidra_decompile/analyzer_ghidra_decompile/README.md`, `LOCK.md` | scope contract, partly stale | [adapters.md](adapters.md) |
| `adapters/llm/README.md` | stale (describes the removed HTTP API) | [adapters.md](adapters.md) |
| `oracles/oracle_dwarf/README.md` | stale (HTTP usage) | [oracles.md](oracles.md) |
| `oracles/oracle_dwarf/LOCK.md` | scope contract (v0.1.2); `LOCK_v0.2.md` is an older delta | – |
| `oracles/oracle_ts/README.md` | stale | [oracles.md](oracles.md) |
| `oracles/oracle_ts/LOCK.md` | scope contract; its translation-unit gate text disagrees with the code | [oracles.md](oracles.md) |
| `oracles/join_dwarf_ts/README.md` | stale (wrong function name) | [oracles.md](oracles.md) |
| `oracles/join_dwarf_ts/LOCK.md` | scope contract; its endpoint section is stale | – |
| `bench/FuncTier_gcc/join_oracles_to_ghidra_decompile/README.md`, `LOCK.md` | current; LOCK v1.3 documents the inclusive-end fix | [bench.md](bench.md) |
| `bench/datasets/README.md` | stale (lists modules that are not in the folder) | [bench.md](bench.md) |
| `bench/harness/tooleval/README.md` | stale (old compose and grader paths) | [bench.md](bench.md), [adapters.md](adapters.md) |
| `bench/reports/paper_ac2026/README.md` | current | – |
| `bench/reports/thesis/README.md` | stale title and paths; see its first section for the state of the notebooks | [bench.md](bench.md) |
| `targets/binary/elf_x64_gcc/builder/README.md` | stale (says v1) | [targets.md](targets.md) |
| `targets/binary/elf_x64_gcc/builder/LOCK_v2.md` | scope contract; `LOCK.md` is v1 | – |
| `targets/source/c/README.md` | current, old title | – |
| `targets/source/model_written/COMMON.md`, `S1..S6_*.md` | specifications (input of a recall control) | [targets.md](targets.md) |
