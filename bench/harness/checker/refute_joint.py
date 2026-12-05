"""Joint witness check for REFUTED records whose differing values depend on shared lazy-region inputs (2026-12-02
night, PROOF_OPENTTD.md addendum). Analysis tool, not a checker version: imports checker_pe.py (0.2) / checker.py
unchanged. Both sides in one process (OpenTTD only: ~1 GB).

    python refute_joint.py <pairs.jsonl> <record.json> <out.json>

Explores A and B as checker.check does (shared input symbols, same exploration shares). For every pair of
witness-feasible paths with equal structure and every compared value whose expressions differ:
  masked_equal  the two expressions are equal once image-address constants (0x14xxxxxxx) are masked
  sat           some input satisfying both path conditions and the witness makes the values differ
  model         the two values under that input
"""
import json
import re
import sys
import time

from funcprove_x64 import checker_pe as PE
from funcprove_x64.checker_pe import C, claripy

IMG = re.compile(r"0x14[0-9a-f]{6,7}")


def main():
    pairs, recf, out = sys.argv[1:4]
    rec = json.load(open(recf))
    spec = next(s for s in (json.loads(l) for l in open(pairs)) if s["pair_id"] == rec["pair_id"])
    budget = dict(spec["budget"], **rec.get("budget", {}))
    C.Side = PE.PESide
    C.normalise_ptr = PE.pe_normalise
    C.abi.readonly_reader = lambda binary: []
    inputs, sides = {}, {}
    for nm in ("A", "B"):
        sides[nm] = PE.PESide(spec["sides"][nm], spec["proto"], nm, budget, inputs)
        sides[nm].load()
    t0 = time.time()
    for nm in ("A", "B"):
        sides[nm].explore(t0 + budget["time_s"] * (0.6 if nm == "A" else 0.85))
    w = rec["witness"]["inputs"]
    wc = [claripy.BVS(n, inputs[n][0], explicit_name=True) == int(v, 16) for n, v in w.items() if n in inputs]
    res = {"pair_id": rec["pair_id"], "pairs": []}
    sa = [(s, C.summarize(sides["A"], s)) for s in sides["A"].completed]
    sb = [(s, C.summarize(sides["B"], s)) for s in sides["B"].completed]
    for x, mx in sa:
        for y, my in sb:
            if mx["sig"] != my["sig"]:
                continue
            slv = claripy.Solver(timeout=20000)
            slv.add(list(x.solver.constraints) + list(y.solver.constraints) + wc)
            if not slv.satisfiable():
                continue
            items = []
            for i, (p, q) in enumerate(zip(mx["vals"], my["vals"])):
                if p is q or (not p.symbolic and not q.symbolic and x.solver.eval(p) == y.solver.eval(q)):
                    continue
                me = IMG.sub("IMG", str(p)) == IMG.sub("IMG", str(q))
                try:
                    sat = slv.satisfiable(extra_constraints=[p != q])
                except Exception as e:  # noqa
                    sat = f"error {type(e).__name__}"
                it = {"i": i, "masked_equal": me, "sat": sat, "expr_a": str(p)[:300], "expr_b": str(q)[:300]}
                if sat is True:
                    m = slv.batch_eval([p, q], 1, extra_constraints=[p != q])[0]
                    it["model"] = [hex(m[0]), hex(m[1])]
                items.append(it)
            res["pairs"].append({"outcome": x.globals["outcome"][0], "items": items})
    json.dump(res, open(out, "w"), indent=1, default=str)
    print(rec["pair_id"], len(res["pairs"]), "feasible equal-structure pairs")


if __name__ == "__main__":
    main()
