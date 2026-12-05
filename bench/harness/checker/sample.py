"""Stratified fixed-seed sample of a pair set, run first and reported on its own.

python sample.py <data> <set> [--per 15] [--per-mutant 25] [--seed sample1]

Strata: family x compared optimisation level x function size at O0 (< 256 B / >= 256 B).
Within each stratum, pairs are drawn in seeded random order (sha1 of seed|pair_id), so the
sample does not depend on which records already exist. Writes <data>/pairs/<set>_sample_ids.txt
and prints the stratum counts.
"""
import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from bench.harness.checker import functable as ft


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("set")
    ap.add_argument("--per", type=int, default=15)
    ap.add_argument("--per-mutant", type=int, default=25)
    ap.add_argument("--seed", default="sample1")
    a = ap.parse_args()
    data = Path(a.data)
    disc = ft.load_discovery(data / "discovery" / "discovery.json")
    size0 = {}
    for test in disc:
        for k, e in ft.entries(disc, test, "O0").items():
            size0[k] = e["size"]
    strata = defaultdict(list)
    for line in open(data / "pairs" / f"{a.set}.jsonl"):
        s = json.loads(line)
        if s.get("skip"):
            continue
        key = "|".join(s["pair_id"].split("|")[1:6])
        lv = s["levels"][1]
        sz = size0.get(key)
        strata[(s["family"], lv, "small" if sz is not None and sz < 256 else "large")].append(s["pair_id"])
    out = []
    for st in sorted(strata):
        ids = sorted(strata[st], key=lambda p: hashlib.sha1(f"{a.seed}|{p}".encode()).hexdigest())
        k = a.per_mutant if st[0] == "mutant" else a.per
        out += ids[:k]
        print(f"{st[0]:8s} {st[1]:3s} {st[2]:6s} {min(k, len(ids)):3d} of {len(ids)}")
    (data / "pairs" / f"{a.set}_sample_ids.txt").write_text("\n".join(out) + "\n")
    print(len(out), "pairs in sample")


if __name__ == "__main__":
    main()
