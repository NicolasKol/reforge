"""Evidence for (re)labelling pairs whose truth by construction is 'different' but which a tool accepted
(checker PROVED / BOUNDED, or Faultless EQUIVALENT). No language model; every check is deterministic.

python equiv_evidence.py <data> <run set for records> <faultless results.jsonl> <out.jsonl> [--runs 2000]

Per candidate binary pair:
  native   the function pair is run natively (replay harness) on
           - the per-pair random inputs of the cross-check generator (half of --runs),
           - targeted inputs (the other half): every integer and every int-sized word of input memory drawn from a
             small domain [-20, 20] plus the mutated constants and their neighbours (old, new, +-1), so that ties
             and boundary values are frequent,
           - an exhaustive grid when the function's inputs are at most 3 integers and nothing else
             (domain per integer chosen so that the grid has at most GRID_MAX = 4,000 points, centred on 0 and including
             the mutated constants).
           Result: number of runs, runs that differ, undetermined runs, first differing input.
  checker  the checker's verdict on that binary pair in the given run set (checker 0.2)
  faultless  Faultless's verdict on the source pair (mutant / diff families)
Grouping (written by report code, not here):
  confirmed different   the native run found a difference (a concrete input; replayable)
  confirmed equivalent  no native difference AND at least one tool other than the one being assessed says
                        PROVED / EQUIVALENT (independence: a tool's own verdict never confirms itself)
  undecided             otherwise
"""
import argparse
import hashlib
import itertools
import json
import random
import sys
from pathlib import Path

from funcprove_x64 import replay

HERE = Path(__file__).resolve().parent
GRID_MAX = 4000


def rid(pid):
    return hashlib.sha1(pid.encode()).hexdigest()[:16]


def consts_of(spec):
    site = (spec.get("variant") or {}).get("site") or {}
    out = set()
    for k in ("old", "new"):
        try:
            v = int(str(site.get(k, "")), 0)
            out |= {v - 1, v, v + 1}
        except ValueError:
            pass
    return sorted(out)


def targeted_values(rec, spec, rng, consts):
    pool = list(range(-20, 21)) + consts
    vals = {}
    params = spec["proto"]["params"]
    for nm, d in rec["inputs"].items():
        bits, kind = d["bits"], d["kind"]
        if kind == "int":
            vals[nm] = rng.choice(pool) & ((1 << bits) - 1)
        elif kind == "float":
            vals[nm] = replay.random_values({"inputs": {nm: d}}, spec, rng)[nm]
        elif kind in ("region", "global"):
            if nm == "in:ret":
                vals[nm] = 0
                continue
            n = bits // 8
            b = bytearray(n)
            # int-sized words; regions holding chars get small printable/terminated bytes from the generic filler
            if kind == "region":
                i = int(nm[len("in:p"):])
                to = params[i]["t"]["to"]
                if to.get("size") == 1:
                    vals[nm] = replay.random_values({"inputs": {nm: d}}, spec, rng)[nm]
                    continue
            for j in range(0, n, 4):
                b[j:j + 4] = (rng.choice(pool) & 0xFFFFFFFF).to_bytes(4, "little")[: n - j]
            vals[nm] = int.from_bytes(bytes(b), "big")
        else:
            vals[nm] = 0
    return vals


def grid(rec, consts):
    ins = rec["inputs"]
    if not ins or len(ins) > 3 or any(d["kind"] != "int" for d in ins.values()):
        return None
    k = len(ins)
    half = int((GRID_MAX ** (1 / k) - len(consts)) // 2)
    dom = sorted(set(range(-half, half + 1)) | set(consts))
    names = sorted(ins)
    return [{n: v & ((1 << ins[n]["bits"]) - 1) for n, v in zip(names, combo)} for combo in itertools.product(dom, repeat=k)]


def native(spec, rec, inputs_iter, so):
    st = {"runs": 0, "differ": 0, "undetermined": 0, "first_difference": None}
    for vals in inputs_iter:
        out = {}
        for side in ("A", "B"):
            res = replay.run_native(spec["sides"][side]["binary"], replay.build_job(rec, spec, side, vals), so)
            out[side] = replay.observe(rec, spec, side, res)
        st["runs"] += 1
        if any(str(o["status"]).startswith(("timeout", "harness")) for o in out.values()):
            st["undetermined"] += 1
            continue
        d = replay.diff_obs(out["A"], out["B"])
        if d:
            st["differ"] += 1
            if st["first_difference"] is None:
                st["first_difference"] = {"differs_in": d, "inputs": {k: hex(v) for k, v in vals.items()},
                                          "status": [out["A"]["status"], out["B"]["status"]]}
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("runset")
    ap.add_argument("faultless")
    ap.add_argument("out")
    ap.add_argument("--runs", type=int, default=2000)
    ap.add_argument("--ids", default="", help="optional file of pair ids (else: all accepted 'different' pairs)")
    a = ap.parse_args()
    d = Path(a.data)
    specs = {json.loads(l)["pair_id"]: json.loads(l) for l in open(d / "pairs" / "main.jsonl")}
    fl = {json.loads(l)["sid"]: json.loads(l) for l in open(a.faultless)}

    def rec_of(pid):
        for s in (a.runset, "main"):
            p = d / "runs" / s / "records" / (rid(pid) + ".json")
            if p.exists():
                return json.loads(p.read_text()), s
        return None, None

    def sid_of(pid):
        p = pid.split("|")
        return f"{p[0]}|{'|'.join(p[1:6])}|{p[7]}" if len(p) > 7 else None

    if a.ids:
        cands = [l.strip() for l in open(a.ids) if l.strip()]
    else:
        cands = []
        for pid, s in specs.items():
            if s.get("truth") != "different" or s.get("skip"):
                continue
            r, _ = rec_of(pid)
            f = fl.get(sid_of(pid), {}).get("verdict")
            if (r and r["verdict"] in ("PROVED", "BOUNDED")) or f == "EQUIVALENT":
                cands.append(pid)
    done = set()
    outp = Path(a.out)
    if outp.exists():
        done = {json.loads(l)["pair_id"] for l in open(outp)}
    so = replay.harness()
    print(f"{len(cands)} candidates, {len(cands) - len(done & set(cands))} to run", flush=True)
    with open(outp, "a", newline="\n") as fh:
        for pid in cands:
            if pid in done:
                continue
            spec = specs[pid]
            r, rs = rec_of(pid)
            if r is None or "inputs" not in r:
                fh.write(json.dumps({"pair_id": pid, "error": "no record with inputs"}) + "\n")
                continue
            consts = consts_of(spec)
            rng = random.Random(f"equiv|{pid}")
            half = a.runs // 2
            ins = [replay.random_values(r, spec, rng) for _ in range(half)] + \
                  [targeted_values(r, spec, rng, consts) for _ in range(a.runs - half)]
            st = native(spec, r, ins, so)
            g = grid(r, consts)
            gs = native(spec, r, g, so) if g else None
            fh.write(json.dumps({"pair_id": pid, "family": spec["family"], "site": (spec.get("variant") or {}).get("site"),
                                 "partner": spec.get("partner"), "record_set": rs, "checker": r.get("checker"),
                                 "checker_verdict": r["verdict"], "faultless": fl.get(sid_of(pid), {}).get("verdict"),
                                 "native_random_targeted": st, "native_grid": gs, "consts": consts}) + "\n")
            fh.flush()
            print(pid, r["verdict"], st["differ"], gs and gs["differ"], flush=True)
    print("finished", flush=True)


if __name__ == "__main__":
    main()
