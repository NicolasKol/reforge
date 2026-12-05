"""Pair specs for the OpenTTD stage: the tool loop matcher's claimed function pairs (analyst side only).

python openttd_pairs.py <lab-corpus> <out data dir> [--n 500] [--seed openttd1]

For each release pair it reads the matcher's pairs.jsonl (a = RVA in the older build, b = RVA in the newer build,
step, evidence incl. instruction count n and the truth-free code-equality class) and draws a fixed-seed sample
stratified by step x size bin (instructions: < 10, 10-39, 40-149, >= 150): proportional allocation with at least
10 per non-empty stratum (all of it if smaller). Writes <out>/pairs/openttd_<tag>.jsonl (specs for run.py with
checker_pe.py) and <out>/pairs/openttd_<tag>_strata.json. No truth is read.
"""
import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

IMAGE_BASE = 0x140000000
RELEASES = {
    "15.2P_15.3P": ("tool_loop/runs/FINAL_dev/15.2_15.3_P/pairs.jsonl", "openttd_analyst/15.2_P/target.exe",
                    "openttd_analyst/15.3_P/target.exe"),
    "15.3P_16.0RC1P": ("tool_loop/runs/ROUND2/pair_15.3_P__16.0-RC1_P-msvc14.51/pairs.jsonl", "openttd_analyst/15.3_P/target.exe",
                       "openttd_analyst_toolsets/16.0-RC1_P-msvc14.51/target.exe"),
    # 2026-12-01: the same source-change pair on 16.0-RC1 built without assertions (review E1); matcher pairs from
    # the tool loop's NOASSERT run
    "15.3P_16.0RC1Pnoassert": ("tool_loop/runs/NOASSERT/pair_15.3_P__16.0-RC1_Pnoassert-msvc14.51/pairs.jsonl",
                               "openttd_analyst/15.3_P/target.exe",
                               "openttd_analyst_toolsets/16.0-RC1_Pnoassert-msvc14.51/target.exe"),
}
BUDGET = {"time_s": 60, "mem_mb": 2000, "visit_bound": 4, "max_states": 3000, "solver_timeout_ms": 20000,
          "addr_limit": 256, "explore_share": 0.6}


def size_bin(n):
    return "<10" if n < 10 else "10-39" if n < 40 else "40-149" if n < 150 else ">=150"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lab")
    ap.add_argument("out")
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--seed", default="openttd1")
    ap.add_argument("--min", type=int, default=10)
    ap.add_argument("--tags", default="", help="comma list of release tags to (re)write; default all")
    # 2026-12-01: other PE projects (Godot) with the same construction: one extra release given on the command line
    ap.add_argument("--pairs", help="matcher pairs.jsonl relative to <lab> (with --old, --new, --tag)")
    ap.add_argument("--old", help="older analyst binary relative to <lab>")
    ap.add_argument("--new", help="newer analyst binary relative to <lab>")
    ap.add_argument("--tag", help="release tag for --pairs")
    ap.add_argument("--family", default="openttd", help="pair_id prefix, family field and output file prefix")
    a = ap.parse_args()
    if a.pairs:
        RELEASES.clear()
        RELEASES[a.tag] = (a.pairs, a.old, a.new)
    lab, out = Path(a.lab), Path(a.out)
    (out / "pairs").mkdir(parents=True, exist_ok=True)
    for tag, (pf, old, new) in RELEASES.items():
        if a.tags and tag not in a.tags.split(","):
            continue
        P = [json.loads(l) for l in open(lab / pf)]
        strata = defaultdict(list)
        for p in P:
            strata[(p["step"], size_bin(p["evidence"]["n"]))].append(p)
        total = len(P)
        alloc = {k: min(len(v), max(a.min, round(a.n * len(v) / total))) for k, v in strata.items()}
        # trim the largest strata until the total is n
        while sum(alloc.values()) > a.n:
            k = max(alloc, key=lambda k: (alloc[k] - a.min if alloc[k] > a.min else -1, alloc[k]))
            alloc[k] -= 1
        specs = []
        for k in sorted(strata):
            v = sorted(strata[k], key=lambda p: hashlib.sha1(f"{a.seed}|{tag}|{p['a']}|{p['b']}".encode()).hexdigest())
            for p in v[: alloc[k]]:
                pid = f"{a.family}|{tag}|{p['a']:x}|{p['b']:x}|{p['step']}"
                specs.append({"pair_id": pid, "family": a.family, "test": tag, "truth": None,
                              "proto": {"params": [], "ret": {"k": "pe"}, "variadic": False},
                              "budget": BUDGET,
                              "sides": {"A": {"binary": f"/lab/{old}", "addr": IMAGE_BASE + p["a"]},
                                        "B": {"binary": f"/lab/{new}", "addr": IMAGE_BASE + p["b"]}},
                              "route_info": {"a": p["a"], "b": p["b"], "step": p["step"], "conf": p["conf"],
                                             "code": p["evidence"]["code"], "n": p["evidence"]["n"],
                                             "size_bin": size_bin(p["evidence"]["n"]), "pattern": p["pattern"]}})
        with open(out / "pairs" / f"{a.family}_{tag}.jsonl", "w", newline="\n") as fh:
            for s in specs:
                fh.write(json.dumps(s) + "\n")
        (out / "pairs" / f"{a.family}_{tag}_strata.json").write_text(json.dumps(
            {f"{k[0]}|{k[1]}": [len(strata[k]), alloc[k]] for k in sorted(strata)}, indent=1))
        print(tag, len(P), "pairs ->", len(specs), "sampled;", len(strata), "strata")


if __name__ == "__main__":
    main()
