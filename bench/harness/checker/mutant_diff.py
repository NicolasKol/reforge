"""Self-pair diff for planted faults (2026-12-03, CHECKER_04.md 6.4). Analysis tool; imports checker_pe_v04.py unchanged.

    python mutant_diff.py <mutants.jsonl> <pairs.jsonl> <mid> <out.json>

Side O = the B build's function unmutated, side M = the same function in the same build with the planted fault (patched
in loader memory exactly as mutants_pe.py does). Same binary, same layout: every raw difference is a real behaviour
difference, so nothing is masked. Both sides are explored exactly as checker.check explores (0.4's PESide04: same
inputs, shared uninitialised state, same budget). Then, for every pair of completed paths whose path conditions
overlap, each component is tested separately (is there an input on which it differs?):
  compared by 0.4    outcome, rax, written words of input regions / heap chunks, heap event sequence
  NOT compared       xmm0..xmm5 (xmm0 carries float / __m128 returns), callee-saved registers and rsp at return
                     (the ABI requires them preserved; a caller sees them), bytes written into the image's data
                     sections, the written-address sets themselves
For a component that can differ, the record has a witness (inputs + both values). Also listed: the disassembly around
the site, and every completed path of M that executes the site with a concrete input reaching it and the values of
all components on both sides at that input (the explored paths evaluated at one concrete input = a concrete replay).
"""
import json
import sys
import time

from funcprove_x64 import checker_pe_v04 as V
from funcprove_x64.checker_pe_v04 import C, PE, claripy

CALLEE = ["rbx", "rbp", "rsi", "rdi", "r12", "r13", "r14", "r15", "rsp"]
XMM = [f"xmm{i}" for i in range(6)]
GPRS = ["rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"]
SYMG = bool(int(__import__("os").environ.get("SYMG", "0")))   # 1: writable-section pages symbolic on first access
SITE = {}


class SideD(V.PESide04):
    """PESide04 + (a) a register snapshot just before the site executes (side M), (b) with SYMG=1, every page of a
    writable image section becomes a shared symbol 'gpage_<addr>' at its first access (read or write) instead of
    holding its initial-image bytes. Same binary on both sides, so the same page gets the same symbol."""

    def make_state(self):
        st = super().make_state()
        # registers committed per instruction (VEX otherwise defers PUTs to the block end, so a snapshot at a mid-block
        # instruction would show block-start values); semantics unchanged. Both sides alike.
        st.options.add(V.angr.options.NO_CROSS_INSN_OPT)
        if self.name == "B" and SITE:
            st.inspect.b("instruction", when=V.angr.BP_BEFORE, instruction=SITE["addr"], action=self._snap)
        if SYMG:
            st.globals["gpages"] = frozenset()
            st.inspect.b("mem_read", when=V.angr.BP_BEFORE, action=lambda s: self._g(s, s.inspect.mem_read_address))
            st.inspect.b("mem_write", when=V.angr.BP_BEFORE, action=lambda s: self._g(s, s.inspect.mem_write_address))
        return st

    def _snap(self, s):
        snap = {}
        for r in GPRS:
            v = getattr(s.regs, r)
            snap[r] = hex(s.solver.eval(v)) if not v.symbolic else ("sym:" + str(v)[:90])
        lst = SITE.setdefault("snaps", [])
        if len(lst) < 8:
            lst.append(snap)

    def _g(self, s, a):
        if a is None:
            return
        if isinstance(a, int):
            cands = [a]
        elif not a.symbolic:
            cands = [s.solver.eval(a)]
        else:
            try:
                cands = s.solver.eval_upto(a, 65)
            except Exception:  # noqa
                return
        pages = set(s.globals.get("gpages", frozenset()))
        new = False
        for x in cands:
            for nm, lo, hi, ex, wr in self.layout.secs:
                if wr and lo <= x < hi:
                    pg = x & ~0xFFF
                    if pg not in pages:
                        p0, p1 = max(pg, lo), min(pg + 0x1000, hi)
                        s.memory.store(p0, claripy.BVS(f"gpage_{p0:x}", (p1 - p0) * 8, explicit_name=True), inspect=False)
                        pages.add(pg)
                        new = True
                    break
        if new:
            s.globals["gpages"] = frozenset(pages)


def comps(side, s):
    out = {"outcome": s.globals["outcome"][0]}
    sm = V.summarize04(side, s)
    out["sig"] = sm["sig"]
    out["vals"] = dict(zip(sm["labels"], sm["vals"]))
    ret = s.globals["outcome"][0] == "return"
    out["regs"] = {r: getattr(s.regs, r) for r in (CALLEE + XMM)} if ret else {}
    wr = sorted(a for a in s.globals["written"] if side.addr_owner(a)[0] == "image")
    out["image_written"] = wr
    out["image_bytes"] = {a: s.memory.load(a, 1) for a in wr}
    out["written_set"] = frozenset(s.globals["written"])
    return out


def executes(side, s, addr, sizes):
    for b in s.history.bbl_addrs:
        if b not in sizes:
            try:
                sizes[b] = side.p.factory.block(b).size
            except Exception:  # noqa
                sizes[b] = 0
        if b <= addr < b + sizes[b]:
            return True
    return False


def main():
    mutp, pairs, mid, outp = sys.argv[1:5]
    m = next(json.loads(l) for l in open(mutp) if json.loads(l)["mid"] == mid)
    spec = next(json.loads(l) for l in open(pairs) if json.loads(l)["pair_id"] == m["pair_id"])
    budget = dict(spec["budget"], mem_mb=1800)
    if __import__("os").environ.get("DIFF_TIME"):          # longer budget for the symbolic-globals runs
        budget["time_s"] = int(__import__("os").environ["DIFF_TIME"])
    C.Side = SideD
    C.time = V.CLOCK
    inputs = {}
    O = SideD(spec["sides"]["B"], spec["proto"], "A", budget, inputs)
    M = SideD(spec["sides"]["B"], spec["proto"], "B", budget, inputs)
    O.load()
    M.load()
    mem = M.p.loader.memory
    old, new = bytes.fromhex(m["old"]), bytes.fromhex(m["new"])
    assert mem.load(m["addr"], len(old)) == old
    mem.store(m["addr"], new)
    res = {"mid": mid, "op": m["op"], "pair_id": m["pair_id"], "site": hex(m["addr"]), "insn": m["insn"],
           "patch": f"{m['old']} -> {m['new']}"}
    # disassembly around the site (O's bytes; M differs only at the patched bytes)
    ins = []
    walk = __import__("mutants_pe").walk(O.p, spec["sides"]["B"]["addr"])
    for i in walk:
        if i.address <= m["addr"] < i.address + i.size:
            SITE["addr"] = i.address          # the instruction holding the patched byte
        if abs(i.address - m["addr"]) <= 64:
            ins.append(("=> " if i.address <= m["addr"] < i.address + i.size else "   ") + f"{i.address:#x}: {i.mnemonic} {i.op_str}")
    res["disasm"] = ins
    res["symbolic_globals"] = SYMG
    t0 = V.CLOCK.time()
    for sd, share in ((O, 0.6), (M, 0.85)):
        try:
            sd.explore(t0 + budget["time_s"] * share)
        except Exception as e:  # noqa
            res.setdefault("explore_errors", []).append(f"{sd.name}: {type(e).__name__} {str(e)[:100]}")
    res["paths"] = {"O": len(O.completed), "M": len(M.completed),
                    "O_outcomes": [s.globals["outcome"][0] for s in O.completed],
                    "M_outcomes": [s.globals["outcome"][0] for s in M.completed]}
    res["flags"] = {k: {f: (sorted(v) if isinstance(v, set) else v) for f, v in sd.flags.items()
                        if f in ("cut_by_bound", "inbounds_narrowed", "addr_narrowed", "unsupported", "errored")}
                    for k, sd in (("O", O), ("M", M))}
    sizes = {}
    co = [(s, comps(O, s)) for s in O.completed]
    cm = [(s, comps(M, s), executes(M, s, m["addr"], sizes)) for s in M.completed]
    res["M_paths_executing_site"] = sum(1 for _, _, e in cm if e)
    diffs = []
    pairs_checked = 0
    for so, xo in co:
        for sm_, xm, ex in cm:
            slv = claripy.Solver(timeout=20000)
            slv.add(list(so.solver.constraints) + list(sm_.solver.constraints))
            if not slv.satisfiable():
                continue
            pairs_checked += 1
            items = []
            if xo["outcome"] != xm["outcome"]:
                items.append(("outcome", xo["outcome"], xm["outcome"], None))
            if xo["sig"] != xm["sig"]:
                items.append(("signature (heap events / written-word layout)", None, None, None))
            if xo["written_set"] != xm["written_set"]:
                items.append(("written address set", len(xo["written_set"]), len(xm["written_set"]), None))
            def test(name, a, b):
                if a.size() != b.size():
                    items.append((name, f"width {a.size()}", f"width {b.size()}", None))
                    return
                try:
                    if slv.satisfiable(extra_constraints=[a != b]):
                        va, vb = slv.batch_eval([a, b], 1, extra_constraints=[a != b])[0]
                        w = C.witness_from(slv, inputs, [a != b])
                        items.append((name, hex(va), hex(vb), {k: v for k, v in w.items() if v != "0x0"}))
                except claripy.errors.ClaripyError as e:
                    items.append((name, "solver", str(e)[:60], None))
            for k in sorted(set(xo["vals"]) & set(xm["vals"])):
                test(f"compared:{k}", xo["vals"][k], xm["vals"][k])
            for k in sorted(set(xo["regs"]) & set(xm["regs"])):
                test(f"not-compared:{k}", xo["regs"][k], xm["regs"][k])
            for a in sorted(set(xo["image_bytes"]) | set(xm["image_bytes"])):
                if a in xo["image_bytes"] and a in xm["image_bytes"]:
                    test(f"not-compared:image@{a:#x}", xo["image_bytes"][a], xm["image_bytes"][a])
                else:
                    items.append((f"not-compared:image@{a:#x}", a in xo["image_bytes"], a in xm["image_bytes"], None))
            diffs.append({"O": xo["outcome"], "M": xm["outcome"], "M_executes_site": ex,
                          "differs": [list(i) for i in items]})
    res["path_pairs_overlapping"] = pairs_checked
    res["path_pairs"] = diffs
    # concrete replay: one input per M path that executes the site; all components on both sides at that input
    reps = []
    for sm_, xm, ex in cm:
        if not ex:
            continue
        slv = claripy.Solver(timeout=20000)
        slv.add(list(sm_.solver.constraints))
        # pin EVERY leaf symbol that occurs (inputs, region contents, shared uninitialised state) so both sides are
        # evaluated at one and the same concrete point
        exprs = list(xm["vals"].values()) + list(xm["regs"].values()) + list(sm_.solver.constraints)
        for so, xo in co:
            exprs += list(xo["vals"].values()) + list(xo["regs"].values()) + list(so.solver.constraints)
        leafs = {}
        for e in exprs:
            for lf in C.leaves(e):
                if lf.op == "BVS":
                    leafs[lf.args[0]] = lf
        names = sorted(leafs)
        try:
            vals = slv.batch_eval([leafs[n] for n in names], 1)[0]
        except Exception:  # noqa
            continue
        fix = [leafs[n] == v for n, v in zip(names, vals)]
        rep = {"inputs": {n: hex(v) for n, v in zip(names, vals) if n in inputs and v}, "pinned_symbols": len(names),
               "M": {}, "O": {}}
        slv.add(fix)
        for k, v in list(xm["vals"].items()) + [(r, xm["regs"][r]) for r in xm["regs"]]:
            rep["M"][k] = hex(slv.eval(v, 1)[0])
        for so, xo in co:
            s2 = claripy.Solver(timeout=20000)
            s2.add(list(so.solver.constraints) + list(sm_.solver.constraints) + fix)
            if s2.satisfiable():
                for k, v in list(xo["vals"].items()) + [(r, xo["regs"][r]) for r in xo["regs"]]:
                    rep["O"][k] = hex(s2.eval(v, 1)[0])
                rep["O_outcome"] = xo["outcome"]
                break
        rep["M_outcome"] = xm["outcome"]
        rep["differ_at_this_input"] = sorted(k for k in rep["M"] if k in rep["O"] and rep["M"][k] != rep["O"][k])
        reps.append(rep)
    res["replay"] = reps[:4]
    res["site_registers_M"] = SITE.get("snaps", [])
    res["time_s"] = round(V.CLOCK.time() - t0, 1)
    json.dump(res, open(outp, "w"), indent=1, default=str)
    nd = sorted({d[0] for p in diffs for d in p["differs"]})
    print(mid, m["op"], "site paths", res["M_paths_executing_site"], "differs:", nd[:8], flush=True)


if __name__ == "__main__":
    main()
