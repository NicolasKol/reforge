#!/usr/bin/env python3
"""
repro_b3.py — reproduce the per-tier structural characterization (paper section 4.3 + Figure 4).

Usage:
    python repro_b3.py /path/to/unzipped/local-files

Expects the standard layout:
    <root>/artifacts/synthetic/<test_case>/<opt>/stripped/join_oracles_ghidra/joined_functions.jsonl

Requires: pandas (pip install pandas)
"""
import json, sys, glob, os
import pandas as pd

def main():
    if len(sys.argv) != 2:
        sys.exit("usage: python repro_b3.py <root-of-unzipped-local-files>")
    root = sys.argv[1]
    pattern = os.path.join(root, "artifacts", "synthetic", "*", "*", "stripped",
                           "join_oracles_ghidra", "joined_functions.jsonl")
    files = sorted(glob.glob(pattern))
    if not files:
        sys.exit(f"no joined_functions.jsonl found under {pattern}")
    print(f"join files: {len(files)}  (expected: 60)")

    rows = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for l in fh:
                if l.strip():
                    rows.append(json.loads(l))
    df = pd.DataFrame(rows)
    print(f"total joined rows: {len(df)}  (expected: 1792)")

    d = df[df["confidence_tier"].isin(["GOLD", "SILVER", "BRONZE"])].copy()
    order = ["GOLD", "SILVER", "BRONZE"]
    print(f"tiered functions: {len(d)}  (expected: 693 -> GOLD 495 / SILVER 118 / BRONZE 80)")
    print(d["confidence_tier"].value_counts().reindex(order).to_string(), "\n")

    metrics = ["bb_count", "edge_count", "cyclomatic", "loc_decompiled"]
    pd.set_option("display.width", 200); pd.set_option("display.max_columns", 40)

    print("=== per-tier structural characterization (pooled over O0-O3) ===")
    agg = d.groupby("confidence_tier")[metrics].agg(["count", "mean", "median"]).reindex(order).round(2)
    print(agg.to_string(), "\n")

    print("=== mean alignment candidates per tier (single-candidate gate check) ===")
    print(d.groupby("confidence_tier")["align_n_candidates"].mean().reindex(order).round(2).to_string(), "\n")

    print("=== BRONZE bimodality (the median-of-1 question) ===")
    b = d[d.confidence_tier == "BRONZE"]
    c = b["cyclomatic"]
    print(f"BRONZE with cyclomatic == 1: {int((c == 1).sum())} of {len(b)}  ({(c == 1).mean() * 100:.1f}%)")
    stub = b[c == 1]
    print(f"  those stubs: median bb_count = {stub.bb_count.median():.0f}, "
          f"median loc_decompiled = {stub.loc_decompiled.median():.0f}, "
          f"single-block fraction = {(stub.bb_count == 1).mean() * 100:.0f}%")

    print("\n=== expected paper numbers ===")
    print("GOLD   mean bb 7.6 / cyclo 4.2 / loc 32.5   medians 5 / 3 / 19")
    print("SILVER mean bb 11.4 / cyclo 6.7 / loc 46.1  medians 7 / 4 / 33")
    print("BRONZE mean bb 10.1 / cyclo 5.8 / loc 38.7  medians 2 / 1 / 10.5")
    print("align_n_candidates: GOLD 1.00 / SILVER 3.97 / BRONZE 2.36")
    print("BRONZE cyclomatic==1: 49 of 80 (61.2%), stubs 82% single-block, median 4 lines")

if __name__ == "__main__":
    main()
