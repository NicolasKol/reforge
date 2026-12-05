#!/usr/bin/env python3
"""
c1_diag.py — assess whether CodeBERT is genuinely weak here or merely mis-used.

Checks, per metric variant:
  1. AUC (Mann-Whitney): P(true pair scores above random pair) — scale-free, immune
     to anisotropy compression. If CodeBERT's AUC is high, "uninformative" was wrong.
  2. Whitening (Su et al. 2021): fit mean/covariance on the unique-string embedding
     population, whiten, re-do cosine. The standard anisotropy fix — "using it right".
  3. Agreement with bge (per-prediction Spearman).
  4. Hand-picked probe pairs (synonyms vs unrelated) for a readable sanity check.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from c1_semantic import CodeBertEncoder, BgeEncoder, words, toks  # noqa: E402

ROOT = Path(__file__).parent
SEED = 42


def auc(true_scores, rand_scores):
    """P(true > random) via rank statistics (Mann-Whitney AUC)."""
    t, r = np.asarray(true_scores), np.asarray(rand_scores)
    allv = np.concatenate([t, r])
    ranks = pd.Series(allv).rank().to_numpy()
    rt = ranks[: len(t)]
    return float((rt.sum() - len(t) * (len(t) + 1) / 2) / (len(t) * len(r)))


def whiten(emb):
    """Whitening transform fitted on the embedding population (unnormalized)."""
    mu = emb.mean(axis=0, keepdims=True)
    cov = np.cov((emb - mu).T)
    u, s, _ = np.linalg.svd(cov)
    w = u @ np.diag(1.0 / np.sqrt(s + 1e-9))
    out = (emb - mu) @ w
    return out / np.linalg.norm(out, axis=1, keepdims=True).clip(min=1e-9)


def main():
    df = pd.read_csv(ROOT / "c1_semantic_results.csv").fillna({"predicted_name": "", "ground_truth_name": ""})
    rng = np.random.RandomState(SEED)
    gt = df.ground_truth_name.to_numpy()
    shuf = gt[rng.permutation(len(gt))]
    self_pair = shuf == gt
    if self_pair.any():
        shuf = np.where(self_pair, np.roll(shuf, 1), shuf)

    # unique word-form strings over preds, gts, shuffled gts
    strings = sorted({words(s) for s in np.concatenate([df.predicted_name.to_numpy(), gt, shuf])} - {""})
    print(f"unique strings: {len(strings)}")
    idx = {s: i for i, s in enumerate(strings)}

    def pair_scores(emb):
        def sim(a, b):
            wa, wb = words(a), words(b)
            if not wa or not wb:
                return 0.0
            return float(np.dot(emb[idx[wa]], emb[idx[wb]]))
        true = np.array([sim(p, g) for p, g in zip(df.predicted_name, gt)])
        rand = np.array([sim(p, g) for p, g in zip(df.predicted_name, shuf)])
        return true, rand

    results = {}

    # ── CodeBERT: raw-normalized and whitened ─────────────────────────────────
    cb = CodeBertEncoder()
    # re-encode WITHOUT final normalization so whitening sees the raw space
    import torch
    raw_chunks = []
    with torch.no_grad():
        for i in range(0, len(strings), 64):
            batch = strings[i:i + 64]
            enc = cb.tok(batch, padding=True, truncation=True, max_length=64, return_tensors="pt")
            hidden = cb.model(**enc).last_hidden_state
            mask = enc["attention_mask"].unsqueeze(-1).float()
            emb = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            raw_chunks.append(emb.cpu().numpy())
    cb_raw = np.vstack(raw_chunks)
    cb_norm = cb_raw / np.linalg.norm(cb_raw, axis=1, keepdims=True).clip(min=1e-9)
    cb_white = whiten(cb_raw)

    for label, emb in [("codebert_norm", cb_norm), ("codebert_whitened", cb_white)]:
        t, r = pair_scores(emb)
        results[label] = (t, r)

    # ── bge ───────────────────────────────────────────────────────────────────
    bge_emb = BgeEncoder().encode(strings)
    results["bge"] = pair_scores(bge_emb)

    # ── report ────────────────────────────────────────────────────────────────
    print(f"\n{'variant':20s} {'true_mean':>9s} {'rand_mean':>9s} {'sep':>6s} {'AUC':>6s} {'f1zero>p95':>10s}")
    zero = (df.token_f1 == 0).to_numpy()
    summary = {}
    for label, (t, r) in results.items():
        p95 = np.percentile(r, 95)
        frac = float((t[zero] > p95).mean())
        a = auc(t, r)
        print(f"{label:20s} {t.mean():9.4f} {r.mean():9.4f} {t.mean()-r.mean():6.3f} {a:6.3f} {frac:10.3f}")
        summary[label] = {"auc": round(a, 4), "f1zero_above_p95": round(frac, 4)}

    # agreement with bge, per prediction
    tb = results["bge"][0]
    for label in ("codebert_norm", "codebert_whitened"):
        t = results[label][0]
        rho = np.corrcoef(pd.Series(t).rank(), pd.Series(tb).rank())[0, 1]
        print(f"per-prediction Spearman {label} vs bge: {rho:.3f}")

    # ── probe pairs ───────────────────────────────────────────────────────────
    probes = [
        ("deallocate_buffer", "free_buf", "synonym"),
        ("evaluate_expression", "test_eval", "related"),
        ("parse_header_field", "read_header", "related"),
        ("compute_checksum", "matrix_multiply", "unrelated"),
        ("draw_sprite", "close_socket", "unrelated"),
    ]
    print(f"\n{'pair':55s} {'cb_norm':>8s} {'cb_white':>9s} {'bge':>7s}")
    probe_strings = sorted({words(a) for a, _, _ in probes} | {words(b) for _, b, _ in probes})
    missing = [s for s in probe_strings if s not in idx]
    if missing:
        # embed probes separately with each backend
        pe_raw_chunks = []
        with torch.no_grad():
            enc = cb.tok(probe_strings, padding=True, truncation=True, max_length=64, return_tensors="pt")
            hidden = cb.model(**enc).last_hidden_state
            mask = enc["attention_mask"].unsqueeze(-1).float()
            pe = ((hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)).cpu().numpy()
        pidx = {s: i for i, s in enumerate(probe_strings)}
        pe_norm = pe / np.linalg.norm(pe, axis=1, keepdims=True)
        # whiten probes with the population transform: refit is fine for illustration
        mu = cb_raw.mean(axis=0, keepdims=True)
        cov = np.cov((cb_raw - mu).T)
        u, s_, _ = np.linalg.svd(cov)
        w = u @ np.diag(1.0 / np.sqrt(s_ + 1e-9))
        pe_white = (pe - mu) @ w
        pe_white /= np.linalg.norm(pe_white, axis=1, keepdims=True).clip(min=1e-9)
        pb = BgeEncoder().encode(probe_strings)
        for a, b, kind in probes:
            wa, wb = words(a), words(b)
            cn = float(np.dot(pe_norm[pidx[wa]], pe_norm[pidx[wb]]))
            cw = float(np.dot(pe_white[pidx[wa]], pe_white[pidx[wb]]))
            bg = float(np.dot(pb[pidx[wa]], pb[pidx[wb]]))
            print(f"{a + ' vs ' + b + '  (' + kind + ')':55s} {cn:8.3f} {cw:9.3f} {bg:7.3f}")

    import json
    (ROOT / "c1_diag_summary.json").write_text(json.dumps(summary, indent=2))
    print("\nwritten: c1_diag_summary.json")


if __name__ == "__main__":
    main()
