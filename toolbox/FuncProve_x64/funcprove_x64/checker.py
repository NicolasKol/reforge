"""Bounded symbolic equivalence checker for two compiled x86-64 functions (angr 10 / claripy / Z3).

Usage (inside the proofcheck image):  python checker.py <pair_spec.json> <record_out.json>

The equivalence definition, the input/output model and the verdict vocabulary are documented in
README.md next to this file and copied into every record ("definition" field).
"""
import hashlib
import json
import logging
import os
import sys
import time
import traceback

import psutil

import angr
from angr import claripy
from angr.concretization_strategies import SimConcretizationStrategy
from angr.errors import SimSegfaultException

from funcprove_x64 import procs
from funcprove_x64.procs import Unsupported
from funcprove_x64 import outtrace as tr
from funcprove_x64 import abi

logging.getLogger("angr").setLevel(logging.ERROR)
logging.getLogger("cle").setLevel(logging.ERROR)
logging.getLogger("pyvex").setLevel(logging.ERROR)

CHECKER_VERSION = "proof_check/0.3"
REGION_BASE = 0x10000000
REGION_STRIDE = 0x100000
REGION_SIZE = 0x1000
RET_REGION = REGION_BASE + 0xF0 * REGION_STRIDE
RET_ADDR = 0x0DEAD000
STACK_TOP = 0x7FF000000000
STACK_WINDOW = 0x10000
STREAM_MARK = {"stdout": 0x50000001, "stderr": 0x50000002}
INT_REGS = ["rdi", "rsi", "rdx", "rcx", "r8", "r9"]

DEFINITION = {
    "inputs": "integer/pointer/float parameters per the reference DWARF prototype; pointer parameters point to "
              "distinct, non-null, page-aligned %d-byte regions at fixed addresses (identical in both runs) whose "
              "contents are symbolic; writable non-pointer globals present in both binaries (matched by name) "
              "start symbolic; all other memory is the binary's initial image" % REGION_SIZE,
    "outputs": "outcome (return/exit/abort/fault; an integer division trap - zero divisor, unsigned quotient "
               "overflow, signed INT_MIN / -1 with a sign-extended dividend - is a fault); return value masked to the "
               "declared type (struct returns: member bytes only; char* returns: the NUL-terminated string); final "
               "bytes of the parameter regions and of matched globals that either function wrote, including writes "
               "made inside library models; heap allocation sequence and the chunk bytes the function wrote; "
               "normalised stdout/stderr trace. If every path of both functions ends in a fault the pair is "
               "GAVE_UP (vacuous), not PROVED",
    "memory_model": "a symbolic address must stay inside the region its base points into (parameter region, stack "
                    "window, heap chunk, named data object, else binary section; writes only into writable ones); a pointer loaded from input "
                    "memory must point into a parameter region or the heap; inputs violating this are excluded "
                    "(recorded as narrowing); concrete accesses to unmapped pages end the path with outcome 'fault'; stack bytes and malloc'd bytes "
                    "the function did not write are unconstrained and distinct per side",
    "calls": "calls to code inside the binary are executed; library calls use the models in procs.py "
             "(OUTPUT, EXACT, UF with Ackermann constraints, HEAP); any other library call is UNSUPPORTED",
    "bound": "a path is cut when, at one call site (block address, return address of the current frame), it re-enters "
             "a basic block more than visit_bound times with a new path constraint added since the previous entry; "
             "loops and recursion with concrete trip counts are never cut (they are limited by the time budget)",
}


class Budget(Exception):
    def __init__(self, what):
        super().__init__(what)
        self.what = what


# --------------------------------------------------------------------------- memory strategy
def leaves(e):
    out, stack, seen = [], [e], set()
    while stack:
        x = stack.pop()
        if not isinstance(x, claripy.ast.Base) or id(x) in seen:
            continue
        seen.add(id(x))
        if x.is_leaf():
            if x.symbolic:
                out.append(x)
        else:
            stack.extend(x.args)
    return out


class RegionStrategy(SimConcretizationStrategy):
    """Resolve a symbolic address to *all* its feasible values inside the region it is based on.

    Provenance: the address is evaluated with every symbolic leaf set to 0. If that base value lies
    in a parameter region / the stack / a heap chunk / a binary section, the address must stay in
    that same region (for writes: the section must be writable). If the base lies nowhere (a pointer
    loaded from input memory), the address must lie in some input region (parameters, struct-return
    region, heap). Inputs violating this are excluded (constraint added, 'inbounds_narrowed'); if no
    input satisfies it the path faults. More than `limit` values -> restricted to `limit` of them
    ('addr_narrowed')."""

    def __init__(self, limit=256, write=False):
        super().__init__()
        self.limit = limit
        self.write = write

    def _concretize(self, memory, addr, **kwargs):
        st = memory.state
        R = st.globals["regions"]
        lv = leaves(addr)
        try:
            base = st.solver.eval(addr, extra_constraints=[v == 0 for v in lv]) if lv else st.solver.eval(addr)
        except Exception:
            base = None
        allowed = None
        chunks = [(a, a + max(n, 1)) for a, n in st.globals.get("heap_chunks", {}).items()]
        if base is not None and procs.HEAP_BASE <= base < procs.HEAP_LIMIT:
            allowed = [c for c in chunks if c[0] <= base < c[1]] or []
        if base is not None and allowed is None:
            # a base inside a named data object: the address must stay inside that object
            for lo, hi, wr in st.globals.get("objects", ()):
                if lo <= base < hi:
                    allowed = [] if (self.write and not wr) else [(lo, hi)]
                    break
        if base is not None and allowed is None:
            for kind, lo, hi, wr in R:
                if lo <= base < hi:
                    if self.write and not wr:
                        allowed = []
                    else:
                        allowed = [(lo, hi)]
                    break
        if allowed is None:
            allowed = [(lo, hi) for kind, lo, hi, wr in R if kind == "param"] + chunks
        if not allowed:
            raise SimSegfaultException(base or 0, "symbolic write based in a read-only section")
        # the access size is not passed to strategies: keep a 16-byte margin (widest SSE access) at the
        # end of each region so that no candidate straddles into an unmapped page
        objs = st.globals.get("objects", ())
        is_obj = {(lo, hi) for lo, hi, _ in objs}
        allowed = [(lo, hi) if ((lo, hi) in is_obj or hi - lo <= 64) else (lo, hi - 16) for lo, hi in allowed]
        cond = claripy.Or(*[claripy.And(addr >= lo, addr < hi) for lo, hi in allowed])
        if st.solver.satisfiable(extra_constraints=[claripy.Not(cond)]):
            if not st.solver.satisfiable(extra_constraints=[cond]):
                raise SimSegfaultException(base or 0, "symbolic address outside its base region")
            st.add_constraints(cond)
            st.globals["inbounds_narrowed"] = st.globals.get("inbounds_narrowed", 0) + 1
        lo, hi = st.solver.min(addr), st.solver.max(addr)
        if hi - lo < self.limit:
            # every feasible value lies in [lo, hi]; infeasible candidates only add dead ITE branches
            return list(range(lo, hi + 1))
        vals = st.solver.eval_upto(addr, self.limit + 1)
        if len(vals) > self.limit:
            vals = vals[: self.limit]
            st.add_constraints(claripy.Or(*[addr == v for v in vals]))
            st.globals["addr_narrowed"] = st.globals.get("addr_narrowed", 0) + 1
        return vals


class Done(angr.SimProcedure):
    NO_RET = True

    def run(self):
        self.state.globals["outcome"] = ("return",)
        self.exit(0)


from funcprove_x64.abi import int_width, is_float, member_mask, type_size, struct_classes, region_ptr_offsets, normalise_ptr  # noqa: E402


# --------------------------------------------------------------------------- one side
class Side:
    def __init__(self, spec, proto, name, budget, shared_inputs):
        self.spec = spec
        self.proto = proto
        self.name = name
        self.budget = budget
        self.inputs = shared_inputs  # name -> (bits, kind, extra) ; shared across sides
        self.flags = {"cut_by_bound": 0, "inbounds_narrowed": 0, "addr_narrowed": 0, "string_narrowed": 0, "errored": [],
                      "unsupported": set(), "unconstrained": 0, "steps": 0, "explore_s": 0.0}
        self.completed = []

    def load(self):
        self.p = angr.Project(self.spec["binary"], auto_load_libs=False, main_opts={"base_addr": 0x400000})
        mo = self.p.loader.main_object
        self.sections = [(s.vaddr, s.vaddr + s.memsize, bool(s.is_writable)) for s in mo.sections
                         if s.vaddr and s.memsize and s.is_readable]
        # hook imports
        self.models_used = {}
        for name in self.spec.get("imports", []):
            if name in ("__libc_start_main", "__gmon_start__"):
                continue
            if name in procs.MODELS:
                cls, kind = procs.MODELS[name]
                self.p.hook_symbol(name, cls(display_name=name), replace=True)
                self.models_used[name] = kind
            elif name in procs.ANGR_OWN:
                self.models_used[name] = procs.ANGR_OWN[name]
            elif name in ("stdout", "stderr", "stdin"):
                continue
            else:
                self.p.hook_symbol(name, procs.UnsupportedCall(display_name=name), replace=True)
                self.models_used[name] = "UNSUPPORTED"
        self.p.hook(RET_ADDR, Done())

    def make_state(self):
        p = self.p
        opts_add = {angr.options.SYMBOL_FILL_UNCONSTRAINED_MEMORY, angr.options.SYMBOL_FILL_UNCONSTRAINED_REGISTERS,
                    angr.options.STRICT_PAGE_ACCESS}
        opts_rm = set(angr.options.unicorn) | {angr.options.LAZY_SOLVES}
        st = p.factory.blank_state(addr=self.spec["addr"], add_options=opts_add, remove_options=opts_rm)
        st.globals["side"] = self.name
        regions = []
        # stack
        rsp = STACK_TOP - 0x1000 - 8   # SysV: rsp+8 is 16-byte aligned at function entry
        st.memory.map_region(STACK_TOP - STACK_WINDOW - 0x1000, STACK_WINDOW + 0x2000, 3)
        # explicit symbolic fill: angr 10.0.7 returns short values for misaligned reads that overlap
        # memory it filled lazily (angr_partial_read_repro.py), so no read may hit lazily-filled memory
        st.memory.store(STACK_TOP - STACK_WINDOW - 0x1000,
                        claripy.BVS(f"uninit_stack_{self.name}", (STACK_WINDOW + 0x2000) * 8, explicit_name=True))
        st.regs.rsp = rsp
        st.regs.rbp = claripy.BVS("reg_rbp_init", 64, explicit_name=True)
        st.memory.store(rsp, claripy.BVV(RET_ADDR, 64), endness="Iend_LE")
        regions.append(("stack", STACK_TOP - STACK_WINDOW, STACK_TOP, True))
        # binary sections
        for lo, hi, wr in self.sections:
            regions.append(("section", lo, hi, wr))
        regions.append(("heap", procs.HEAP_BASE, procs.HEAP_LIMIT, True))
        st.memory.map_region(procs.HEAP_BASE, procs.HEAP_LIMIT - procs.HEAP_BASE, 3)
        # parameters
        params = self.proto["params"]
        ret = self.proto["ret"]
        int_i, fp_i = 0, 0
        self.region_list = []  # (name, addr, size)
        self.abi = []          # (location, input name, width, signed) for the native harness
        if ret["k"] in ("struct", "union") and struct_classes(ret) is None:
            st.memory.map_region(RET_REGION, REGION_SIZE, 3)
            st.regs.rdi = RET_REGION
            self.abi.append(("rdi", "region:ret", 64, False))
            int_i = 1
            regions.append(("param", RET_REGION, RET_REGION + REGION_SIZE, True))
            self.region_list.append(("ret", RET_REGION, REGION_SIZE))
            self._decl_input("in:ret", REGION_SIZE * 8, "region", RET_REGION)
            st.memory.store(RET_REGION, self._sym("in:ret"))
        elif ret["k"] in ("struct", "union"):
            cl = struct_classes(ret)
            if "SSE" in cl:
                raise Unsupported("proto:struct return with float members")
        for i, prm in enumerate(params):
            t = prm["t"]
            k = t["k"]
            if k == "ptr" and t["to"]["k"] == "func":
                raise Unsupported("proto:function-pointer parameter")
            if k in ("struct", "union"):
                raise Unsupported("proto:struct passed by value")
            if is_float(t):
                if fp_i >= 8:
                    raise Unsupported("proto:>8 float params")
                bits = t["size"] * 8
                nm = f"f{i}"
                self._decl_input(nm, bits, "float", None)
                st.registers.store(f"xmm{fp_i}", claripy.Concat(claripy.BVV(0, 128 - bits), self._sym(nm)))
                self.abi.append((f"xmm{fp_i}", nm, bits, False))
                fp_i += 1
                continue
            if int_i >= 6:
                raise Unsupported("proto:>6 integer params")
            if k == "ptr":
                addr = REGION_BASE + i * REGION_STRIDE
                st.memory.map_region(addr, REGION_SIZE, 3)
                nm = f"in:p{i}"
                self._decl_input(nm, REGION_SIZE * 8, "region", addr)
                st.memory.store(addr, self._sym(nm))
                setattr(st.regs, INT_REGS[int_i], addr)
                self.abi.append((INT_REGS[int_i], f"region:p{i}", 64, False))
                regions.append(("param", addr, addr + REGION_SIZE, True))
                self.region_list.append((f"p{i}", addr, REGION_SIZE))
            else:
                w, signed = int_width(t)
                if w is None:
                    raise Unsupported(f"proto:param kind {k}")
                nm = f"a{i}"
                self._decl_input(nm, w, "int", signed)
                v = self._sym(nm)
                v = v.sign_extend(64 - w) if signed else v.zero_extend(64 - w)
                if w < 32:  # de facto ABI: callers extend sub-int args to 32 bits; upper half undefined
                    v = claripy.Concat(claripy.BVV(0, 32), v[31:0])
                setattr(st.regs, INT_REGS[int_i], v)
                self.abi.append((INT_REGS[int_i], nm, w, bool(signed)))
            int_i += 1
        if self.proto.get("variadic"):
            raise Unsupported("proto:variadic function")
        # globals
        self.globals_map = {}  # addr range -> name
        for g in self.spec["globals"]:
            a = g["addr"][self.name]
            self.globals_map[g["name"]] = (a, g["size"])
            if g["symbolic"]:
                nm = f"g:{g['name']}"
                self._decl_input(nm, g["size"] * 8, "global", g["name"])
                st.memory.store(a, self._sym(nm))
        self.side_objects = self.spec.get("objects", [])  # all data objects of this binary: name, addr, size
        # pointer fields (from DWARF types) in matched globals and parameter regions: compared by target
        self.ptr_offs = {("global", g["name"]): set(g.get("ptr_offsets", [])) for g in self.spec["globals"]}
        for i, prm in enumerate(self.proto["params"]):
            if prm["t"]["k"] == "ptr":
                self.ptr_offs[("region", f"p{i}")] = region_ptr_offsets(prm["t"]["to"])
        for sname, a in self.spec.get("streams", {}).items():
            st.memory.store(a, claripy.BVV(STREAM_MARK[sname], 64), endness="Iend_LE")
        st.globals["stream_names"] = {v: k for k, v in STREAM_MARK.items()}
        st.globals["regions"] = regions
        st.globals["objects"] = tuple((o["addr"], o["addr"] + o["size"], o.get("section") in (".data", ".bss"))
                                      for o in self.side_objects if o["size"] and o.get("section") in (".data", ".bss", ".rodata"))
        st.globals["visits"] = {}
        st.globals["written"] = frozenset()
        # strategies
        st.memory.read_strategies = [RegionStrategy(self.budget.get("addr_limit", 256))]
        st.memory.write_strategies = [RegionStrategy(self.budget.get("addr_limit", 256), write=True)]
        st.inspect.b("mem_write", when=angr.BP_AFTER, action=self._on_write)
        self.divfaults = []
        # VEX emits an Ijk_SigFPE_IntDiv exit for a zero divisor; angr drops that successor by default
        st.options.add(angr.options.PRODUCE_ZERODIV_SUCCESSORS)
        # the per-expression breakpoint is costly; it is armed only while a block that divides executes
        self._divblocks = {}
        st.inspect.b("irsb", when=angr.BP_BEFORE, action=self._on_irsb)
        return st

    def _on_irsb(self, state):
        a = state.inspect.address
        if isinstance(a, int) or not getattr(a, "symbolic", True):
            a = a if isinstance(a, int) else state.solver.eval(a)
        else:
            return
        has = self._divblocks.get(a)
        if has is None:
            try:
                ops = self.p.factory.block(a).vex.operations
                has = any(o.startswith("Iop_DivMod") and "F" not in o[10:] for o in ops)
            except Exception:  # noqa  (not liftable here: the engine reports it)
                has = False
            self._divblocks[a] = has
        armed = [b for b in state.inspect._breakpoints["expr"] if b.action == self._on_expr]
        if has and not armed:
            state.inspect.b("expr", when=angr.BP_BEFORE, action=self._on_expr)
        elif not has:
            for b in armed:
                state.inspect.remove_breakpoint("expr", bp=b)

    def _on_expr(self, state):
        """x86 div/idiv trap (SIGFPE). VEX already exits with Ijk_SigFPE_IntDiv on a zero divisor (kept via
        PRODUCE_ZERODIV_SUCCESSORS); this adds the quotient-overflow trap. Unsigned: exact (high half >= divisor).
        Signed: INT_MIN / -1 with the dividend sign-extended from the low half (GCC's cltd/cqto pattern); a
        genuinely wider signed dividend is not modelled (under-approximation, recorded in the definition).
        Forks a fault path under the condition and continues under its negation."""
        e = state.inspect.expr
        op = getattr(e, "op", "")
        if not op.startswith("Iop_DivMod") or "F" in op[10:]:
            return
        def val(a):
            if hasattr(a, "tmp"):
                return state.scratch.tmp_expr(a.tmp)
            return claripy.BVV(a.con.value, a.con.size)
        n, d = val(e.args[0]), val(e.args[1])
        w = len(d)
        if len(n) != 2 * w:
            return
        if "DivModS" in op:
            cond = claripy.And(d == claripy.BVV((1 << w) - 1, w), n == claripy.BVV((1 << (2 * w)) - (1 << (w - 1)), 2 * w))
        else:
            cond = claripy.And(d != 0, claripy.UGE(n[2 * w - 1:w], d))
        if not state.solver.satisfiable(extra_constraints=[cond]):
            return
        f = state.copy()
        f.add_constraints(cond)
        f.globals["outcome"] = ("fault",)
        self.divfaults.append(f)
        if len(self.flags.setdefault("faults", [])) < 5:
            self.flags["faults"].append("@%#x division overflow trap possible" % state.scratch.ins_addr)
        state.add_constraints(claripy.Not(cond))

    def _decl_input(self, nm, bits, kind, extra):
        if nm in self.inputs:
            assert self.inputs[nm][0] == bits, nm
        else:
            self.inputs[nm] = (bits, kind, extra)

    def _sym(self, nm):
        return claripy.BVS(nm, self.inputs[nm][0], explicit_name=True)

    @staticmethod
    def _on_write(state):
        a = state.inspect.mem_write_address
        ln = state.inspect.mem_write_length
        if ln is None:   # stores made by SimProcedures (memset, memcpy, ...) carry no explicit length
            ex = state.inspect.mem_write_expr
            if ex is None:
                return
            ln = len(ex) // 8
        if not isinstance(ln, int):
            ln = state.solver.eval(ln) if not ln.symbolic else state.solver.max(ln)
        if isinstance(a, int):
            addrs = [a]
        elif not a.symbolic:
            addrs = [state.solver.eval(a)]
        else:
            addrs = state.solver.eval_upto(a, 257)
        w = set(state.globals["written"])
        for x in addrs:
            if STACK_TOP - STACK_WINDOW - 0x1000 <= x < STACK_TOP + 0x1000:
                continue
            for i in range(ln):
                w.add(x + i)
        state.globals["written"] = frozenset(w)

    def explore(self, deadline):
        t0 = time.time()
        st = self.make_state()
        simgr = self.p.factory.simgr(st, resilience=True, save_unconstrained=True)
        k = self.budget["visit_bound"]
        proc = psutil.Process()
        while simgr.active:
            if time.time() > deadline:
                raise Budget("time")
            if proc.memory_info().rss > self.budget["mem_mb"] * 1024 * 1024:
                raise Budget("memory")
            if len(simgr.active) > self.budget["max_states"]:
                raise Budget("states")
            simgr.step()
            self.flags["steps"] += 1
            keep = []
            for s in simgr.active:
                jk = s.history.jumpkind or ""
                if jk.startswith("Ijk_Sig"):      # signal exit taken (division by zero): a fault outcome
                    s.globals["outcome"] = ("fault",)
                    self.divfaults.append(s)
                    if len(self.flags.setdefault("faults", [])) < 5:
                        self.flags["faults"].append("@%#x %s" % (s.addr, jk))
                    continue
                if self.p.is_hooked(s.addr) or self.p.loader.find_plt_stub_name(s.addr) is not None:
                    keep.append(s)
                    continue
                key = (s.addr, s.callstack.ret_addr)
                ncons = len(s.solver.constraints)
                v = dict(s.globals["visits"])
                c, last = v.get(key, (0, -1))
                if ncons > last:          # count a revisit only if a symbolic decision was taken since
                    c += 1
                v[key] = (c, ncons)
                s.globals["visits"] = v
                if c > k:
                    self.flags["cut_by_bound"] += 1
                else:
                    keep.append(s)
            simgr.stashes["active"] = keep
        self.completed.extend(f for f in self.divfaults if f.satisfiable())
        for s in simgr.deadended:
            if "outcome" in s.globals:
                self.completed.append(s)
            else:
                self.flags["errored"].append("deadended without outcome @%#x" % s.addr)
        for e in simgr.errored:
            err = e.error
            if isinstance(err, Unsupported):
                self.flags["unsupported"].add(err.construct)
            elif isinstance(err, SimSegfaultException) or "Segfault" in type(err).__name__:
                s = e.state
                s.globals["outcome"] = ("fault",)
                self.completed.append(s)
                if len(self.flags.setdefault("faults", [])) < 5:
                    self.flags["faults"].append("@%#x %s" % (s.addr, str(err)[:160]))
            else:
                self.flags["errored"].append(f"{type(err).__name__}: {str(err)[:200]} @%#x" % e.state.addr)
        self.flags["unconstrained"] = len(simgr.unconstrained)
        if simgr.unconstrained:
            self.flags["unsupported"].add("control:symbolic jump target")
        for s in self.completed:
            self.flags["inbounds_narrowed"] += s.globals.get("inbounds_narrowed", 0)
            self.flags["addr_narrowed"] += s.globals.get("addr_narrowed", 0)
            self.flags["string_narrowed"] += s.globals.get("string_narrowed", 0)
        self.flags["explore_s"] = round(time.time() - t0, 3)

    # ---- output extraction (lazy, per state)
    def ret_component(self, s):
        """Return ('kind', payload) for the return value."""
        ret = self.proto["ret"]
        k = ret["k"]
        if k == "void":
            return None
        if is_float(ret):
            return ("bits", s.regs.xmm0[ret["size"] * 8 - 1:0])
        if k in ("struct", "union"):
            cl = struct_classes(ret)
            mask = sorted(member_mask(ret))
            if cl is None:
                return ("bytes", [s.memory.load(RET_REGION + o, 1) for o in mask])
            raw = claripy.Concat(s.regs.rdx, s.regs.rax)  # little-endian: rax holds bytes 0..7
            return ("bytes", [raw[o * 8 + 7:o * 8] for o in mask])
        if k == "ptr":
            to = ret["to"]
            if to["k"] == "base" and to["size"] == 1:
                return ("cstr", s.regs.rax)
            return ("ptr", s.regs.rax)
        w, _ = int_width(ret)
        return ("bits", s.regs.rax[w - 1:0])

    def ptr_word(self, owner):
        """Start offset of the pointer field containing this output byte, or None."""
        kind, nm, off = owner
        if kind == "global":
            po = self.ptr_offs.get(("global", nm), ())
        elif kind == "region":
            po = self.ptr_offs.get(("region", nm), ())
        else:
            return None
        for p in po:
            if p <= off < p + 8:
                return p
        return None

    def symbols(self):
        if not hasattr(self, "_syms"):
            self._syms = [(o["name"], o["addr"], o["size"]) for o in self.side_objects] + \
                         [(f["name"], f["addr"], f["size"]) for f in self.spec.get("functions", [])]
        return self._syms

    def addr_owner(self, a):
        """Map a written address to ('region', name, off) / ('global', name, off) / None."""
        for nm, base, size in self.region_list:
            if base <= a < base + size:
                return ("region", nm, a - base)
        for nm, (base, size) in self.globals_map.items():
            if base <= a < base + size:
                return ("global", nm, a - base)
        if procs.HEAP_BASE <= a < procs.HEAP_LIMIT:
            return ("heap", None, a)
        for o in self.side_objects:
            if o["addr"] <= a < o["addr"] + max(o["size"], 1):
                return ("object", o["name"], a - o["addr"])
        return ("unknown", None, a)

    def locate(self, owner):
        kind, nm, off = owner
        if kind == "region":
            for n, base, size in self.region_list:
                if n == nm:
                    return base + off
        if kind == "global":
            return self.globals_map[nm][0] + off
        if kind == "heap":
            return off
        return None


# --------------------------------------------------------------------------- comparison
def ptr_norm(side, s, v):
    """Pointer return: concrete value inside a data object -> (object, off); else raw."""
    if not v.symbolic:
        a = s.solver.eval(v)
        for o in side.side_objects:
            if o["addr"] <= a < o["addr"] + max(o["size"], 1):
                return ("obj", o["name"], a - o["addr"])
    return ("raw", v)


def compare_states(A, sa, B, sb, solver_timeout_ms):
    """Return (status, payload): ('unsat'|'sat'|'timeout'|'struct', info)."""
    s = claripy.Solver(timeout=solver_timeout_ms)
    s.add(list(sa.solver.constraints) + list(sb.solver.constraints))
    try:
        if not s.satisfiable():
            return "disjoint", None
    except claripy.errors.ClaripyError:
        return "timeout", "path-pair feasibility"
    ne = []          # list of (component, AST bool "differs")
    struct = []      # structural differences (always differ if paths overlap)
    oa, ob = sa.globals["outcome"], sb.globals["outcome"]
    if oa != ob:
        struct.append(("outcome", f"{oa[0]} vs {ob[0]}"))
    elif oa[0] == "return":
        ra, rb = A.ret_component(sa), B.ret_component(sb)
        if ra is not None:
            kind = ra[0]
            if kind == "bits":
                ne.append(("ret", ra[1] != rb[1]))
            elif kind == "bytes":
                ne.append(("ret", claripy.Or(*[x != y for x, y in zip(ra[1], rb[1])])))
            elif kind == "cstr":
                sa_b, ta = procs.read_cstring(sa, ra[1], 64)
                sb_b, tb = procs.read_cstring(sb, rb[1], 64)
                ne.append(("ret", tr.cstr_ne(sa_b, sb_b)))
            elif kind == "ptr":
                pa, pb = ptr_norm(A, sa, ra[1]), ptr_norm(B, sb, rb[1])
                if pa[0] == "obj" and pb[0] == "obj":
                    if pa[1].split(".")[0] != pb[1].split(".")[0] or pa[2] != pb[2]:
                        struct.append(("ret", f"pointer to {pa[1]}+{pa[2]} vs {pb[1]}+{pb[2]}"))
                elif pa[0] == "raw" and pb[0] == "raw":
                    ne.append(("ret", pa[1] != pb[1]))
                else:
                    struct.append(("ret", "pointer into data object vs other pointer"))
    elif oa[0] == "exit":
        ne.append(("exit_code", sa.globals["exit_code"] != sb.globals["exit_code"]))
    # memory writes
    wa = {A.addr_owner(a) for a in sa.globals["written"]}
    wb = {B.addr_owner(a) for a in sb.globals["written"]}
    unknown = [w for w in wa | wb if w[0] in ("unknown", "object")]
    if unknown:
        struct.append(("memory", "write outside modelled outputs: %s" % sorted({(w[0], w[1]) for w in unknown})[:5]))
    mem_ne = []
    for owner in sorted(w for w in (wa | wb) if w[0] in ("region", "global") and A.ptr_word(w) is None):
        xa, xb = A.locate(owner), B.locate(owner)
        if xa is None or xb is None:
            struct.append(("memory", f"unmatched output {owner}"))
            continue
        mem_ne.append((owner, sa.memory.load(xa, 1) != sb.memory.load(xb, 1)))
    if mem_ne:
        ne.append(("memory", claripy.Or(*[x for _, x in mem_ne])))
    # heap: allocation sequences and live chunk contents
    ha, hb = sa.globals.get("heap_events", ()), sb.globals.get("heap_events", ())
    if ha != hb:
        struct.append(("heap", "allocation sequence differs"))
    else:
        ca, cb = sa.globals.get("heap_chunks", {}), sb.globals.get("heap_chunks", {})
        if ca != cb:
            struct.append(("heap", "live chunks differ"))
        else:
            hb_ne = []
            wa_, wb_ = sa.globals["written"], sb.globals["written"]
            for addr, ln in ca.items():
                if any((addr + o in wa_) != (addr + o in wb_) for o in range(ln)):
                    struct.append(("heap", "written chunk bytes differ"))
                    break
                for o in range(ln):
                    if addr + o in wa_:
                        hb_ne.append(sa.memory.load(addr + o, 1) != sb.memory.load(addr + o, 1))
            if hb_ne:
                ne.append(("heap", claripy.Or(*hb_ne)))
    # output traces
    unresolved = []
    for stream in ("stdout", "stderr"):
        res = tr.compare_traces(sa, sa.globals.get("trace:" + stream, ()), sb, sb.globals.get("trace:" + stream, ()), s)
        if res[0] == "ne":
            if res[1] is not None:
                ne.append((stream, res[1]))
        elif res[0] == "struct":
            struct.append((stream, res[1]))
        else:
            unresolved.append((stream, res[1]))
    # Ackermann constraints for uninterpreted functions
    calls = list(sa.globals.get("ufcalls", ())) + list(sb.globals.get("ufcalls", ()))
    for i in range(len(calls)):
        for j in range(i + 1, len(calls)):
            n1, a1, r1 = calls[i]
            n2, a2, r2 = calls[j]
            if n1 == n2 and len(a1) == len(a2):
                s.add(claripy.If(claripy.And(*[x == y for x, y in zip(a1, a2)]), r1 == r2, claripy.true()))
    if struct:
        return "struct", {"struct": struct, "solver": s}
    if not ne:
        return ("timeout", "unresolved output shapes") if unresolved else ("unsat", None)
    try:
        if s.satisfiable(extra_constraints=[claripy.Or(*[x for _, x in ne])]):
            comps = [c for c, x in ne if s.satisfiable(extra_constraints=[x])]
            return "sat", {"components": comps, "solver": s, "ne": ne}
        return ("timeout", "unresolved output shapes") if unresolved else ("unsat", None)
    except claripy.errors.ClaripyError:
        return "timeout", "difference query"


def witness_from(solver, inputs, extra=()):
    names = sorted(inputs)
    exprs = [claripy.BVS(n, inputs[n][0], explicit_name=True) for n in names]
    vals = solver.batch_eval(exprs, 1, extra_constraints=list(extra))[0]
    return {n: hex(v) for n, v in zip(names, vals)}


CSTR = 64


def _pad(bs, n=CSTR):
    bs = list(bs)[:n]
    return bs + [claripy.BVV(0, 8)] * (n - len(bs))


def summarize(side, s):
    """Structural signature + positional value list of one completed path."""
    sig, vals, cstrs = [s.globals["outcome"][0]], [], []
    o = s.globals["outcome"][0]
    if o == "return":
        rc = side.ret_component(s)
        if rc is not None:
            if rc[0] == "bits":
                vals.append(rc[1])
            elif rc[0] == "bytes":
                vals.extend(rc[1])
            elif rc[0] == "cstr":
                bs, term = procs.read_cstring(s, rc[1], CSTR)
                cstrs.append(_pad(bs))
                if not term:
                    sig.append("ret:cstr-unterminated")
            elif rc[0] == "ptr":
                pn = ptr_norm(side, s, rc[1])
                if pn[0] == "obj":
                    sig.append(("ret:obj", pn[1].split(".")[0], pn[2]))
                else:
                    sig.append("ret:raw")
                    vals.append(pn[1])
    elif o == "exit":
        vals.append(s.globals["exit_code"])
    ev = s.globals.get("heap_events", ())
    chunks = tuple(sorted(s.globals.get("heap_chunks", {}).items()))
    wr = s.globals["written"]
    # chunk bytes the function wrote (calloc's zeros count, malloc's uninitialised content does not)
    hw = tuple((ln, tuple(i for i in range(ln) if addr + i in wr)) for addr, ln in chunks)
    sig.append(("heap", ev, hw))
    for (addr, ln), (_, offs) in zip(chunks, hw):
        vals.extend(s.memory.load(addr + i, 1) for i in offs)
    for stream in ("stdout", "stderr"):
        nt = tr.normalise(s, s.globals.get("trace:" + stream, ()))
        shape = []
        for seg in nt:
            if seg[0] == "lit":
                shape.append(("lit", seg[1]))
            elif seg[0] in ("int", "flt"):
                shape.append((seg[0], seg[1], seg[3].size()))
                vals.append(seg[3])
            elif seg[0] == "chr":
                shape.append(("chr",))
                vals.append(seg[1])
            elif seg[0] == "str":
                shape.append(("str",))
                cstrs.append(_pad(seg[1]))
        sig.append((stream, tuple(shape)))
    owners = {side.addr_owner(a) for a in s.globals["written"]}
    bad = sorted({(w[0], w[1]) for w in owners if w[0] in ("unknown", "object")})
    if bad:
        sig.append(("unmodelled-writes", tuple(bad)))
    # pointer fields: compared by what they point to (binary-specific addresses otherwise differ)
    pwords = sorted({(w[0], w[1], side.ptr_word(w)) for w in owners if w[0] in ("region", "global") and side.ptr_word(w) is not None})
    ptr_raw = []
    for kind, nm, p in pwords:
        v = s.memory.load(side.locate((kind, nm, p)), 8, endness="Iend_LE")
        if v.symbolic and not s.solver.unique(v):
            cands = s.solver.eval_upto(v, 33)
            if len(cands) <= 32:
                # each feasible value -> canonical number of its normalised target (same on both sides)
                ro = abi.readonly_reader(side.spec["binary"])
                expr = v
                for c in cands:
                    nrm = normalise_ptr(c, side.symbols(), ro)
                    cid = c if nrm[0] == "raw" else (0xC0DE << 48) | int(hashlib.sha1(repr(nrm).encode()).hexdigest()[:12], 16)
                    expr = claripy.If(v == c, claripy.BVV(cid, 64), expr)
                sig.append(("ptrword", kind, nm, p, "sym-canon"))
                ptr_raw.append(expr)
            else:
                sig.append(("ptrword", kind, nm, p, "sym-raw"))
                ptr_raw.append(v)
        else:
            sig.append(("ptrword", kind, nm, p, normalise_ptr(s.solver.eval(v), side.symbols(),
                                                                abi.readonly_reader(side.spec["binary"]))))
    vals.extend(ptr_raw)
    plain = {w for w in owners if w[0] in ("region", "global") and side.ptr_word(w) is None}
    return {"sig": tuple(sig), "vals": vals, "cstrs": cstrs, "pc": claripy.And(*s.solver.constraints) if s.solver.constraints else claripy.true(),
            "owners": plain, "state": s}


def _ite(items):
    """items: list of (pc, value); paths of one side are disjoint."""
    expr = items[-1][1]
    for pc, v in reversed(items[:-1]):
        expr = claripy.If(pc, v, expr)
    return expr


def build_groups(side, sums, owners):
    groups = {}
    for sm in sums:
        groups.setdefault(sm["sig"], []).append(sm)
    out = []
    for sig, members in groups.items():
        g = {"sig": sig, "members": members, "cond": claripy.Or(*[m["pc"] for m in members])}
        nv = len(members[0]["vals"])
        g["vals"] = [_ite([(m["pc"], m["vals"][j]) for m in members]) for j in range(nv)]
        g["cstrs"] = [[_ite([(m["pc"], m["cstrs"][c][i]) for m in members]) for i in range(CSTR)]
                      for c in range(len(members[0]["cstrs"]))]
        g["mem"] = []
        for ow in owners:
            x = side.locate(ow)
            g["mem"].append(_ite([(m["pc"], m["state"].memory.load(x, 1)) for m in members]))
        g["uf"] = [c for m in members for c in m["state"].globals.get("ufcalls", ())]
        out.append(g)
    return out


def ackermann(calls):
    cons = []
    for i in range(len(calls)):
        for j in range(i + 1, len(calls)):
            n1, a1, r1 = calls[i]
            n2, a2, r2 = calls[j]
            if n1 == n2 and len(a1) == len(a2) and r1 is not r2:
                cons.append(claripy.Or(claripy.Not(claripy.And(*[x == y for x, y in zip(a1, a2)])), r1 == r2))
    return cons


def compare_groups(A, B, deadline, timeout_ms, inputs, stats):
    """Returns refutation dict or None; updates stats (timeouts, unresolved)."""
    sa = [summarize(A, s) for s in A.completed]
    sb = [summarize(B, s) for s in B.completed]
    owners = sorted(set().union(*[m["owners"] for m in sa + sb]))
    ga, gb = build_groups(A, sa, owners), build_groups(B, sb, owners)
    stats["groups"] = [len(ga), len(gb)]
    for x in ga:
        for y in gb:
            if time.time() > deadline:
                raise Budget("time")
            stats["group_pairs"] += 1
            s = claripy.Solver(timeout=timeout_ms)
            s.add([x["cond"], y["cond"]])
            try:
                if not s.satisfiable():
                    stats["disjoint"] += 1
                    continue
            except claripy.errors.ClaripyError:
                stats["timeouts"] += 1
                continue
            s.add(ackermann(x["uf"] + y["uf"]))
            if x["sig"] != y["sig"]:
                # only output-trace shapes differ? -> decide per path pair with rendering
                strip = lambda sig: tuple(e for e in sig if not (isinstance(e, tuple) and e and e[0] in ("stdout", "stderr")))
                if strip(x["sig"]) == strip(y["sig"]):
                    r = per_path(A, x["members"], B, y["members"], deadline, timeout_ms, inputs, stats)
                    if r:
                        return r
                    continue
                diff = [str(e) for e in set(x["sig"]) ^ set(y["sig"])][:6]
                return {"components": ["structure"], "structural": diff, "inputs": witness_from(s, inputs),
                        "paths": [x["sig"][0], y["sig"][0]]}
            ne = [("ret/values", claripy.Or(*[p != q for p, q in zip(x["vals"], y["vals"])]))] if x["vals"] else []
            for p, q in zip(x["cstrs"], y["cstrs"]):
                ne.append(("string", tr.cstr_ne(p, q)))
            if owners:
                ne.append(("memory", claripy.Or(*[p != q for p, q in zip(x["mem"], y["mem"])])))
            if not ne:
                stats["unsat"] += 1
                continue
            try:
                if s.satisfiable(extra_constraints=[claripy.Or(*[e for _, e in ne])]):
                    comps = [c for c, e in ne if s.satisfiable(extra_constraints=[e])]
                    ufv = sorted({v for _, e in ne for v in e.variables if v.startswith("uf_")})
                    return {"components": comps, "inputs": witness_from(s, inputs, [claripy.Or(*[e for _, e in ne])]),
                            "paths": [x["sig"][0], y["sig"][0]], "uf_vars": ufv}
                stats["unsat"] += 1
            except claripy.errors.ClaripyError:
                stats["timeouts"] += 1
    return None


def per_path(A, ma, B, mb, deadline, timeout_ms, inputs, stats):
    for pa in ma:
        for pb in mb:
            if time.time() > deadline:
                raise Budget("time")
            st, info = compare_states(A, pa["state"], B, pb["state"], timeout_ms)
            stats["path_pairs"] += 1
            if st == "sat":
                return {"components": info["components"], "paths": ["per-path"],
                        "inputs": witness_from(info["solver"], inputs, [claripy.Or(*[x for _, x in info["ne"]])])}
            if st == "struct":
                return {"components": [c for c, _ in info["struct"]], "structural": [str(x) for x in info["struct"]],
                        "inputs": witness_from(info["solver"], inputs), "paths": ["per-path"]}
            if st == "timeout":
                stats["timeouts"] += 1
    return None


def check(spec):
    budget = spec["budget"]
    t0 = time.time()
    deadline = t0 + budget["time_s"]
    rec = {"pair_id": spec["pair_id"], "checker": CHECKER_VERSION, "definition": DEFINITION,
           "budget": budget, "versions": {"angr": angr.__version__, "z3": __import__("z3").get_version_string()},
           "sides": {}, "verdict": None, "reason": None}
    inputs = {}
    sides = {}
    try:
        for nm in ("A", "B"):
            sides[nm] = Side(spec["sides"][nm], spec["proto"], nm, budget, inputs)
            sides[nm].load()
        for nm in ("A", "B"):
            sides[nm].explore(t0 + budget["time_s"] * budget.get("explore_share", 0.6) if nm == "A" else deadline - budget["time_s"] * 0.15)
    except Budget as b:
        rec["verdict"], rec["reason"] = "GAVE_UP", f"budget:{b.what} during exploration"
    except Unsupported as u:
        rec["verdict"], rec["reason"] = "UNSUPPORTED", u.construct
    except Exception as e:  # noqa
        rec["verdict"], rec["reason"] = "GAVE_UP", f"checker-error:{type(e).__name__}: {str(e)[:300]}"
        rec["traceback"] = traceback.format_exc()[-3000:]
    for nm, sd in sides.items():
        f = dict(sd.flags)
        f["unsupported"] = sorted(f["unsupported"])
        f["completed_paths"] = len(sd.completed)
        f["outcomes"] = {}
        for s in sd.completed:
            o = s.globals["outcome"][0]
            f["outcomes"][o] = f["outcomes"].get(o, 0) + 1
        f["models"] = getattr(sd, "models_used", {})
        rec["sides"][nm] = f
    if rec["verdict"] is None:
        A, B = sides["A"], sides["B"]
        stats = {"group_pairs": 0, "disjoint": 0, "unsat": 0, "timeouts": 0, "path_pairs": 0}
        refuted = None
        try:
            refuted = compare_groups(A, B, deadline, budget["solver_timeout_ms"], inputs, stats)
        except Budget as b:
            rec["verdict"], rec["reason"] = "GAVE_UP", f"budget:{b.what} during comparison"
        except Exception as e:  # noqa
            rec["verdict"], rec["reason"] = "GAVE_UP", f"checker-error:{type(e).__name__}: {str(e)[:300]}"
            rec["traceback"] = traceback.format_exc()[-3000:]
        rec["comparison"] = stats
        if refuted:
            rec["verdict"], rec["witness"] = "REFUTED", refuted
            rec["witness"]["depends_on_uf"] = refuted.pop("uf_vars", [])
        elif rec["verdict"] is None:
            if A.flags["unsupported"] or B.flags["unsupported"]:
                rec["verdict"] = "UNSUPPORTED"
                rec["reason"] = "; ".join(sorted(A.flags["unsupported"] | B.flags["unsupported"]))
            elif A.flags["errored"] or B.flags["errored"]:
                rec["verdict"] = "UNSUPPORTED"
                rec["reason"] = "angr:" + "; ".join(sorted(set(A.flags["errored"] + B.flags["errored"])))[:400]
            elif not A.completed or not B.completed:
                rec["verdict"], rec["reason"] = "GAVE_UP", "no completed path within bound on one side"
            elif stats["timeouts"]:
                rec["verdict"], rec["reason"] = "GAVE_UP", f"solver timeout on {stats['timeouts']} path pairs"
            elif all(s.globals["outcome"][0] == "fault" for s in A.completed + B.completed):
                # e.g. a NULL pointer global from the initial image dereferenced first thing: equal, but vacuous
                rec["verdict"], rec["reason"] = "GAVE_UP", "vacuous: every path faults on both sides"
            else:
                narrowing = {k: A.flags[k] + B.flags[k] for k in ("cut_by_bound", "inbounds_narrowed", "addr_narrowed", "string_narrowed")}
                if any(narrowing.values()):
                    rec["verdict"] = "BOUNDED"
                    rec["reason"] = ", ".join(f"{k}={v}" for k, v in narrowing.items() if v)
                else:
                    rec["verdict"] = "PROVED"
                    rec["reason"] = "all paths completed; no input excluded"
    rec["inputs"] = {n: {"bits": b, "kind": k, "extra": e} for n, (b, k, e) in inputs.items()}
    if "A" in sides and hasattr(sides["A"], "abi"):
        rec["abi"] = sides["A"].abi
        rec["regions"] = sides["A"].region_list
    rec["assumptions"] = assumptions(spec, rec)
    rec["time_s"] = round(time.time() - t0, 3)
    rec["rss_mb"] = round(psutil.Process().memory_info().rss / 2**20, 1)
    return rec


def assumptions(spec, rec):
    a = ["pointer parameters are non-null, distinct, non-aliasing and point to %d-byte regions" % REGION_SIZE,
         "sub-int integer arguments are extended to 32 bits by the caller (de facto ABI)",
         "functions start from the binary's initial image except for symbolic globals",
         "stack contents not written by the function are unconstrained and distinct per side"]
    if any(s.get("models", {}).get(k) == "UF" for s in rec["sides"].values() for k in s.get("models", {})):
        a.append("libm functions modelled as uninterpreted (same arguments -> same result)")
    return a


if __name__ == "__main__":
    spec = json.load(open(sys.argv[1]))
    rec = check(spec)
    json.dump(rec, open(sys.argv[2], "w"), indent=1, default=str)
    print(rec["pair_id"], rec["verdict"], rec["reason"], rec["time_s"])
