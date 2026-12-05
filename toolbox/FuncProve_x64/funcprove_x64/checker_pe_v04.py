"""proof_check_pe/0.4: equality modulo layout (2026-12-02 night, reports/pilot_proof/CHECKER_04.md).

    python checker_pe_v04.py <spec.json> <out.json>

Imports checker_pe.py (0.2) and checker.py (0.3) unchanged; copies the load-paused clock of checker_pe_v03.py (0.3).
Everything 0.3 does is kept except the points below. Why: the Godot run and its replay (PROOF_OPENTTD.md 9.3
addendum) found false REFUTED verdicts on byte-identical code, all caused by values that depend on where the linker
put things (gaps a-e there), and an audit of the code found more of the same kind (CHECKER_04.md section 3).

1. One rule for layout-dependent values (gaps a, b, c and audit items g2, g6, g7).
   A *layout constant* is a 64-bit constant in an output or a path constraint whose value is an address in the
   loaded image (any section), in angr's extern objects (import addresses), or in the stack window; or the negation
   of such an address (pointer subtraction). Each one is mapped to a canonical token:
     image, executable section   ("x", section)                      coarse
     image, writable section     ("w", section)                      coarse
     image, read-only section    ("r", section, first <= 8 bytes there up to the first NUL; an aligned word
                                  holding an image/extern address gives that address's kind instead)   coarse
     image header                ("h",)                              coarse
     extern object (import)      ("imp", symbol name, offset)        exact (the import's name)
     stack zone                  ("s",)                              coarse
                                 (the 64 KB stack window and the 4 GB below it: rsp-derived values)
   Section boundaries (start, end, end - 16) are left alone: they enter path constraints only through the memory
   model's own bounds. The same token gives the same fresh 64-bit symbol L_<hash> on both sides.
   The comparison has two stages for every pair of path groups:
     raw     exactly as 0.3 (shared inputs, raw outputs, raw path conditions). No difference -> equal.
     masked  only if raw finds a difference (in values, or a structural difference on overlapping paths): outputs
             AND path conditions with every layout constant replaced by its token symbol. If the difference is gone,
             it is explained by layout: not a refutation. If it persists, REFUTED.
   So masking can only remove a refutation, never add one. Verdict cap (never PROVED, at most BOUNDED) when
     (i)  a compared output of any completed path contains an image constant (0.2's rule for rax and region words,
          now applied to every output, heap words included: equal raw image addresses in two builds mean nothing);
     (ii) a raw difference was explained with a coarse token;
     (iii) raw outputs are equal but differ once masked (an address equal in value but not in identity);
     (iv) the function wrote into the image's data sections (as 0.2);
     (v)  a region key or free key (point 3) needed masking.
   Outputs are compared as 8-byte words: rax (full register), every 8-byte word of an input-derived region or a heap
   chunk that contains a written byte. (0.3: region words via concrete section normalisation in the signature, heap
   chunks byte by byte, raw; rax with one constant image term stripped.)
2. Uninitialised state is the same on both sides (gap e, audit item g1).
   Stack window: one symbol "uninit_stack" (0.3: per side). Heap chunks from malloc/realloc: "uninit_heap_<k>" with k
   the position in the heap event sequence (0.3: per side). Registers that 0.3 left to angr's unconstrained fill
   (upper vector lanes, xmm4-31, flags thunk, gs/TLS base, control registers): "init_<register>_<bits>", shared
   (0.3: angr's per-state counter names, different per side).
3. Keys built from symbolic expressions use the masked expression (audit items g3, g4): the 4 KB region of an
   input-derived pointer and the event of a free/delete of a non-heap pointer. With 1. and 2. the same input pointer
   gets the same region on both sides even if its expression mentions an image address or uninitialised state.

Not covered (CHECKER_04.md 5): a value computed from an image address that is no longer a constant leaf (a hash, a
32-bit truncation, an address stored and reloaded through memory the comparison does not see); differences between
two targets that map to the same coarse token (two vtables, two globals, two functions); reads of image data beyond
an object's end (neighbouring data differs between builds).

Records gain "layout": counters of each stage, the tokens used, and "cap_reasons"; and "lazy_regions": per side, the
expressions the input-derived regions of completed paths were keyed on (diagnostics, first 16).
"""
import hashlib
import json
import sys
import time as _time

import angr
from angr import claripy

from funcprove_x64 import checker_pe as PE
from funcprove_x64.checker_pe import C
from funcprove_x64 import procs
from funcprove_x64 import outtrace as tr

CHECKER_VERSION = "proof_check_pe/0.4"
M64 = (1 << 64) - 1


# --------------------------------------------------------------------------- clock (copied from checker_pe_v03.py)
class _LoadPausedClock:
    """Stand-in for checker.py's `time` module: time() does not advance during a side's load."""

    def __init__(self):
        self.paused = 0.0

    def time(self):
        return _time.time() - self.paused

    def __getattr__(self, name):
        return getattr(_time, name)


CLOCK = _LoadPausedClock()
LOAD_S = {}


# --------------------------------------------------------------------------- layout map of one side
LSTATS = {}
LAYOUTS = {}
LAZYDIAG = {}
_LSYMS = {}


def _reset_stats():
    LSTATS.clear()
    LSTATS.update({"paths_with_image_outputs": 0, "raw_value_diffs": 0, "raw_struct_overlaps": 0,
                   "explained_values": 0, "explained_struct": 0, "explained_coarse": 0, "explained_exact_only": 0,
                   "identity_differs": 0, "masked_timeouts": 0, "lazy_keys_masked": 0, "free_keys_masked": 0,
                   "image_writes": 0, "tokens": {}})


_reset_stats()


def lsym(tok):
    k = repr(tok)
    s = _LSYMS.get(k)
    if s is None:
        s = claripy.BVS("L_" + hashlib.sha1(k.encode()).hexdigest()[:16], 64, explicit_name=True)
        _LSYMS[k] = s
    return s


class Layout:
    def __init__(self, side):
        p = side.p
        mo = p.loader.main_object
        self.p = p
        self.lo, self.hi = mo.mapped_base, mo.max_addr + 1
        self.secs = [((s.name.strip("\x00") or "?"), s.vaddr, s.vaddr + s.memsize, bool(s.is_executable),
                      bool(s.is_writable)) for s in mo.sections if s.vaddr and s.memsize]
        self.bounds = set()
        for _, lo, hi, _, _ in self.secs:
            self.bounds.update((lo, hi, hi - 16))
        self.ext = [(o.min_addr, o.max_addr + 1) for o in p.loader.all_objects if o is not mo]
        # stack-pointer-derived zone: the 64 KB window plus everything below it down to 4 GB (nothing else is mapped
        # there; values there come from rsp arithmetic, e.g. __chkstk probing a TEB StackLimit read through gs)
        self.stack = (C.STACK_TOP - (1 << 32), C.STACK_TOP + 0x1000)
        self.cache = {}

    def _section(self, v):
        for sec in self.secs:
            if sec[1] <= v < sec[2]:
                return sec
        return None

    def shallow(self, v):
        """Kind of an address without looking at content: ('x'|'w'|'r'|'h', section) / ('imp', name, off) / None."""
        if self.lo <= v < self.hi:
            sec = self._section(v)
            if sec is None:
                return ("h",)
            name, lo, hi, ex, wr = sec
            return ("x", name) if ex else (("w", name) if wr else ("r", name))
        for lo, hi in self.ext:
            if lo <= v < hi:
                sym = self.p.loader.find_symbol(v, fuzzy=True)
                if sym is not None and sym.rebased_addr <= v < sym.rebased_addr + max(sym.size or 8, 8):
                    return ("imp", sym.name, v - sym.rebased_addr)
                return ("ext",)
        return None

    def token(self, v):
        """Canonical token of a layout constant, or None if v is not one."""
        if v in self.cache:
            return self.cache[v]
        t = None
        if v not in self.bounds:
            t = self.shallow(v)
            if t is not None and t[0] == "r":
                t = ("r", t[1], self._ro_key(v))
            if t is None and self.stack[0] <= v < self.stack[1]:
                t = ("s",)
        self.cache[v] = t
        return t

    def _ro_key(self, v):
        mem = self.p.loader.memory
        try:
            if v % 8 == 0:
                w = int.from_bytes(mem.load(v, 8), "little")
                sk = self.shallow(w)
                if sk is not None:
                    return ("ptr",) + sk[:2]
            sec = self._section(v)
            data = mem.load(v, max(0, min(8, sec[2] - v)))
        except Exception:  # noqa (not backed: no content key)
            return ("?",)
        n = data.find(b"\0")
        return (data[:n] if n >= 0 else data).hex()

    @staticmethod
    def exact(tok):
        return tok[0] == "imp"


def consts64(e):
    """All 64-bit constant leaves of an AST: {value: leaf}."""
    out, stack, seen = {}, [e], set()
    while stack:
        x = stack.pop()
        if not isinstance(x, claripy.ast.Base):
            continue
        h = hash(x)
        if h in seen:
            continue
        seen.add(h)
        if x.op == "BVV":
            if x.size() == 64:
                out[x.args[0]] = x
            continue
        if x.is_leaf():
            continue
        stack.extend(x.args)
    return out


def layout_consts(lay, e):
    """[(leaf, token, negated)] for the layout constants of e."""
    res = []
    for v, leaf in consts64(e).items():
        t = lay.token(v)
        if t is not None:
            res.append((leaf, t, False))
            continue
        nv = (-v) & M64
        if nv:
            t = lay.token(nv)
            if t is not None:
                res.append((leaf, t, True))
    return res


def mask(lay, e, kinds=None):
    """e with every layout constant replaced by its token symbol; kinds (a set) collects 'coarse' / 'exact'."""
    for leaf, t, neg in layout_consts(lay, e):
        s = lsym(t)
        e = e.replace(leaf, (claripy.BVV(0, 64) - s) if neg else s)
        if kinds is not None:
            kinds.add("exact" if Layout.exact(t) else "coarse")
        tk = LSTATS["tokens"]
        if len(tk) < 40:
            tk[repr(t)] = tk.get(repr(t), 0) + 1
    return e


def has_image_const(lay, e):
    for leaf, t, neg in layout_consts(lay, e):
        if t[0] in ("x", "w", "r", "h"):
            return True
    return False


# --------------------------------------------------------------------------- models with shared uninitialised heap
class malloc04(procs.malloc):
    def alloc(self, n, zero):
        if n.symbolic:
            vals = self.state.solver.eval_upto(n, 2)
            if len(vals) != 1:
                raise procs.Unsupported("heap:symbolic allocation size")
        ln = self.state.solver.eval(n)
        top = self.state.globals.get("heap_top", procs.HEAP_BASE)
        addr = top
        top = (top + max(ln, 1) + 15) & ~15
        if top > procs.HEAP_LIMIT:
            raise procs.Unsupported("heap:exhausted model heap")
        self.state.globals["heap_top"] = top
        chunks = dict(self.state.globals.get("heap_chunks", {}))
        chunks[addr] = ln
        self.state.globals["heap_chunks"] = chunks
        if zero and ln:
            self.state.memory.store(addr, claripy.BVV(0, ln * 8))
        elif ln:
            # 0.4: the same symbol on both sides (0.3: uninit_heap_<side>_<k>); k = position in the event sequence,
            # which must be equal on both sides before chunk contents are compared at all
            k = len(self.state.globals.get("heap_events", ()))
            self.state.memory.store(addr, claripy.BVS(f"uninit_heap_{k}", ln * 8, explicit_name=True), inspect=False)
        procs._append(self.state, "heap_events", ("alloc", ln))
        return claripy.BVV(addr, 64)


class calloc04(malloc04):
    run = procs.calloc.run


class realloc04(malloc04):
    run = procs.realloc.run


class pe_free04(procs.free):
    """As checker_pe.pe_free; the event key of a non-heap pointer is built from the masked expression / token."""

    def run(self, p, *rest):
        lay = LAYOUTS.get(self.state.globals.get("side"))
        if p.symbolic and len(self.state.solver.eval_upto(p, 2)) != 1:
            m = mask(lay, p) if lay else p
            if m is not p and str(m) != str(p):
                LSTATS["free_keys_masked"] += 1
            procs._append(self.state, "heap_events", ("free-input", hashlib.sha1(str(m).encode()).hexdigest()[:16]))
            return None
        v = self.state.solver.eval(p)
        if v and v not in self.state.globals.get("heap_chunks", {}):
            if PE.LAZY_BASE <= v < PE.LAZY_BASE + PE.LAZY_SLOTS * PE.LAZY_STRIDE:
                key = "lazy"
            else:
                t = lay.token(v) if lay else None
                key = repr(t) if t is not None else hex(v)
            procs._append(self.state, "heap_events", ("free-input", key))
            return None
        return procs.free.run(self, p)


PE_MODELS04 = dict(PE.PE_MODELS)
PE_MODELS04.update({"malloc": malloc04, "calloc": calloc04, "realloc": realloc04, "free": pe_free04,
                    "??2@YAPEAX_K@Z": malloc04, "??_U@YAPEAX_K@Z": malloc04,
                    "??3@YAXPEAX@Z": pe_free04, "??_V@YAXPEAX@Z": pe_free04,
                    "??3@YAXPEAX_K@Z": pe_free04, "??_V@YAXPEAX_K@Z": pe_free04})


# --------------------------------------------------------------------------- region strategy with masked keys
class PERegionStrategy04(PE.PERegionStrategy):
    def _concretize(self, memory, addr, **kwargs):
        st = memory.state
        if addr.symbolic:
            lv = C.leaves(addr)
            try:
                base = st.solver.eval(addr, extra_constraints=[v == 0 for v in lv])
            except Exception:  # noqa
                base = None
            inside = base is not None and (
                any(lo <= base < hi for _, lo, hi, _ in st.globals["regions"]) or
                any(a <= base < a + max(n, 1) for a, n in st.globals.get("heap_chunks", {}).items()))
            if not inside:
                cand = PE.pointer_term(addr)
                if cand is not None:
                    lay = LAYOUTS.get(st.globals.get("side"))
                    kexpr = mask(lay, cand) if lay else cand
                    if str(kexpr) != str(cand):
                        LSTATS["lazy_keys_masked"] += 1
                    key = hashlib.sha1(str(kexpr).encode()).hexdigest()
                    slot = int(key[:8], 16) % PE.LAZY_SLOTS
                    lo = PE.LAZY_BASE + slot * PE.LAZY_STRIDE
                    lazy = dict(st.globals.get("lazy", {}))
                    if lo not in lazy:
                        st.memory.map_region(lo, PE.LAZY_SIZE, 3)
                        st.memory.store(lo, claripy.BVS(f"lz_{slot:05x}", PE.LAZY_SIZE * 8, explicit_name=True),
                                        inspect=False)
                        lazy[lo] = str(cand)[:200]
                        st.globals["lazy"] = lazy
                        st.globals["regions"] = tuple(st.globals["regions"]) + (("param", lo, lo + PE.LAZY_SIZE, True),)
                    if st.solver.satisfiable(extra_constraints=[cand == lo]):
                        st.add_constraints(cand == lo)
        return C.RegionStrategy._concretize(self, memory, addr, **kwargs)


# --------------------------------------------------------------------------- side
class PESide04(PE.PESide):
    def load(self):
        t = _time.time()
        try:
            self._load()
        finally:
            dt = _time.time() - t
            CLOCK.paused += dt
            LOAD_S[self.name] = round(dt, 3)

    def _load(self):
        # as checker_pe.PESide.load, with PE_MODELS04
        self.p = angr.Project(self.spec["binary"], auto_load_libs=False)
        mo = self.p.loader.main_object
        self.sections = [(s.vaddr, s.vaddr + s.memsize, bool(s.is_writable)) for s in mo.sections
                         if s.vaddr and s.memsize and s.is_readable]
        self.image_sections = [(s.name.strip("\x00") or "?", s.vaddr, s.memsize) for s in mo.sections if s.vaddr and s.memsize]
        PE._IMAGE["sections"] = self.image_sections
        self.models_used = {}
        for name in mo.imports:
            if name in PE_MODELS04:
                self.p.hook_symbol(name, PE_MODELS04[name](display_name=name), replace=True)
                self.models_used[name] = "MODEL"
            else:
                self.p.hook_symbol(name, procs.UnsupportedCall(display_name=name), replace=True)
        self.p.hook(C.RET_ADDR, C.Done())
        self.fastfail_sites = 0
        for sec in mo.sections:
            if sec.is_executable and sec.memsize:
                data = self.p.loader.memory.load(sec.vaddr, min(sec.memsize, sec.filesize or sec.memsize))
                i = data.find(PE.FASTFAIL)
                while i >= 0:
                    self.p.hook(sec.vaddr + i, PE.FastFail(), length=2)
                    self.fastfail_sites += 1
                    i = data.find(PE.FASTFAIL, i + 1)
        self.layout = Layout(self)
        LAYOUTS[self.name] = self.layout

    def explore(self, deadline):
        try:
            PE.PESide.explore(self, deadline)
        finally:
            # diagnostics: the expressions the input-derived regions of completed paths were keyed on
            seen = {}
            for s in self.completed[:200]:
                for lo, ex in s.globals.get("lazy", {}).items():
                    seen[f"{(lo - PE.LAZY_BASE) // PE.LAZY_STRIDE:05x}"] = ex[:160]
            LAZYDIAG[self.name] = dict(sorted(seen.items())[:16])

    def make_state(self):
        # as checker_pe.PESide.make_state; changes marked 0.4
        p = self.p
        opts_add = {angr.options.SYMBOL_FILL_UNCONSTRAINED_MEMORY, angr.options.SYMBOL_FILL_UNCONSTRAINED_REGISTERS,
                    angr.options.STRICT_PAGE_ACCESS}
        opts_rm = set(angr.options.unicorn) | {angr.options.LAZY_SOLVES}
        st = p.factory.blank_state(addr=self.spec["addr"], add_options=opts_add, remove_options=opts_rm)
        st.globals["side"] = self.name
        # 0.4: registers angr filled with its own counter-named symbols -> shared names
        self.init_regs = []
        for r in p.arch.register_list:
            try:
                v = st.registers.load(r.name)
            except Exception:  # noqa
                continue
            if not v.symbolic:
                continue
            fills = [x for x in C.leaves(v) if x.op == "BVS" and x.args[0].startswith("reg_")]
            if not fills:
                continue
            for x in fills:
                v = v.replace(x, claripy.BVS(f"init_{r.name}_{x.size()}", x.size(), explicit_name=True))
            st.registers.store(r.name, v)
            self.init_regs.append(r.name)
        LSTATS["init_registers"] = sorted(set(LSTATS.get("init_registers", [])) | set(self.init_regs))
        regions = []
        rsp = C.STACK_TOP - 0x1000 - 8
        st.memory.map_region(C.STACK_TOP - C.STACK_WINDOW - 0x1000, C.STACK_WINDOW + 0x2000, 3)
        st.memory.store(C.STACK_TOP - C.STACK_WINDOW - 0x1000,
                        claripy.BVS("uninit_stack", (C.STACK_WINDOW + 0x2000) * 8, explicit_name=True))   # 0.4: shared
        st.regs.rsp = rsp
        st.memory.store(rsp, claripy.BVV(C.RET_ADDR, 64), endness="Iend_LE")
        regions.append(("stack", C.STACK_TOP - C.STACK_WINDOW, C.STACK_TOP, True))
        for lo, hi, wr in self.sections:
            regions.append(("section", lo, hi, wr))
        regions.append(("heap", procs.HEAP_BASE, procs.HEAP_LIMIT, True))
        st.memory.map_region(procs.HEAP_BASE, procs.HEAP_LIMIT - procs.HEAP_BASE, 3)
        self.region_list = []
        self.abi = []
        for i, r in enumerate(PE.ARG_REGS):
            nm = f"a{i}"
            self._decl_input(nm, 64, "int", False)
            setattr(st.regs, r, self._sym(nm))
            self.abi.append((r, nm, 64, False))
        for i in range(4):
            nm = f"f{i}"
            self._decl_input(nm, 64, "float", None)
            st.registers.store(f"xmm{i}", claripy.Concat(claripy.BVV(0, 64), self._sym(nm)))
        for i in range(PE.N_STACK_ARGS):
            nm = f"s{i}"
            self._decl_input(nm, 64, "int", False)
            st.memory.store(rsp + 0x28 + 8 * i, self._sym(nm), endness="Iend_LE")
        for j, r in enumerate(PE.CALLEE_SAVED):
            setattr(st.regs, r, 0x5EED000000000000 + j * 0x1000)
        for j, r in enumerate(["rax", "r10", "r11"]):
            setattr(st.regs, r, 0x5EEE000000000000 + j * 0x1000)
        self.globals_map = {}
        self.side_objects = []
        self.ptr_offs = {}
        st.globals["stream_names"] = {}
        st.globals["regions"] = tuple(regions)
        st.globals["objects"] = ()
        st.globals["visits"] = {}
        st.globals["written"] = frozenset()
        st.globals["lazy"] = {}
        st.memory.read_strategies = [PERegionStrategy04(self.budget.get("addr_limit", 256))]
        st.memory.write_strategies = [PERegionStrategy04(self.budget.get("addr_limit", 256), write=True)]
        st.inspect.b("mem_write", when=angr.BP_AFTER, action=self._on_write)
        self.divfaults = []
        st.options.add(angr.options.PRODUCE_ZERODIV_SUCCESSORS)
        self._divblocks = {}
        st.inspect.b("irsb", when=angr.BP_BEFORE, action=self._on_irsb)
        return st


# --------------------------------------------------------------------------- summary and comparison
def summarize04(side, s):
    """Signature + positional values of one completed path. Values: rax (if returned), then every 8-byte heap-chunk word
    containing a written byte, then every 8-byte input-region word containing a written byte. Labels name each value."""
    sig, vals, labels, cstrs = [s.globals["outcome"][0]], [], [], []
    if s.globals["outcome"][0] == "return":
        vals.append(s.regs.rax)
        labels.append("rax")
    ev = s.globals.get("heap_events", ())
    chunks = tuple(sorted(s.globals.get("heap_chunks", {}).items()))
    wr = s.globals["written"]
    hw = tuple((ln, tuple(i for i in range(ln) if addr + i in wr)) for addr, ln in chunks)
    sig.append(("heap", ev, hw))
    for ci, ((addr, ln), (_, offs)) in enumerate(zip(chunks, hw)):
        for w in sorted({o - o % 8 for o in offs}):
            vals.append(s.memory.load(addr + w, min(8, ln - w), endness="Iend_LE"))
            labels.append(f"heap{ci}+{w}")
    for stream in ("stdout", "stderr"):
        nt = tr.normalise(s, s.globals.get("trace:" + stream, ()))
        shape = []
        for seg in nt:
            if seg[0] == "lit":
                shape.append(("lit", seg[1]))
            elif seg[0] in ("int", "flt"):
                shape.append((seg[0], seg[1], seg[3].size()))
                vals.append(seg[3])
                labels.append(stream)
            elif seg[0] == "chr":
                shape.append(("chr",))
                vals.append(seg[1])
                labels.append(stream)
            elif seg[0] == "str":
                shape.append(("str",))
                cstrs.append(C._pad(seg[1]))
        sig.append((stream, tuple(shape)))
    owners = {side.addr_owner(a) for a in wr}
    bad = sorted({(w[0], w[1]) for w in owners if w[0] in ("unknown", "object")})
    if bad:
        sig.append(("unmodelled-writes", tuple(bad)))
    n_img = sum(1 for w in owners if w[0] == "image")
    if n_img:
        LSTATS["image_writes"] += n_img
    rw = sorted({(w[1], w[2] - w[2] % 8) for w in owners if w[0] == "region"})
    sig.append(("rwords", tuple(rw)))
    for nm, wo in rw:
        vals.append(s.memory.load(side.locate(("region", nm, wo)), 8, endness="Iend_LE"))
        labels.append(f"{nm}+{wo}")
    return {"sig": tuple(sig), "vals": vals, "labels": labels, "cstrs": cstrs,
            "pc": claripy.And(*s.solver.constraints) if s.solver.constraints else claripy.true(),
            "owners": set(), "state": s}


def _masked_overlap(A, B, x, y, timeout_ms, kinds):
    sm = claripy.Solver(timeout=timeout_ms)
    sm.add([mask(A.layout, x["cond"], kinds), mask(B.layout, y["cond"], kinds)])
    return sm


def _diff_labels(slv, xv, yv, labels, extra):
    try:
        vals = slv.batch_eval(list(xv) + list(yv), 1, extra_constraints=extra)[0]
    except Exception:  # noqa
        return []
    n = len(xv)
    return [(labels[i], hex(vals[i]), hex(vals[n + i])) for i in range(n) if vals[i] != vals[n + i]][:12]


def compare_groups04(A, B, deadline, timeout_ms, inputs, stats):
    """checker.compare_groups with the masked second stage (module docstring, point 1)."""
    sa = [summarize04(A, s) for s in A.completed]
    sb = [summarize04(B, s) for s in B.completed]
    for side, sums in ((A, sa), (B, sb)):
        for m in sums:
            if any(has_image_const(side.layout, v) for v in m["vals"]):
                LSTATS["paths_with_image_outputs"] += 1
    ga, gb = C.build_groups(A, sa, []), C.build_groups(B, sb, [])
    stats["groups"] = [len(ga), len(gb)]
    for x in ga:
        for y in gb:
            if C.time.time() > deadline:
                raise C.Budget("time")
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
            s.add(C.ackermann(x["uf"] + y["uf"]))
            if x["sig"] != y["sig"]:
                strip = lambda sig: tuple(e for e in sig if not (isinstance(e, tuple) and e and e[0] in ("stdout", "stderr")))
                if strip(x["sig"]) == strip(y["sig"]):
                    r = C.per_path(A, x["members"], B, y["members"], deadline, timeout_ms, inputs, stats)
                    if r:
                        return r
                    continue
                LSTATS["raw_struct_overlaps"] += 1
                kinds = set()
                sm = _masked_overlap(A, B, x, y, timeout_ms, kinds)
                try:
                    ov = sm.satisfiable() if kinds else True     # no layout constant: as 0.3
                except claripy.errors.ClaripyError:
                    LSTATS["masked_timeouts"] += 1
                    stats["timeouts"] += 1
                    continue
                if not ov:
                    LSTATS["explained_struct"] += 1
                    LSTATS["explained_coarse" if "coarse" in kinds else "explained_exact_only"] += 1
                    continue
                diff = [str(e) for e in set(x["sig"]) ^ set(y["sig"])][:6]
                return {"components": ["structure"], "structural": diff, "inputs": C.witness_from(s, inputs),
                        "paths": [x["sig"][0], y["sig"][0]], "masked": {"overlap": True, "kinds": sorted(kinds)}}
            ne = [("values", claripy.Or(*[p != q for p, q in zip(x["vals"], y["vals"])]))] if x["vals"] else []
            for p, q in zip(x["cstrs"], y["cstrs"]):
                ne.append(("string", tr.cstr_ne(p, q)))
            if not ne:
                stats["unsat"] += 1
                continue
            ne_raw = claripy.Or(*[e for _, e in ne])
            try:
                raw_sat = s.satisfiable(extra_constraints=[ne_raw])
            except claripy.errors.ClaripyError:
                stats["timeouts"] += 1
                continue
            kinds = set()
            xm = [mask(A.layout, v, kinds) for v in x["vals"]]
            ym = [mask(B.layout, v, kinds) for v in y["vals"]]
            if not raw_sat:
                stats["unsat"] += 1
                if kinds:   # equal raw; equal once masked? (an address equal in value, not in identity)
                    sm = claripy.Solver(timeout=timeout_ms)
                    sm.add([x["cond"], y["cond"]])
                    try:
                        if sm.satisfiable(extra_constraints=[claripy.Or(*[p != q for p, q in zip(xm, ym)])]):
                            LSTATS["identity_differs"] += 1
                    except claripy.errors.ClaripyError:
                        LSTATS["masked_timeouts"] += 1
                continue
            LSTATS["raw_value_diffs"] += 1
            sm = _masked_overlap(A, B, x, y, timeout_ms, kinds)
            sm.add(C.ackermann(x["uf"] + y["uf"]))
            ne_m = [("values", claripy.Or(*[p != q for p, q in zip(xm, ym)]))] if xm else []
            for p, q in zip(x["cstrs"], y["cstrs"]):
                ne_m.append(("string", tr.cstr_ne(p, q)))
            ne_mask = claripy.Or(*[e for _, e in ne_m])
            if not kinds:     # no layout constant in outputs or path conditions: the raw difference stands (as 0.3)
                comps = [c for c, e in ne if s.satisfiable(extra_constraints=[e])]
                ufv = sorted({v for _, e in ne for v in e.variables if v.startswith("uf_")})
                return {"components": comps, "inputs": C.witness_from(s, inputs, [ne_raw]),
                        "paths": [x["sig"][0], y["sig"][0]], "uf_vars": ufv,
                        "differs_raw": _diff_labels(s, x["vals"], y["vals"], x["members"][0]["labels"], [ne_raw]),
                        "masked": {"kinds": [], "witness": "raw (no layout constants)"}}
            try:
                m_sat = sm.satisfiable(extra_constraints=[ne_mask])
            except claripy.errors.ClaripyError:
                LSTATS["masked_timeouts"] += 1
                stats["timeouts"] += 1
                continue
            if not m_sat:
                LSTATS["explained_values"] += 1
                LSTATS["explained_coarse" if "coarse" in kinds else "explained_exact_only"] += 1
                stats["unsat"] += 1
                continue
            comps = [c for c, e in ne_m if sm.satisfiable(extra_constraints=[e])]
            # witness: an input on which the raw AND the masked outputs differ, if one exists; else the masked model
            joint = claripy.Solver(timeout=timeout_ms)
            joint.add([x["cond"], y["cond"], mask(A.layout, x["cond"]), mask(B.layout, y["cond"]), ne_raw, ne_mask])
            try:
                use_joint = joint.satisfiable()
            except claripy.errors.ClaripyError:
                use_joint = False
            wsolver = joint if use_joint else sm
            ufv = sorted({v for _, e in ne for v in e.variables if v.startswith("uf_")})
            return {"components": comps, "inputs": C.witness_from(wsolver, inputs, [] if use_joint else [ne_mask]),
                    "paths": [x["sig"][0], y["sig"][0]], "uf_vars": ufv,
                    "differs_raw": _diff_labels(s, x["vals"], y["vals"], x["members"][0]["labels"], [ne_raw]),
                    "differs_masked": _diff_labels(sm, xm, ym, x["members"][0]["labels"], [ne_mask]),
                    "masked": {"kinds": sorted(kinds), "witness": "raw+masked" if use_joint else "masked only"}}
    return None


# --------------------------------------------------------------------------- definition and entry point
DEFINITION_PE04 = dict(PE.DEFINITION_PE)
DEFINITION_PE04["inputs"] = (
    PE.DEFINITION_PE["inputs"] + "; 0.4: uninitialised stack, uninitialised heap-chunk bytes (by position in the heap "
    "event sequence) and registers without an input or sentinel (vector lanes, flags thunk, gs/TLS base) hold symbols "
    "shared by both sides")
DEFINITION_PE04["outputs"] = (
    "outcome (return/fault; integer division traps are faults); rax as a full 64-bit register; every 8-byte word of an "
    "input-derived region or heap chunk that contains a written byte; heap allocation sequence. Equality modulo "
    "layout: a difference counts only if it persists when every layout constant (64-bit address, or its negation, "
    "in the image, the import objects or the stack window) in outputs and path conditions is replaced by a symbol "
    "for its canonical token (executable / writable section; read-only section + first <= 8 content bytes; import "
    "name; stack); such a pair is at most BOUNDED, as is a pair with image addresses in its outputs or with writes "
    "into the image's data sections; xmm0 is not compared")
DEFINITION_PE04["calls"] = PE.DEFINITION_PE["calls"]


def assumptions04(spec, rec):
    return ["input-derived pointers are non-null, non-aliasing and point to 4 KB regions",
            "functions start from the binary's initial image; callee-saved registers hold fixed sentinels",
            "stack contents, heap-chunk contents and registers the caller does not set are unconstrained and the "
            "same on both sides",
            "image addresses are compared modulo layout (canonical tokens); two targets with the same token are "
            "indistinguishable",
            "no prototype: rax compared as a full 64-bit register, xmm0 not compared"]


def check_pe04(spec):
    C.Side = PESide04
    C.CHECKER_VERSION = CHECKER_VERSION
    C.DEFINITION = DEFINITION_PE04
    C.normalise_ptr = PE.pe_normalise
    C.abi.readonly_reader = lambda binary: []
    C.assumptions = assumptions04
    C.summarize = summarize04
    C.compare_groups = compare_groups04
    C.time = CLOCK
    _reset_stats()
    LAZYDIAG.clear()
    rec = C.check(spec)
    caps = []
    if LSTATS["paths_with_image_outputs"]:
        caps.append(f"image_addresses_in_outputs={LSTATS['paths_with_image_outputs']}")
    if LSTATS["explained_coarse"]:
        caps.append(f"layout_explained={LSTATS['explained_coarse']}")
    if LSTATS["identity_differs"]:
        caps.append(f"layout_identity_differs={LSTATS['identity_differs']}")
    if LSTATS["lazy_keys_masked"] or LSTATS["free_keys_masked"]:
        caps.append(f"layout_masked_keys={LSTATS['lazy_keys_masked'] + LSTATS['free_keys_masked']}")
    if LSTATS["image_writes"]:
        caps.append("image_writes_not_compared")
    rec["lazy_regions"] = {k: v for k, v in LAZYDIAG.items()}
    rec["image_writes"] = LSTATS["image_writes"]
    rec["layout"] = dict(LSTATS, cap_reasons=caps)
    if rec["verdict"] == "PROVED" and caps:
        rec["verdict"], rec["reason"] = "BOUNDED", ", ".join(caps)
    elif rec["verdict"] == "BOUNDED" and caps:
        rec["reason"] = f"{rec.get('reason')}; {', '.join(caps)}"
    return rec


def main():
    spec = json.load(open(sys.argv[1]))
    t_start = _time.time()
    rec = check_pe04(spec)
    rec["load_s"] = dict(LOAD_S)
    rec["time_incl_load_s"] = round(_time.time() - t_start, 3)
    rec["clock"] = "starts after both sides load"
    json.dump(rec, open(sys.argv[2], "w"), indent=1, default=str)
    print(rec["pair_id"], rec["verdict"], rec["reason"], rec["time_s"])


if __name__ == "__main__":
    main()
