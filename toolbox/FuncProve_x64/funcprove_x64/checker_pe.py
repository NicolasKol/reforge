"""PE / Microsoft x64 / C++ variant of the checker: proof_check_pe/0.1 (separate from checker.py, whose
benchmark results stay reproducible). No prototypes, no symbols: equivalence at register and memory level.

    python checker_pe.py <spec.json> <out.json>

Spec: {"pair_id", "sides": {"A": {"binary", "addr"}, "B": {...}}, "budget": {...}}  (addr = absolute VA)

Equivalence definition (DEFINITION_PE, written into every record):
  inputs   rcx, rdx, r8, r9 (64-bit), the low 64 bits of xmm0-xmm3, and 8 stack argument slots above the 32-byte
           shadow space are symbolic and shared by both functions. Callee-saved registers hold fixed sentinels.
           A value derived from the inputs that is used as an address gets its own 4 KB region with symbolic
           contents; the region's address is a hash of the value's symbolic expression, so both functions map
           the same input pointer to the same region (pointers are non-null, non-aliasing; inputs that would
           leave the region are excluded and counted). Everything else is the binary's initial image.
  outputs  outcome (return / fault, an integer division trap is a fault); rax as a full 64-bit register (no
           prototype says how much of it is the return value, so differences in unspecified upper bits count);
           the final bytes that either function wrote into input-derived regions and heap chunks, compared per
           8-byte word; the heap allocation sequence. Not compared, and therefore never PROVED (at most BOUNDED):
           writes into the image's own data sections (their addresses differ between builds), and output words
           whose value is an address inside the image (normalised to the section they point into).
           Not compared at all: xmm0 (float returns are missed: a known gap).
  calls    code inside the binary is executed; imports: memset, memcpy, memmove, strlen, malloc, calloc, realloc,
           free, operator new / delete (heap model); every other import (C++ runtime, Windows API, exceptions)
           ends the pair as UNSUPPORTED. Indirect calls through input memory (virtual calls on input objects)
           have a symbolic target and are UNSUPPORTED.
  bound    as checker.py (visit bound per call site, concrete loops never cut).
No native cross-check: these are Windows executables and the harness runs in a Linux container.
"""
import hashlib
import json
import sys
import time

import angr
from angr import claripy

from funcprove_x64 import abi
from funcprove_x64 import checker as C
from funcprove_x64 import procs

CHECKER_VERSION = "proof_check_pe/0.2"   # 0.2: rax image constants normalised (before any graded run)
ARG_REGS = ["rcx", "rdx", "r8", "r9"]
CALLEE_SAVED = ["rbx", "rbp", "rsi", "rdi", "r12", "r13", "r14", "r15"]
LAZY_BASE = 0x200000000
LAZY_SLOTS = 1 << 16
LAZY_STRIDE = 0x10000
LAZY_SIZE = 0x1000
N_STACK_ARGS = 8
FASTFAIL = bytes.fromhex("cd29")   # int 0x29

DEFINITION_PE = {k.strip(): v for k, v in (
    ("inputs", "rcx, rdx, r8, r9 (64-bit), low 64 bits of xmm0-3, 8 stack argument slots above the shadow space: "
               "symbolic and shared; callee-saved registers fixed sentinels; an input-derived value used as an "
               "address gets a 4 KB symbolic region at an address hashed from its symbolic expression (same on "
               "both sides); everything else is the binary's initial image"),
    ("outputs", "outcome (return/fault; integer division traps are faults); rax as a full 64-bit register; final "
                "bytes either function wrote into input-derived regions and heap chunks (per 8-byte word); heap "
                "allocation sequence. Writes into the image's data sections and output words holding image "
                "addresses are not compared (the pair is then at most BOUNDED); xmm0 is not compared"),
    ("calls", "code inside the binary executed; imports memset/memcpy/memmove/strlen/malloc/calloc/realloc/free/"
              "operator new/delete modelled; any other import UNSUPPORTED; symbolic call targets UNSUPPORTED"),
    ("bound", C.DEFINITION["bound"]),
)}

class FastFail(angr.SimProcedure):
    """int 0x29 (__fastfail: /GS cookie failure, bounds checks): the process terminates -> outcome fault."""
    NO_RET = True

    def run(self):
        self.state.globals["outcome"] = ("fault",)
        self.exit(0)


class pe_free(procs.free):
    """free / operator delete. A pointer that is not a model-heap chunk (an input-derived pointer, e.g. a member
    freed by a destructor) is recorded as an event keyed by its symbolic expression, the same on both sides."""
    def run(self, p, *rest):
        if p.symbolic and len(self.state.solver.eval_upto(p, 2)) != 1:
            procs._append(self.state, "heap_events", ("free-input", hashlib.sha1(str(p).encode()).hexdigest()[:16]))
            return None
        v = self.state.solver.eval(p)
        if v and v not in self.state.globals.get("heap_chunks", {}):
            procs._append(self.state, "heap_events", ("free-input", hex(v) if not (LAZY_BASE <= v < LAZY_BASE + LAZY_SLOTS * LAZY_STRIDE) else "lazy"))
            return None
        return super().run(p)


PE_MODELS = {
    "memset": procs.memset, "memcpy": procs.memcpy, "memmove": procs.memcpy, "strlen": procs.strlen,
    "malloc": procs.malloc, "calloc": procs.calloc, "realloc": procs.realloc, "free": pe_free,
    "??2@YAPEAX_K@Z": procs.malloc, "??_U@YAPEAX_K@Z": procs.malloc,           # operator new, new[]
    "??3@YAXPEAX@Z": pe_free, "??_V@YAXPEAX@Z": pe_free,                       # operator delete, delete[]
    "??3@YAXPEAX_K@Z": pe_free, "??_V@YAXPEAX_K@Z": pe_free,                   # sized delete
}

_IMAGE = {"sections": [], "normalised": 0}


def pe_normalise(value, symbols, ro=None):
    """Image addresses -> the section they point into (layout differs between builds); else raw."""
    if value == 0:
        return ("null",)
    for name, lo, size in _IMAGE["sections"]:
        if lo <= value < lo + size:
            _IMAGE["normalised"] += 1
            return ("img", name)
    return ("raw", value)


def _terms(e):
    if e.op == "__add__":
        out = []
        for a in e.args:
            out += _terms(a)
        return out
    return [e]


def pointer_term(addr):
    """The single 64-bit symbolic term of an address that can be a base pointer, or None."""
    cands = [t for t in _terms(addr) if t.symbolic and t.size() == 64
             and t.op not in ("__mul__", "__lshift__", "SignExt", "ZeroExt", "__and__", "__or__")]
    return cands[0] if len(cands) == 1 else None


class PERegionStrategy(C.RegionStrategy):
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
                cand = pointer_term(addr)
                if cand is not None:
                    key = hashlib.sha1(str(cand).encode()).hexdigest()
                    slot = int(key[:8], 16) % LAZY_SLOTS
                    lo = LAZY_BASE + slot * LAZY_STRIDE
                    lazy = dict(st.globals.get("lazy", {}))
                    if lo not in lazy:
                        st.memory.map_region(lo, LAZY_SIZE, 3)
                        st.memory.store(lo, claripy.BVS(f"lz_{slot:05x}", LAZY_SIZE * 8, explicit_name=True), inspect=False)
                        lazy[lo] = str(cand)[:200]
                        st.globals["lazy"] = lazy
                        st.globals["regions"] = tuple(st.globals["regions"]) + (("param", lo, lo + LAZY_SIZE, True),)
                    if st.solver.satisfiable(extra_constraints=[cand == lo]):
                        st.add_constraints(cand == lo)
        return super()._concretize(memory, addr, **kwargs)


class PESide(C.Side):
    def load(self):
        self.p = angr.Project(self.spec["binary"], auto_load_libs=False)
        mo = self.p.loader.main_object
        self.sections = [(s.vaddr, s.vaddr + s.memsize, bool(s.is_writable)) for s in mo.sections
                         if s.vaddr and s.memsize and s.is_readable]
        self.image_sections = [(s.name.strip("\x00") or "?", s.vaddr, s.memsize) for s in mo.sections if s.vaddr and s.memsize]
        _IMAGE["sections"] = self.image_sections
        self.models_used = {}
        for name in mo.imports:
            if name in PE_MODELS:
                self.p.hook_symbol(name, PE_MODELS[name](display_name=name), replace=True)
                self.models_used[name] = "MODEL"
            else:
                self.p.hook_symbol(name, procs.UnsupportedCall(display_name=name), replace=True)
        self.p.hook(C.RET_ADDR, C.Done())
        # __fastfail sites: every 'int 0x29' byte pattern in executable sections (a hook on a non-instruction
        # address is never reached)
        self.fastfail_sites = 0
        for sec in mo.sections:
            if sec.is_executable and sec.memsize:
                data = self.p.loader.memory.load(sec.vaddr, min(sec.memsize, sec.filesize or sec.memsize))
                i = data.find(FASTFAIL)
                while i >= 0:
                    self.p.hook(sec.vaddr + i, FastFail(), length=2)
                    self.fastfail_sites += 1
                    i = data.find(FASTFAIL, i + 1)

    def make_state(self):
        p = self.p
        opts_add = {angr.options.SYMBOL_FILL_UNCONSTRAINED_MEMORY, angr.options.SYMBOL_FILL_UNCONSTRAINED_REGISTERS,
                    angr.options.STRICT_PAGE_ACCESS}
        opts_rm = set(angr.options.unicorn) | {angr.options.LAZY_SOLVES}
        st = p.factory.blank_state(addr=self.spec["addr"], add_options=opts_add, remove_options=opts_rm)
        st.globals["side"] = self.name
        regions = []
        rsp = C.STACK_TOP - 0x1000 - 8          # rsp = 8 mod 16 at entry (return address pushed)
        st.memory.map_region(C.STACK_TOP - C.STACK_WINDOW - 0x1000, C.STACK_WINDOW + 0x2000, 3)
        st.memory.store(C.STACK_TOP - C.STACK_WINDOW - 0x1000,
                        claripy.BVS(f"uninit_stack_{self.name}", (C.STACK_WINDOW + 0x2000) * 8, explicit_name=True))
        st.regs.rsp = rsp
        st.memory.store(rsp, claripy.BVV(C.RET_ADDR, 64), endness="Iend_LE")
        regions.append(("stack", C.STACK_TOP - C.STACK_WINDOW, C.STACK_TOP, True))
        for lo, hi, wr in self.sections:
            regions.append(("section", lo, hi, wr))
        regions.append(("heap", procs.HEAP_BASE, procs.HEAP_LIMIT, True))
        st.memory.map_region(procs.HEAP_BASE, procs.HEAP_LIMIT - procs.HEAP_BASE, 3)
        self.region_list = []
        self.abi = []
        for i, r in enumerate(ARG_REGS):
            nm = f"a{i}"
            self._decl_input(nm, 64, "int", False)
            setattr(st.regs, r, self._sym(nm))
            self.abi.append((r, nm, 64, False))
        for i in range(4):
            nm = f"f{i}"
            self._decl_input(nm, 64, "float", None)
            st.registers.store(f"xmm{i}", claripy.Concat(claripy.BVV(0, 64), self._sym(nm)))
        for i in range(N_STACK_ARGS):           # [rsp + 8] .. [rsp + 0x27] is the shadow space
            nm = f"s{i}"
            self._decl_input(nm, 64, "int", False)
            st.memory.store(rsp + 0x28 + 8 * i, self._sym(nm), endness="Iend_LE")
        for j, r in enumerate(CALLEE_SAVED):
            setattr(st.regs, r, 0x5EED000000000000 + j * 0x1000)
        # volatile registers that are not arguments: the same sentinel on both sides (a void function that
        # never writes rax must not differ in it)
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
        st.memory.read_strategies = [PERegionStrategy(self.budget.get("addr_limit", 256))]
        st.memory.write_strategies = [PERegionStrategy(self.budget.get("addr_limit", 256), write=True)]
        st.inspect.b("mem_write", when=angr.BP_AFTER, action=self._on_write)
        self.divfaults = []
        st.options.add(angr.options.PRODUCE_ZERODIV_SUCCESSORS)
        self._divblocks = {}
        st.inspect.b("irsb", when=angr.BP_BEFORE, action=self._on_irsb)
        return st

    def ret_component(self, s):
        """rax as two compared values: rax with an image-address constant removed, and a token for the section that
        constant points into (0 if none). Image addresses differ between builds (e.g. a getter returning &table[i])."""
        rax = s.regs.rax
        terms = _terms(rax)
        img = []
        for t in terms:
            if not t.symbolic:
                v = s.solver.eval(t)
                for idx, (name, lo, size) in enumerate(self.image_sections):
                    if lo <= v < lo + size:
                        img.append((t, idx))
                        break
        if len(img) == 1:
            rest = [t for t in terms if t is not img[0][0]]
            stripped = rest[0] if len(rest) == 1 else (claripy.BVV(0, 64) if not rest else sum(rest[1:], rest[0]))
            _IMAGE["normalised"] += 1
            return ("bytes", [stripped, claripy.BVV(img[0][1] + 1, 64)])
        return ("bytes", [rax, claripy.BVV(0, 64)])

    def ptr_word(self, owner):
        kind, nm, off = owner
        return off - off % 8 if kind == "region" else None

    def symbols(self):
        return self.image_sections

    def addr_owner(self, a):
        if LAZY_BASE <= a < LAZY_BASE + LAZY_SLOTS * LAZY_STRIDE:
            slot, off = divmod(a - LAZY_BASE, LAZY_STRIDE)
            return ("region", f"lz{slot:05x}", off)
        if procs.HEAP_BASE <= a < procs.HEAP_LIMIT:
            return ("heap", None, a)
        for lo, hi, wr in self.sections:
            if lo <= a < hi:
                return ("image", None, a)
        return ("unknown", None, a)

    def locate(self, owner):
        kind, nm, off = owner
        if kind == "region" and nm.startswith("lz"):
            return LAZY_BASE + int(nm[2:], 16) * LAZY_STRIDE + off
        if kind == "heap":
            return off
        return None


def check_pe(spec):
    # reuse checker.check with the PE side, definition and normaliser (one pair per process)
    C.Side = PESide
    C.CHECKER_VERSION = CHECKER_VERSION
    C.DEFINITION = DEFINITION_PE
    C.normalise_ptr = pe_normalise
    C.abi.readonly_reader = lambda binary: []
    C.assumptions = lambda spec, rec: [
        "input-derived pointers are non-null, non-aliasing and point to 4 KB regions",
        "functions start from the binary's initial image; callee-saved registers hold fixed sentinels",
        "stack contents not written by the function are unconstrained and distinct per side",
        "no prototype: rax compared as a full 64-bit register, xmm0 not compared"]
    _IMAGE["normalised"] = 0
    rec = C.check(spec)
    image_writes = 0
    rec["image_pointer_words_normalised"] = _IMAGE["normalised"]
    if rec["verdict"] == "PROVED":
        # image-data writes / image pointers are not compared: never PROVED then
        notes = []
        if _IMAGE["normalised"]:
            notes.append(f"image_pointer_words_normalised={_IMAGE['normalised']}")
        if rec.get("image_writes"):
            notes.append("image_writes_not_compared")
        if notes:
            rec["verdict"], rec["reason"] = "BOUNDED", ", ".join(notes)
    return rec


_orig_summarize = C.summarize


def _summarize_pe(side, s):
    """As checker.summarize; additionally counts writes into the image's data sections (not compared)."""
    n = sum(1 for a in s.globals["written"] if side.addr_owner(a)[0] == "image")
    if n:
        _IMAGE["image_writes"] = _IMAGE.get("image_writes", 0) + n
    return _orig_summarize(side, s)


C.summarize = _summarize_pe
_orig_check = C.check


def _check_with_image_flag(spec):
    _IMAGE["image_writes"] = 0
    rec = _orig_check(spec)
    rec["image_writes"] = _IMAGE.get("image_writes", 0)
    return rec


C_check_inner = _check_with_image_flag


def main():
    spec = json.load(open(sys.argv[1]))
    C.check = C_check_inner
    rec = check_pe(spec)
    json.dump(rec, open(sys.argv[2], "w"), indent=1, default=str)
    print(rec["pair_id"], rec["verdict"], rec["reason"], rec["time_s"])


if __name__ == "__main__":
    main()
