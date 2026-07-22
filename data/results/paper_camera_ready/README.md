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
