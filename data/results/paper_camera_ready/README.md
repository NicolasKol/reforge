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

Usage: download and extract the data-v1.0 release, then

```bash
python repro_b3.py /path/to/unzipped/local-files
python repro_c2.py /path/to/unzipped/local-files
```

Requires `pandas` (and `numpy` for `repro_c2.py`). Both scripts print the expected paper
numbers alongside the recomputed values; `repro_c2.py` aborts unless it exactly reproduces
the stored `token_f1` / `token_f1_topk` of all 4,837 predictions first.
