#!/usr/bin/env python3
"""
c1_semantic.py — C1: semantic-similarity re-scoring of the stored predictions (R2.2 full).

Re-scores all stored LLM predictions with embedding-based semantic similarity between
predicted and ground-truth function names. NO new LLM inference — replays the same
4,837 stored predictions used in the paper (the C2 pattern: validate first, then score).

Metrics (cosine similarity, L2-normalized embeddings):
  * codebert_raw   — microsoft/codebert-base, mean-pooled, raw identifier strings
                     (the reviewer's named suggestion)
  * codebert_words — same model, identifiers pre-split into words with the repo
                     tokenizer ("parseHeaderField" -> "parse header field")
  * bge_words      — BAAI/bge-small-en-v1.5 (sentence encoder already used in the
                     thesis KB), word-split input, CLS pooling via sentence-transformers

Interpretability: embedding cosines are anisotropy-inflated, so every metric is
bracketed by a RANDOM-PAIR BASELINE — the same predictions paired with shuffled
ground-truth names (fixed seed). A prediction is called "semantically apt" only if
its similarity exceeds the baseline's 95th percentile.

Validation gate (mandatory, like repro_c2.py): the repo tokenizer re-derives every
stored token_f1 / token_f1_topk before any semantic scoring; abort on mismatch.

Usage:
    python c1_semantic.py /path/to/local-files [--out-dir OUT]

Outputs: c1_semantic_results.csv, c1_semantic_summary.json, printed report.
"""
import argparse
import glob
import json
import os
import re
import sys

import numpy as np
import pandas as pd

# ── repository tokenizer, replicated verbatim (data/scoring.py, scorer 2.0.0) ──
_SPLIT_RE = re.compile(
    r"[_\-]+"
    r"|(?<=[a-z])(?=[A-Z])"
    r"|(?<=[A-Z])(?=[A-Z][a-z])"
    r"|(?<=[a-zA-Z])(?=[0-9])"
    r"|(?<=[0-9])(?=[a-zA-Z])"
)

def toks(name):
    return [t.lower() for t in _SPLIT_RE.split(name) if t] if name else []

def f1(pred, gt):
    p, g = set(toks(pred)), set(toks(gt))
    if not p or not g:
        return 0.0
    prec = len(p & g) / len(p)
    rec = len(p & g) / len(g)
    return 0.0 if prec + rec == 0 else 2 * prec * rec / (prec + rec)

def words(name):
    return " ".join(toks(name))


# ── data loading ───────────────────────────────────────────────────────────────
def load_predictions(root):
    files = sorted(glob.glob(os.path.join(
        root, "artifacts", "results", "llm", "bench_*", "scored_results.jsonl")))
    print(f"experiment files: {len(files)}  (expected: 77)")
    rows = []
    for fp in files:
        with open(fp, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                r = json.loads(line)
                cands = [c.get("name") or "" for c in (r.get("metadata") or {}).get("predictions", [])][:3]
                tier_m = re.search(r"_(gold|silver|bronze)_", r["experiment_id"])
                rows.append({
                    "experiment_id": r["experiment_id"],
                    "model": r["model"],
                    "tier": tier_m.group(1).upper() if tier_m else None,
                    "test_case": r["test_case"],
                    "opt": r["opt"],
                    "dwarf_function_id": r["dwarf_function_id"],
                    "ground_truth_name": r["ground_truth_name"] or "",
                    "predicted_name": r["predicted_name"] or "",
                    "candidates": cands,
                    "token_f1": r["token_f1"],
                    "token_f1_topk": r["token_f1_topk"],
                    "is_trivial_prediction": r.get("is_trivial_prediction", False),
                })
    df = pd.DataFrame(rows)
    print(f"predictions: {len(df)}  (expected: 4837)")
    return df


def validate(df):
    """Reproduce stored token_f1 / token_f1_topk exactly, as repro_c2.py does."""
    r1 = df.apply(lambda r: f1(r.predicted_name, r.ground_truth_name), axis=1)
    ok1 = np.allclose(r1, df.token_f1, atol=1e-9)
    topk = df.apply(lambda r: max([f1(c, r.ground_truth_name) for c in r.candidates] or [0.0]), axis=1)
    ok2 = np.allclose(topk, df.token_f1_topk, atol=1e-9)
    print(f"VALIDATION rank-1 == stored token_f1:      {ok1}   (must be True)")
    print(f"VALIDATION oracle == stored token_f1_topk: {ok2}   (must be True)")
    if not (ok1 and ok2):
        sys.exit("validation failed — refusing to score")


# ── embedding backends ─────────────────────────────────────────────────────────
class CodeBertEncoder:
    NAME = "microsoft/codebert-base"

    def __init__(self):
        import torch
        from transformers import AutoModel, AutoTokenizer
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(self.NAME)
        self.model = AutoModel.from_pretrained(self.NAME)
        self.model.eval()

    def encode(self, texts, batch_size=64):
        torch = self.torch
        out = []
        with torch.no_grad():
            for i in range(0, len(texts), batch_size):
                batch = texts[i:i + batch_size]
                enc = self.tok(batch, padding=True, truncation=True,
                               max_length=64, return_tensors="pt")
                hidden = self.model(**enc).last_hidden_state          # (B, T, H)
                mask = enc["attention_mask"].unsqueeze(-1).float()     # (B, T, 1)
                emb = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
                emb = torch.nn.functional.normalize(emb, dim=-1)
                out.append(emb.cpu().numpy())
        return np.vstack(out)


class BgeEncoder:
    NAME = "BAAI/bge-small-en-v1.5"

    def __init__(self):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(self.NAME, device="cpu")

    def encode(self, texts, batch_size=64):
        return self.model.encode(texts, batch_size=batch_size,
                                 normalize_embeddings=True, show_progress_bar=False)


def build_similarity(df, encoder, text_fn, label):
    """Cosine sim for rank-1 and best-of-3 under one (encoder, text form)."""
    strings = set()
    for _, r in df.iterrows():
        strings.add(text_fn(r.ground_truth_name))
        strings.add(text_fn(r.predicted_name))
        for c in r.candidates:
            strings.add(text_fn(c))
    strings.discard("")
    uniq = sorted(strings)
    print(f"[{label}] embedding {len(uniq)} unique strings ...", flush=True)
    emb = encoder.encode(uniq)
    idx = {s: i for i, s in enumerate(uniq)}

    def sim(a, b):
        ta, tb = text_fn(a), text_fn(b)
        if not ta or not tb:
            return 0.0
        return float(np.dot(emb[idx[ta]], emb[idx[tb]]))

    rank1 = df.apply(lambda r: sim(r.predicted_name, r.ground_truth_name), axis=1)
    best3 = df.apply(lambda r: max([sim(c, r.ground_truth_name) for c in r.candidates] or [0.0]), axis=1)

    # random-pair baseline: same predictions vs shuffled ground truths (fixed seed)
    rng = np.random.RandomState(42)
    gt = df.ground_truth_name.to_numpy()
    shuf = gt[rng.permutation(len(gt))]
    # avoid accidental self-pairs polluting the baseline
    self_pair = shuf == gt
    if self_pair.any():
        shuf = np.where(self_pair, np.roll(shuf, 1), shuf)
    base = np.array([sim(p, g) for p, g in zip(df.predicted_name.to_numpy(), shuf)])
    return rank1, best3, base


# ── reporting helpers ──────────────────────────────────────────────────────────
def spearman(x, y):
    rx = pd.Series(x).rank().to_numpy()
    ry = pd.Series(y).rank().to_numpy()
    return float(np.corrcoef(rx, ry)[0, 1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", help="path to local-files (data-v1.0 layout)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    df = load_predictions(args.root)
    validate(df)

    variants = [
        ("codebert_raw", CodeBertEncoder(), lambda s: s or ""),
        ("codebert_words", None, words),        # encoder shared with codebert_raw
        ("bge_words", BgeEncoder(), words),
    ]
    variants[1] = ("codebert_words", variants[0][1], words)

    summary = {"n_predictions": int(len(df)), "seed": 42,
               "models": {"codebert": CodeBertEncoder.NAME, "bge": BgeEncoder.NAME}}
    for label, enc, text_fn in variants:
        rank1, best3, base = build_similarity(df, enc, text_fn, label)
        df[f"sem_{label}"] = rank1
        df[f"sem_{label}_top3"] = best3
        p95, p99 = np.percentile(base, 95), np.percentile(base, 99)
        zero = df.token_f1 == 0.0
        apt95 = (df.loc[zero, f"sem_{label}"] > p95)
        summary[label] = {
            "mean_rank1": round(float(rank1.mean()), 4),
            "mean_top3": round(float(best3.mean()), 4),
            "baseline_mean": round(float(base.mean()), 4),
            "baseline_p95": round(float(p95), 4),
            "baseline_p99": round(float(p99), 4),
            "n_token_f1_zero": int(zero.sum()),
            "f1zero_frac_above_baseline_p95": round(float(apt95.mean()), 4),
            "f1zero_frac_above_baseline_p99": round(float((df.loc[zero, f'sem_{label}'] > p99).mean()), 4),
            "spearman_vs_token_f1": round(spearman(df[f"sem_{label}"], df.token_f1), 4),
        }
        print(json.dumps({label: summary[label]}, indent=2))

    # per-model table + ranking concordance.
    # PRIMARY variant is bge_words — the paper's reported metric. CodeBERT columns are
    # kept for reference only; its compressed scale makes per-model means meaningless
    # (all ~0.91), which is why its ranking Spearman (~0.07) must not be read as the
    # paper's concordance figure.
    prim = "sem_bge_words"
    per_model = df.groupby("model").agg(
        mean_token_f1=("token_f1", "mean"),
        mean_bge=("sem_bge_words", "mean"),
        median_token_f1=("token_f1", "median"),
        median_bge=("sem_bge_words", "median"),
        mean_codebert_words=("sem_codebert_words", "mean"),
        n=("token_f1", "size"),
    ).round(4).sort_values("mean_token_f1", ascending=False)
    print("\n=== per-model: Token F1 vs semantic (primary: bge_words) ===")
    print(per_model.to_string())
    summary["per_model"] = json.loads(per_model.to_json(orient="index"))
    summary["model_ranking_spearman"] = {}
    for label in ("bge_words", "codebert_words", "codebert_raw"):
        pm = df.groupby("model").agg(f1=("token_f1", "mean"), sem=(f"sem_{label}", "mean"))
        rho = round(spearman(pm.f1, pm.sem), 4)
        summary["model_ranking_spearman"][label] = rho
        print(f"model-ranking Spearman rho (token F1 vs {label}): {rho}")
    print("(paper cites the bge_words value)")

    # showcase: lexically-zero but semantically apt (for the paper text)
    zero = df[df.token_f1 == 0.0].nlargest(15, prim)
    print("\n=== token_f1 == 0 but semantically apt (top 15 by bge_words) ===")
    for _, r in zero.iterrows():
        print(f"  {r[prim]:.3f}  pred={r.predicted_name!r:40s} gt={r.ground_truth_name!r}  [{r.model.split('/')[-1]}]")

    out_csv = os.path.join(args.out_dir, "c1_semantic_results.csv")
    keep = ["experiment_id", "model", "tier", "test_case", "opt", "dwarf_function_id",
            "ground_truth_name", "predicted_name", "token_f1", "token_f1_topk",
            "is_trivial_prediction"] + [c for c in df.columns if c.startswith("sem_")]
    df[keep].to_csv(out_csv, index=False)
    with open(os.path.join(args.out_dir, "c1_semantic_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(f"\nwritten: {out_csv}")
    print("written: c1_semantic_summary.json")


if __name__ == "__main__":
    main()
