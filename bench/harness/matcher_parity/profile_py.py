"""
profile_py.py - Rust pilot, step 1 and reference: run the frozen Python v2 matcher (tool_loop-v2, match.py) on one
pair of cached extractions, time every phase, and write the six matcher outputs exactly as run_loop.run_pair writes
them (pairs.jsonl, claims_pairs_step/conf, claims_fuzzy_curve, claims_pairs_noO_step, claims_fuzzy_alone).

Harness, not a tool. It imports the frozen modules read-only (python -B: no .pyc written into the frozen folder) and
calls run_loop.matcher_claims / run_loop.write_jsonl unchanged. The per-step timer replaces Matcher.run in this process
only with the same loop plus perf_counter calls; it computes the same thing.
Keys (ident.py) and constructor names are not run: they are not part of the matcher.

    python -X utf8 -B profile_py.py <old.pkl> <new.pkl> <out dir> [--cprofile] [--variants full,noO,fuzzy_alone]

Run with PYTHONHASHSEED=0 (refuses otherwise).
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from pathlib import Path

from funcmatch_msvc import match      # noqa: E402  frozen
from funcmatch_msvc import run_loop   # noqa: E402  frozen

STEP_TIMES = []   # (variant, step, seconds, pairs added, pairs total)
_VARIANT = ["?"]


def _timed_run(self):
    for s in self.p["steps"]:
        t0 = time.perf_counter()
        n = getattr(self, "s_" + s)()
        STEP_TIMES.append((_VARIANT[0], s, time.perf_counter() - t0, n, len(self.ab)))
        self.log.append((s, n, len(self.ab)))
    return self


_orig_pairs = match.Matcher.pairs


def _timed_pairs(self):
    t0 = time.perf_counter()
    r = _orig_pairs(self)
    STEP_TIMES.append((_VARIANT[0], "evidence", time.perf_counter() - t0, len(r), len(self.ab)))
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("old_pkl")
    ap.add_argument("new_pkl")
    ap.add_argument("out_dir")
    ap.add_argument("--cprofile", action="store_true")
    ap.add_argument("--variants", default="full,noO,fuzzy_alone")
    a = ap.parse_args()
    if os.environ.get("PYTHONHASHSEED") != "0":
        sys.exit("set PYTHONHASHSEED=0")
    match.Matcher.run = _timed_run
    match.Matcher.pairs = _timed_pairs
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    phases = []
    T0 = time.perf_counter()

    def ph(name, t0):
        phases.append((name, round(time.perf_counter() - t0, 3)))

    t = time.perf_counter()
    with open(a.old_pkl, "rb") as f:
        dA = pickle.load(f)
    ph("load_old_pickle", t)
    t = time.perf_counter()
    with open(a.new_pkl, "rb") as f:
        dB = pickle.load(f)
    ph("load_new_pickle", t)
    t = time.perf_counter()
    A = match.Side(dA, "A")
    ph("side_old", t)
    t = time.perf_counter()
    B = match.Side(dB, "B")
    ph("side_new", t)
    shaA, shaB = dA["meta"]["sha256"], dB["meta"]["sha256"]
    variants = a.variants.split(",")
    prof = None
    if a.cprofile:
        import cProfile
        prof = cProfile.Profile()
        prof.enable()
    if "full" in variants:
        _VARIANT[0] = "full"
        t = time.perf_counter()
        m, P, step_rows, conf_rows, curve = run_loop.matcher_claims(A, B, {}, shaA, shaB)
        ph("matcher_full", t)
        t = time.perf_counter()
        run_loop.write_jsonl(out / "pairs.jsonl", P)
        run_loop.write_jsonl(out / "claims_pairs_step.jsonl", step_rows)
        run_loop.write_jsonl(out / "claims_pairs_conf.jsonl", conf_rows)
        run_loop.write_jsonl(out / "claims_fuzzy_curve.jsonl", curve)
        ph("write_full", t)
        del m, P, step_rows, conf_rows, curve
    if "noO" in variants:
        _VARIANT[0] = "noO"
        t = time.perf_counter()
        steps_noO = [x for x in match.DEFAULTS["steps"] if x != "O"]
        m2, P2, step2, _, _ = run_loop.matcher_claims(A, B, dict(steps=steps_noO), shaA, shaB)
        ph("matcher_noO", t)
        t = time.perf_counter()
        run_loop.write_jsonl(out / "claims_pairs_noO_step.jsonl", step2)
        ph("write_noO", t)
        del m2, P2, step2
    if "fuzzy_alone" in variants:
        _VARIANT[0] = "fuzzy_alone"
        t = time.perf_counter()
        m3, _, _, _, curve3 = run_loop.matcher_claims(A, B, dict(steps=["V", "F"], fuzzy_t=0.0), shaA, shaB)
        ph("matcher_fuzzy_alone", t)
        t = time.perf_counter()
        run_loop.write_jsonl(out / "claims_fuzzy_alone.jsonl", curve3)
        ph("write_fuzzy_alone", t)
    if prof:
        prof.disable()
        import pstats
        with open(out / "cprofile.txt", "w", encoding="utf-8") as f:
            st = pstats.Stats(prof, stream=f)
            st.sort_stats("tottime").print_stats(40)
            st.sort_stats("cumulative").print_stats(40)
    rec = {"old": dA["meta"]["folder"], "new": dB["meta"]["folder"], "sha_old": shaA, "sha_new": shaB,
           "functions_old": len(A.entries), "functions_new": len(B.entries),
           "python": sys.version.split()[0], "hashseed": os.environ.get("PYTHONHASHSEED"), "cprofile": bool(prof),
           "phases_s": phases, "total_s": round(time.perf_counter() - T0, 3),
           "steps": [{"variant": v, "step": s, "s": round(sec, 3), "added": n, "total": tot}
                     for v, s, sec, n, tot in STEP_TIMES]}
    (out / "profile_py.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print(json.dumps({"phases_s": phases, "total_s": rec["total_s"]}))


if __name__ == "__main__":
    main()
