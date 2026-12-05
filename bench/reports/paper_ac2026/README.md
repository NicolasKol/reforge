# Camera-ready reproduction scripts

Reproduces the camera-ready analyses of *REFORGE: A Method for Benchmarking LLMs' Reverse
Engineering Capabilities in Decompiled Binary Function Naming* (23rd International Conference
on Applied Computing 2026; [arXiv:2607.07738](https://arxiv.org/abs/2607.07738)) against the
[data-v1.0 release](https://github.com/NicolasKol/reforge/releases/tag/data-v1.0).

| File | Reproduces |
|------|------------|
| `repro_b3.py` | §4.3 per-tier structural characterization + Figure 4 numbers |
| `repro_c2.py` | §4.4 shortlist re-ranker lower-bound analysis (self-validates against stored scores) |
| `c2_results.csv` | Per-prediction results of the re-ranker analysis (archive) |
| `c1_semantic.py` | §4.3 semantic-similarity re-scoring (embedding cosine vs Token F1, random-pair baselined) |
| `c1_semantic_results.csv` | Per-prediction semantic scores (3 metric variants × rank-1/best-of-3) |
| `c1_semantic_summary.json` | Aggregate semantic-metric results (baselines, per-model table) |
| `c1_diag.py` | **AUC figures cited in §4.3** (0.64 / 0.66 / 0.78) + the whitening variant + probe pairs |
| `c1_diag_summary.json` | AUC results (the whitening transform exists only here, not in `c1_semantic.py`) |
| `d1/` | §3.1 footnote: Ghidra determinism evidence — see below |

**Reading `c1_semantic_summary.json`:** `model_ranking_spearman` is reported per variant.
The paper cites `bge_words` = 0.857. The CodeBERT values (0.071) are scale-compressed
artifacts and must not be read as the paper's concordance figure.

## d1/ — Ghidra decompilation determinism (§3.1 footnote 1)

All 60 stripped binaries (15 test cases × O0–O3) were decompiled twice in independent
`analyzeHeadless` runs using the pipeline's exact invocation and `ExportDecompJsonl.java`,
in a container pinned to `blacktop/ghidra:12.0.3` (Ghidra 12.0.3 / Java 21.0.10 — the
versions recorded in the original pipeline reports; see `d1/container_versions.txt` and
the per-binary version trailers in `d1/summaries_{a,b}.jsonl`).

Results (SHA-256 over each function's `c_raw`):
- `d1_result_run_a_vs_run_b.json` — run A vs run B: **1,884/1,884 byte-identical (100%)**
- `d1_result_original_vs_rerun.json` — original pipeline output (winter 2025/26,
  different host) vs rerun: **1,884/1,884 byte-identical (100%)**

`d1_run.py` orchestrates the two passes (edit its `REPO` path to reproduce; needs Docker),
`d1_ghidra_determinism.py` is the comparison tool
(`compare --field c_raw --key-fields test_case,opt,entry_va --normalize`). The full merged
per-function JSONL records (~11 MB) are not tracked in git; they can be regenerated with
the scripts or provided as a release asset on request.

Usage: download and extract the data-v1.0 release, then

```bash
python repro_b3.py /path/to/unzipped/local-files
python repro_c2.py /path/to/unzipped/local-files
python c1_semantic.py /path/to/unzipped/local-files
```

`repro_b3.py` needs `pandas`; `repro_c2.py` additionally `numpy`. Both print the expected
paper numbers alongside the recomputed values; `repro_c2.py` aborts unless it exactly
reproduces the stored `token_f1` / `token_f1_topk` of all 4,837 predictions first.

`c1_semantic.py` additionally needs `torch`, `transformers`, and `sentence-transformers`
(first run downloads `microsoft/codebert-base`, ~500 MB, and `BAAI/bge-small-en-v1.5`,
~130 MB). It applies the same validation gate before scoring; fixed seed, CPU, deterministic.
