#!/usr/bin/env python3
"""
repro_c2.py — reproduce the shortlist re-ranker lower-bound analysis (paper section 4.4).

Usage:
    python repro_c2.py /path/to/unzipped/local-files

Expects the standard layout:
    <root>/artifacts/results/llm/bench_*/scored_results.jsonl        (77 experiments)
    <root>/artifacts/synthetic/*/*/stripped/ghidra_decompile/functions.jsonl  (pseudocode)

Requires: pandas, numpy (pip install pandas numpy)

Notes on determinism:
  * The Token F1 implementation replicates the repository scorer (data/scoring.py,
    scorer version 2.0.0) exactly; the script VALIDATES itself by reproducing the
    stored token_f1 and token_f1_topk of every prediction before reporting anything.
  * The random baseline is computed analytically as the expected value of a uniform
    choice among the candidates, so it is fully deterministic and machine-independent.
"""
import json, sys, glob, os, re
import numpy as np
import pandas as pd

# ── repository tokenizer, replicated verbatim (data/scoring.py) ───────────────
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

# ── identifier harvest for the overlap heuristic ──────────────────────────────
CKW = set("""auto break case char const continue default do double else enum extern float for goto if int long
register return short signed sizeof static struct switch typedef union unsigned void volatile while bool true false
undefined undefined1 undefined2 undefined4 undefined8 uint ulong ushort byte code null nullptr""".split())
GHIDRA_AUTO = re.compile(r"^(fun|dat|lab|sub|unk|local|param|[uip]var|[uip]stack|stack|extraout|unaff|in|out)_?[0-9a-fx]*$", re.I)
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
STRLIT = re.compile(r'"([^"\\]{2,80})"')

def harvest(c):
    if not isinstance(c, str):
        return set()
    words = set()
    for ident in IDENT.findall(c):
        if ident.lower() in CKW or GHIDRA_AUTO.match(ident):
            continue
        for t in toks(ident):
            if len(t) >= 3 and not t.isdigit():
                words.add(t)
    for s in STRLIT.findall(c):
        for t in re.findall(r"[A-Za-z]{3,}", s):
            words.add(t.lower())
    return words

def char_overlap_score(name, words):
    ts = toks(name)
    if not ts:
        return 0.0
    tot = sum(len(t) for t in ts)
    hit = sum(len(t) for t in ts if t in words)
    return hit / tot if tot else 0.0

def main():
    if len(sys.argv) != 2:
        sys.exit("usage: python repro_c2.py <root-of-unzipped-local-files>")
    root = sys.argv[1]

    pred_files = sorted(glob.glob(os.path.join(root, "artifacts", "results", "llm",
                                               "bench_*", "scored_results.jsonl")))
    if not pred_files:
        sys.exit("no scored_results.jsonl found - check the root path")
    print(f"experiments: {len(pred_files)}  (expected: 77)")

    preds = []
    for f in pred_files:
        with open(f, encoding="utf-8") as fh:
            for l in fh:
                if l.strip():
                    preds.append(json.loads(l))
    P = pd.DataFrame(preds)
    print(f"predictions: {len(P)}  (expected: 4837)")

    def cands(md):
        if isinstance(md, str):
            md = json.loads(md)
        return md.get("predictions") or []
    P["cands"] = P["metadata"].map(cands)

    # pseudocode by function_id
    craw = {}
    for f in sorted(glob.glob(os.path.join(root, "artifacts", "synthetic", "*", "*",
                                           "stripped", "ghidra_decompile", "functions.jsonl"))):
        with open(f, encoding="utf-8") as fh:
            for l in fh:
                if not l.strip():
                    continue
                r = json.loads(l)
                if r.get("function_id") and r.get("c_raw"):
                    craw[r["function_id"]] = r["c_raw"]
    P["c_raw"] = P["ghidra_func_id"].map(craw)
    linked = P["c_raw"].notna().mean()
    print(f"pseudocode linked: {linked:.3f}  (expected: 1.000)")

    # ── validation against stored scores ──────────────────────────────────────
    P["v_rank1"] = [f1(r.predicted_name, r.ground_truth_name) for r in P.itertuples()]
    P["v_oracle"] = [max((f1(c.get("name", ""), r.ground_truth_name) for c in r.cands),
                         default=r.v_rank1) for r in P.itertuples()]
    ok1 = np.allclose(P.v_rank1, P.token_f1, atol=1e-9)
    okk = P.token_f1_topk.notna()
    ok2 = np.allclose(P.loc[okk, "v_oracle"], P.loc[okk, "token_f1_topk"], atol=1e-9)
    print(f"VALIDATION rank-1 == stored token_f1:      {ok1}   (must be True)")
    print(f"VALIDATION oracle == stored token_f1_topk: {ok2}   (must be True)")
    if not (ok1 and ok2):
        sys.exit("validation failed - do not trust further output")

    # ── strategies ────────────────────────────────────────────────────────────
    P["harvest"] = P["c_raw"].map(harvest)
    print(f"median harvested identifier tokens per function: "
          f"{int(P.harvest.map(len).median())}  (expected: 2)")

    def rr_conf(r):
        if not r.cands:
            return r.predicted_name
        return max(enumerate(r.cands),
                   key=lambda kv: (kv[1].get("confidence") or 0, -kv[0]))[1]["name"]

    def rr_overlap(r):
        if not r.cands:
            return r.predicted_name
        scored = [(char_overlap_score(c.get("name", ""), r.harvest), -k, c.get("name", ""))
                  for k, c in enumerate(r.cands)]
        return max(scored)[2]

    P["f1_conf"] = [f1(rr_conf(r), r.ground_truth_name) for r in P.itertuples()]
    P["f1_ovl"] = [f1(rr_overlap(r), r.ground_truth_name) for r in P.itertuples()]
    # deterministic random baseline: expected value of uniform choice
    P["f1_rand"] = [np.mean([f1(c.get("name", ""), r.ground_truth_name) for c in r.cands])
                    if r.cands else r.v_rank1 for r in P.itertuples()]

    def tied(r):
        if not r.cands:
            return True
        s = {round(char_overlap_score(c.get("name", ""), r.harvest), 6) for c in r.cands}
        return len(s) == 1
    P["tied"] = [tied(r) for r in P.itertuples()]

    # ── report ────────────────────────────────────────────────────────────────
    base, oracle = P.v_rank1, P.v_oracle
    gap = (oracle - base).mean()
    print("\n=== POOLED RESULTS (expected values in brackets) ===")
    print(f"mean F1 rank-1: {base.mean():.4f}   [0.2419]")
    print(f"mean F1 oracle: {oracle.mean():.4f}   [0.3215]   gap {gap:.4f} [0.0796]")
    print(f"confidence re-ranker delta: {P.f1_conf.mean() - base.mean():+.4f}   [+0.0000, changes nothing]")
    d_ovl = P.f1_ovl.mean() - base.mean()
    print(f"overlap heuristic delta:    {d_ovl:+.4f}   [-0.0121]")
    print(f"  improved {(P.f1_ovl > base).mean()*100:.1f}% [3.3]   worsened {(P.f1_ovl < base).mean()*100:.1f}% [4.9]"
          f"   all-tied rate {P.tied.mean()*100:.1f}% [69.0]")
    chg = P[P.f1_ovl != P.v_rank1]
    print(f"  where it changes the outcome (n={len(chg)} [400]): "
          f"worsened {(chg.f1_ovl < chg.v_rank1).mean()*100:.0f}% [60]")
    print(f"random (expected value) delta: {P.f1_rand.mean() - base.mean():+.4f}   [-0.0725]")

    print("\n=== per-model oracle stats (paper section 4.4 / Figure 5) ===")
    P["mshort"] = P.model.map(lambda m: m.split("/")[-1])
    for m, g in P.groupby("mshort"):
        print(f"  {m:24s} improved {(g.v_oracle > g.v_rank1).mean()*100:5.1f}%   "
              f"mean uplift {(g.v_oracle - g.v_rank1).mean():.3f}")
    print("  [expected: 13.6-26.7% improved; uplift 0.056-0.116]")

if __name__ == "__main__":
    main()
