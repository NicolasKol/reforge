"""Was a planted fault executed? (2026-12-03 night, CHECKER_04.md 6.3). Analysis tool; imports checker_pe_v04.py
unchanged. For each mutant: side B alone, patched exactly as mutants_pe.py does, explored as checker.check explores
side B (budget from the spec, memory from MUT_MEM); then, over the completed paths, whether any path executed the
basic block that contains the mutated byte.

    python mutant_reach.py <mutants.jsonl> <pairs.jsonl> <out.jsonl> [mid ...]
"""
import json
import os
import sys
import time

from funcprove_x64 import checker_pe_v04 as V


def main():
    mutp, pairs, outp = sys.argv[1:4]
    only = set(sys.argv[4:])
    specs = {json.loads(l)["pair_id"]: json.loads(l) for l in open(pairs)}
    done = set()
    if os.path.exists(outp):
        done = {json.loads(l)["mid"] for l in open(outp)}
    V.C.Side = V.PESide04
    V.C.time = V.CLOCK
    for l in open(mutp):
        m = json.loads(l)
        if m["op"] == "none" or m["mid"] in done or (only and m["mid"] not in only):
            continue
        spec = specs[m["pair_id"]]
        budget = dict(spec["budget"])
        if os.environ.get("MUT_MEM"):
            budget["mem_mb"] = int(os.environ["MUT_MEM"])
        side = V.PESide04(spec["sides"]["B"], spec["proto"], "B", budget, {})
        side.load()
        mem = side.p.loader.memory
        old, new = bytes.fromhex(m["old"]), bytes.fromhex(m["new"])
        assert mem.load(m["addr"], len(old)) == old
        mem.store(m["addr"], new)
        t0 = V.CLOCK.time()
        res = {"mid": m["mid"], "op": m["op"], "pair_id": m["pair_id"], "addr": hex(m["addr"])}
        try:
            side.explore(t0 + budget["time_s"] * 0.85)
            res["explore"] = "ok"
        except Exception as e:  # noqa
            res["explore"] = f"{type(e).__name__}: {str(e)[:120]}"
        sizes, hit, outcomes = {}, 0, {}
        for s in side.completed:
            o = s.globals["outcome"][0]
            outcomes[o] = outcomes.get(o, 0) + 1
            for b in s.history.bbl_addrs:
                if b not in sizes:
                    try:
                        sizes[b] = side.p.factory.block(b).size
                    except Exception:  # noqa
                        sizes[b] = 0
                if b <= m["addr"] < b + sizes[b]:
                    hit += 1
                    break
        res.update(completed=len(side.completed), paths_executing_site=hit, outcomes=outcomes,
                   time_s=round(V.CLOCK.time() - t0, 2))
        with open(outp, "a", newline="\n") as fo:
            fo.write(json.dumps(res) + "\n")
        print(m["mid"], m["op"], res["explore"], hit, "/", len(side.completed), flush=True)


if __name__ == "__main__":
    main()
