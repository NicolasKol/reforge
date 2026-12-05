# Glossary

_Last verified: 2026-12-05_ against this tree. Sources: the code (verdict and grade vocabularies, build configurations, matcher steps).

Terms are defined once here; the other pages use them without re-defining.

## Project and repo

| Term | Meaning |
|---|---|
| REFORGE | The pipeline and lab for auditable ground truth in reverse engineering; first published for LLM function naming on stripped C binaries |
| Toolbox | `toolbox/`: our own tools that work without truth (FuncMatch_msvc, FuncProve_x64) |
| Lab / lab side | Everything that builds, holds or uses truth: targets, oracles, graders, harnesses (`bench/`) |
| Adapter | Glue to another party's tool (Ghidra, BinDiff, ...), in `adapters/` |
| Oracle | A component that reads an artefact carrying truth by construction (debug info, source) and writes per-function records with verdicts |
| Join | Alignment of two oracles' records (DWARF↔source, PDB↔source, oracles↔decompiler) |
| Truth plane | The set of truth records for a build (here: PDB oracle output), kept apart from what tools see |
| Analyst copy | The stripped binary a tool is allowed to see (no PDB, no truth) |
| Grader | The truth-holding component that answers whether a claim is right (FuncJudge_msvc, FuncJudge_gcc) |
| Grader consultation | One logged question to the grader |
| Claim | A statement a tool makes about a binary, e.g. "old address A is new address B", with a route and attributes |
| Frozen | A config, code version or record that must not change; later changes become new labelled versions |
| Labelled config | A config added after freezing (e.g. `vt-heap8g`, `seeded-cdlist`), always reported beside the frozen one |
| Pre-registration | Predictions and rules written down before the data exist |
| Tuning (dev) pair | The build pair a tool was tuned on; it cannot rank that tool |
| Held-back / held-out | Pairs or projects not used for tuning; a held-out project (Godot) is a whole new program |
| Stand-in | An open-source program built like a target so its truth can be known (OpenTTD, Godot) |
| Target | The binary a tool is meant for in practice; may have no truth |

## Binaries and builds

| Term | Meaning |
|---|---|
| DWARF | Debug-info format of GCC/ELF binaries |
| PDB | Microsoft's debug-info file for PE binaries |
| PE / ELF | Executable formats of Windows / Linux |
| MSVC | Microsoft's C++ compiler; toolset versions 14.44 (the target's) and 14.51 (the stand-ins') |
| RVA | Address relative to the image base (PE) |
| TU | Translation unit: one preprocessed source file as the compiler sees it |
| LTCG | Link-time code generation (`/GL`, `/LTCG`); `/LTCG:INCREMENTAL` is the incremental form |
| ICF | Identical-code folding (`/OPT:ICF`): identical function bodies share one address |
| Fold group | The functions that share one address after ICF |
| Funclet | A compiler-made piece of a function, e.g. an exception clean-up handler |
| Thunk | A tiny function that only jumps to another |
| vslot / vtable | A virtual-function slot in a class's table of virtual functions |
| `.pdata` | The PE exception table listing function start and end addresses |
| /GS | MSVC stack-cookie checks |
| Configs P, noltcg, noicf, Od, Piltcg, Pnoassert, Piltcgnoassert, Piltcgnoassertnogs | OpenTTD build configurations: primary (`/O2`, LTCG, REF+ICF); and P with LTCG off, ICF off, unoptimised, incremental LTCG, assertions off, both, both plus `/GS-` |
| P_editor | Godot's editor target in config P |
| -O0..-O3 | GCC optimisation levels |

## Verdicts, grades and tiers

| Term | Meaning |
|---|---|
| ACCEPT / WARN / REJECT | Oracle verdicts on a binary or function |
| MATCH / AMBIGUOUS / NO_MATCH | Join verdicts (source ↔ binary alignment) |
| NON_TARGET | Alignment verdict for records outside the join's scope |
| D1–D6 | The six measured changes to the C pipeline's source side for C++: nested definitions (D1), C++ names (D2), lambdas (D3), header copies as one candidate (D4), enclosing definition not a rival (D5), parse-error spans not rivals (D6) |
| Alignment views | `as_written` (all rules as coded for C), `final_full` (D1–D6, every header copy counted as a candidate), `final_selection` (D1–D6, header copies counted once) |
| GOLD / SILVER / BRONZE (REFORGE tiers) | Confidence tiers from the final join: GOLD passes all high-confidence gates; SILVER joined strongly and eligible; BRONZE joined weakly or not eligible |
| GOLD / SILVER / BRONZE (matcher classes) | The matcher's own confidence classes per step; **not** the same as REFORGE tiers |
| High-confidence gates | The ordered checks for GOLD (oracle ACCEPT, unique MATCH, overlap ≥ 0.95, strong join, not noise, CFG size, no fatal warning) |
| High-confidence yield | Share of eligible functions that reach GOLD at a given -O level |
| RIGHT_PAIR / WRONG_PAIR / NO_COUNTERPART (NC) | Grades of a pair claim: correct, wrong, or the claimed function has no counterpart in the other build |
| Strict / loose identity | Two ways to decide whether two functions are "the same" across a source change; give a range |
| Not right | WRONG plus NC (strict) or the loose equivalent |
| Corrected wrong rate | (WRONG + NC) / (RIGHT + WRONG + NC) on same-source pairs, both directions |
| Coverage | Share of the grader's denominator (or of all true starts) that a tool claims |
| PROVED | Equal for all inputs, with writable globals at their initial values and faults on both sides counted equal (checker definition) |
| BOUNDED | Equal on all paths explored within bounds, or with narrowed values; not "the same" |
| REFUTED | A concrete input where the two functions differ (a witness) |
| GAVE_UP / UNSUPPORTED | No verdict within budget / an unmodelled feature |
| Initial image | The program's start-up memory; PROVED records that read writable globals hold only for it |
| Vacuous proof | Every explored path faults on both sides; refused as evidence |
| Planted fault | A deliberate behaviour change inserted to test whether PROVED lets it through |
| Escape rate | Share of planted faults the checker still PROVES |

## Matcher

| Term | Meaning |
|---|---|
| FuncMatch_msvc | The binary-to-binary matcher (Python; Rust port in `rs/`) |
| Steps V H S T G I C D F O | vslot name · unique masked code hash · string set · unique string · vtable set · import set · call-graph propagation · data propagation · fuzzy similarity · address order |
| Order step (O) | Pairs functions by address order between already-paired neighbours; relies on link order |
| Identity keys | The matcher's key-only route (no propagation, no order) |
| vslot baseline | Pairing by virtual-slot names only, a floor |
| Same-address rule | Pairing functions at the same address, a floor |
| Masked code hash | Hash of a function's instructions with addresses masked |
| seeded-cdlist | Labelled config: Ghidra seeded with the matcher's function-start list |

## Evaluation and statistics

| Term | Meaning |
|---|---|
| Token F1 | Overlap of name tokens between prediction and truth (precision/recall harmonic mean) |
| Paired comparison | Same functions compared across -O levels |
| Holm adjustment | Correction of p-values for multiple tests |
| Kendall's W | Agreement of model rankings, tie-corrected |
| Recall controls | Checks that a model is not just remembering training data: unseen strata, renamed build, model-written programs |
| Outcome side | Truth by marked actions observed in a running program |

## Tools of other parties

| Term | Meaning |
|---|---|
| Ghidra | NSA's reverse-engineering suite; used headless (12.0.3, 12.2) |
| BinExport / BinDiff | Exporter and binary diffing tool (BinDiff 8) |
| VT | Ghidra Version Tracking |
| ghidriff | A Ghidra-based diffing tool, used as a substitute for Diaphora (which needs IDA Pro) |
| angr | Binary analysis framework used by FuncProve_x64 |
| tree-sitter | Incremental parser; C and C++ grammars give the source oracles |
| DIA SDK | Microsoft's PDB reading library |
| Front end (matcher) | The PE function-start and vslot-name extractor, ported into `funcmatch_msvc.front` from an external project pinned by hash in `MANIFEST.json` |
