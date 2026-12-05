"""Witness replay for REFUTED records (2026-12-02 night, PROOF_OPENTTD.md 9.3 addendum). Analysis tool, not a
checker version: it imports checker_pe.py (0.2) / checker.py unchanged and changes nothing in them.

    python refute_replay.py <pairs.jsonl> <record.json> <A|B> <out.json>      (inside the proofcheck/angr image)

One side per process (memory: a Godot side alone peaks at ~1.6 GB). The side is built and explored exactly as in
checker.check (same Side class, budget and exploration share; clock started after the load, as in 0.3). Then, for
every completed path:
  - the structural signature and the compared value list (checker.summarize, the PE override included), each value
    evaluated under the record's witness inputs, with a flag whether the value is still free under them;
  - every 8-byte word of every heap chunk the function wrote, evaluated under the witness, with the image section it
    points into (if any) - image addresses differ between builds;
  - the outcome and the fault sites.
Comparing the A and B outputs (refute_compare.py) shows which compared value differs and what it is.
"""
import json
import os
import sys
import time

from angr import claripy

from funcprove_x64 import checker_pe as PE
from funcprove_x64.checker_pe import C


def section_of(v, secs):
    for name, lo, size in secs:
        if lo <= v < lo + size:
            return name, v - lo
    return None


def main():
    pairs, recf, nm, out = sys.argv[1:5]
    rec = json.load(open(recf))
    spec = next(s for s in (json.loads(l) for l in open(pairs)) if s["pair_id"] == rec["pair_id"])
    spec["budget"] = dict(spec["budget"], **rec.get("budget", {}))
    budget = spec["budget"]
    C.Side = PE.PESide
    C.normalise_ptr = PE.pe_normalise
    C.abi.readonly_reader = lambda binary: []
    inputs = {}
    side = PE.PESide(spec["sides"][nm], spec["proto"], nm, budget, inputs)
    t = time.time()
    side.load()
    load_s = time.time() - t
    t0 = time.time()
    share = budget.get("explore_share", 0.6) if nm == "A" else 0.85
    res = {"pair_id": rec["pair_id"], "side": nm, "load_s": round(load_s, 1), "addr": hex(spec["sides"][nm]["addr"]),
           "image_sections": [(n, hex(lo), size) for n, lo, size in side.image_sections]}
    try:
        side.explore(t0 + budget["time_s"] * share)
        res["explore"] = "ok"
    except Exception as e:  # noqa
        res["explore"] = f"{type(e).__name__}: {str(e)[:200]}"
    res["explore_s"] = round(time.time() - t0, 1)
    res["flags"] = {k: (sorted(v) if isinstance(v, set) else v) for k, v in side.flags.items()}
    w = (rec.get("witness") or {}).get("inputs", {})
    wc = [claripy.BVS(n, inputs[n][0], explicit_name=True) == int(v, 16) for n, v in w.items() if n in inputs]
    res["witness_inputs_used"] = sorted(n for n in w if n in inputs)
    paths = []
    for s in side.completed:
        sm = C.summarize(side, s)
        p = {"outcome": list(s.globals["outcome"]), "sig": [str(x) for x in sm["sig"]],
             "witness_feasible": bool(s.solver.satisfiable(extra_constraints=wc))}
        if "--pc" in sys.argv:   # path constraints, for structural refutations (which input takes which path)
            p["constraints"] = [str(c)[:600] for c in s.solver.constraints][:40]
        if p["witness_feasible"]:
            vals = []
            for v in sm["vals"]:
                x = s.solver.eval(v, extra_constraints=wc)
                free = len(s.solver.eval_upto(v, 2, extra_constraints=wc)) > 1
                vals.append({"bits": v.size(), "value": hex(x), "free": free, "vars": sorted(v.variables)[:6]})
            p["vals"] = vals
            chunks = sorted(s.globals.get("heap_chunks", {}).items())
            wr = s.globals["written"]
            words = []
            for ci, (addr, ln) in enumerate(chunks):
                for off in range(0, ln, 8):
                    mask = "".join("w" if addr + off + i in wr else "." for i in range(min(8, ln - off)))
                    if "w" not in mask:
                        continue
                    v = s.memory.load(addr + off, min(8, ln - off), endness="Iend_LE")
                    x = s.solver.eval(v, extra_constraints=wc)
                    sec = section_of(x, side.image_sections)
                    words.append({"chunk": ci, "len": ln, "off": off, "mask": mask, "value": hex(x),
                                  "image": [sec[0], hex(sec[1])] if sec else None})
            p["heap_words"] = words
            p["heap_events"] = str(s.globals.get("heap_events", ()))[:400]
        paths.append(p)
    res["paths"] = paths
    json.dump(res, open(out, "w"), indent=1, default=str)
    print(rec["pair_id"], nm, res["explore"], len(paths), "paths")


if __name__ == "__main__":
    main()
