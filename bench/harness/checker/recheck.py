"""Recompute the native cross-checks (replay / fuzz) of existing records after a cross-check fix, without rerunning
the checker. The previous result is kept in the record ('crosscheck_prev') and the revision is recorded.

python recheck.py <data> <set> --rev native-r3 [--fuzz 30]

Selection: records with verdict PROVED / BOUNDED / REFUTED whose outputs can contain pointers (a pointer parameter
or a matched global with pointer fields), i.e. every record the pointer-normalisation fix can affect.
"""
import argparse
import hashlib
import json
from pathlib import Path

from funcprove_x64 import replay


def rid(pid):
    return hashlib.sha1(pid.encode()).hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("set")
    ap.add_argument("--rev", required=True)
    ap.add_argument("--fuzz", type=int, default=30)
    a = ap.parse_args()
    d = Path(a.data)
    specs = {json.loads(l)["pair_id"]: json.loads(l) for l in open(d / "pairs" / "main.jsonl")}
    so = replay.harness()
    n = changed = 0
    for p in sorted((d / "runs" / a.set / "records").glob("*.json")):
        rec = json.loads(p.read_text())
        if rec["verdict"] not in ("PROVED", "BOUNDED", "REFUTED") or rec.get("crosscheck_rev") == a.rev:
            continue
        spec = specs[rec["pair_id"]]
        ptrs = any(pr["t"]["k"] == "ptr" for pr in spec["proto"]["params"]) or \
            any(g.get("ptr_offsets") for sd in spec["sides"].values() for g in sd.get("globals", []))
        if not ptrs:
            continue
        n += 1
        prev = {k: rec[k] for k in ("replay", "fuzz") if k in rec}
        if rec["verdict"] == "REFUTED":
            rec["replay"] = replay.replay_witness(spec, rec, so)
            ch = bool(prev.get("replay", {}).get("confirmed")) != bool(rec["replay"]["confirmed"])
        else:
            rec["fuzz"] = replay.fuzz(spec, rec, n=a.fuzz, seed=1, so=so)
            ch = bool(prev.get("fuzz", {}).get("differ")) != bool(rec["fuzz"]["differ"])
        changed += ch
        rec["crosscheck_prev"] = prev
        rec["crosscheck_rev"] = a.rev
        p.write_text(json.dumps(rec, indent=1, default=str))
    print(f"rechecked {n} records; outcome changed on {changed}")


if __name__ == "__main__":
    main()
