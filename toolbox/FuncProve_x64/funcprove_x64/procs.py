"""Models of library calls used by the equivalence checker.

Three kinds of model, each listed in the verdict record:
- OUTPUT: printf/puts/putchar/putc/fputc/fputs/fwrite to stdout. The call appends structured
  segments (literal bytes, integer/char/string/float "holes" holding the symbolic value) to the
  path's output trace. Traces are compared after normalisation (see trace.py), so the compiler's
  printf->puts/putchar rewrites do not matter.
- EXACT: strlen, memset, memcpy, sqrt (IEEE correctly rounded), abs, __ctype_b_loc (angr's).
- UF (uninterpreted): sin, cos, exp, log, fmod, sincos. Result is a fresh symbol; equal arguments
  imply equal results across both functions (Ackermann constraints added at comparison time).
- HEAP: malloc/calloc/free/realloc with a bump allocator at a fixed base (same on both sides);
  realloc/free of a pointer that the allocator did not hand out -> UNSUPPORTED.
Every other import -> UNSUPPORTED(libc:<name>) when reached.
"""
import angr
from angr import claripy

HEAP_BASE = 0x30000000
HEAP_LIMIT = 0x30000000 + 0x100000
MAX_STR = 64


class Unsupported(Exception):
    def __init__(self, construct):
        super().__init__(construct)
        self.construct = construct


def _append(state, key, item):
    lst = list(state.globals.get(key, ()))
    lst.append(item)
    state.globals[key] = tuple(lst)


def read_cstring(state, ptr, max_len=MAX_STR):
    """Return list of 8-bit ASTs up to and including the first byte that is certainly NUL,
    at most max_len bytes. The caller decides what to do with symbolic bytes."""
    out = []
    for i in range(max_len):
        b = state.memory.load(ptr + i, 1)
        out.append(b)
        if not b.symbolic and state.solver.eval(b) == 0:
            return out, True
        if b.symbolic and not state.solver.satisfiable(extra_constraints=[b != 0]):
            return out, True
    return out, False


def _concrete_bytes(state, bs):
    if any(b.symbolic for b in bs):
        return None
    return bytes(state.solver.eval(b) for b in bs)


class _Base(angr.SimProcedure):
    def stream_name(self, fp):
        """Identify a FILE* by the binary's copy-relocated stdout/stderr object."""
        names = self.state.globals.get("stream_names", {})
        if fp.symbolic:
            raise Unsupported("output:symbolic FILE*")
        v = self.state.solver.eval(fp)
        # fp is the *value* of the stdout variable; we stored the values angr placed there
        return names.get(v, None)


def parse_format(fmt: bytes):
    """Split a printf format string into literal bytes and conversion specs.
    Returns list of bytes | dict(spec, conv, flags, width, prec, length)."""
    out, i, lit = [], 0, b""
    while i < len(fmt):
        c = fmt[i:i + 1]
        if c != b"%":
            lit += c
            i += 1
            continue
        if fmt[i + 1:i + 2] == b"%":
            lit += b"%"
            i += 2
            continue
        j = i + 1
        flags = b""
        while fmt[j:j + 1] in (b"-", b"+", b" ", b"#", b"0"):
            flags += fmt[j:j + 1]
            j += 1
        width = b""
        while fmt[j:j + 1].isdigit() or fmt[j:j + 1] == b"*":
            width += fmt[j:j + 1]
            j += 1
        prec = None
        if fmt[j:j + 1] == b".":
            j += 1
            prec = b""
            while fmt[j:j + 1].isdigit() or fmt[j:j + 1] == b"*":
                prec += fmt[j:j + 1]
                j += 1
        length = b""
        while fmt[j:j + 1] in (b"h", b"l", b"L", b"q", b"j", b"z", b"t"):
            length += fmt[j:j + 1]
            j += 1
        conv = fmt[j:j + 1]
        j += 1
        if lit:
            out.append(lit)
            lit = b""
        out.append({"spec": fmt[i:j].decode("latin-1"), "conv": conv.decode("latin-1"), "flags": flags.decode(),
                    "width": width.decode(), "prec": None if prec is None else prec.decode(), "length": length.decode()})
        i = j
    if lit:
        out.append(lit)
    return out


class OutputMixin:
    def emit(self, stream, segs):
        _append(self.state, "trace:" + stream, tuple(segs))

    def str_segment(self, ptr):
        bs = bounded_cstring(self.state, ptr, MAX_STR)
        cb = _concrete_bytes(self.state, bs)
        if cb is not None:
            return ("lit", cb.split(b"\0")[0])
        return ("str", tuple(bs))


class printf(_Base, OutputMixin):
    """printf(fmt, ...) with a concrete format string."""

    def run(self, fmt_ptr):
        self.do_format(fmt_ptr, arg_index=1, stream="stdout")
        return self.ret_value()

    def ret_value(self):
        k = self.state.globals.get("nout", 0)
        self.state.globals["nout"] = k + 1
        return claripy.BVS(f"uf_printf_ret_{k}", 32, explicit_name=True).zero_extend(32)

    def do_format(self, fmt_ptr, arg_index, stream):
        bs, term = read_cstring(self.state, fmt_ptr, 512)
        fmt = _concrete_bytes(self.state, bs)
        if fmt is None or not term:
            raise Unsupported("output:symbolic format string")
        fmt = fmt[:-1]
        parts = parse_format(fmt)
        segs = []
        int_i, fp_i = arg_index, 0
        cc = self.cc
        for p in parts:
            if isinstance(p, bytes):
                segs.append(("lit", p))
                continue
            if "*" in p["width"] or (p["prec"] and "*" in p["prec"]):
                raise Unsupported("output:printf star width")
            conv = p["conv"]
            if conv in "diuxXoc":
                v = self.int_arg(int_i)
                int_i += 1
                size = 8 if p["length"] in ("l", "ll", "z", "j", "t", "q") else (2 if p["length"] == "h" else (1 if p["length"] == "hh" else 4))
                if conv == "c":
                    segs.append(("chr", v[7:0]))
                else:
                    segs.append(("int", p["spec"], conv, v[size * 8 - 1:0]))
            elif conv == "s":
                v = self.int_arg(int_i)
                int_i += 1
                s = self.str_segment(v)
                if p["width"] or p["prec"] is not None:
                    if s[0] != "lit":
                        raise Unsupported("output:padded symbolic string")
                    w = int(p["width"]) if p["width"] else 0
                    val = s[1] if p["prec"] in (None, "") else s[1][:int(p["prec"])]
                    val = val.ljust(w) if "-" in p["flags"] else val.rjust(w)
                    s = ("lit", val)
                segs.append(s)
            elif conv in "fFeEgG":
                v = self.fp_arg(fp_i)
                fp_i += 1
                segs.append(("flt", p["spec"], conv, v))
            elif conv == "p":
                raise Unsupported("output:%p")
            else:
                raise Unsupported(f"output:conversion {conv}")
        self.emit(stream, segs)

    def int_arg(self, i):
        regs = ["rdi", "rsi", "rdx", "rcx", "r8", "r9"]
        if i < 6:
            return getattr(self.state.regs, regs[i])
        # stack args: return address at [rsp], then args
        return self.state.memory.load(self.state.regs.rsp + 8 + 8 * (i - 6), 8, endness="Iend_LE")

    def fp_arg(self, i):
        if i >= 8:
            raise Unsupported("output:more than 8 fp args")
        return getattr(self.state.regs, f"xmm{i}")[63:0]


class puts(_Base, OutputMixin):
    def run(self, s):
        self.emit("stdout", [self.str_segment(s), ("lit", b"\n")])
        return claripy.BVV(1, 64)


class putchar(_Base, OutputMixin):
    def run(self, c):
        self.emit("stdout", [("chr", c[7:0])])
        return c[31:0].zero_extend(32) & 0xFF


class putc(_Base, OutputMixin):
    def run(self, c, fp):
        st = self.stream_name(fp)
        if st is None:
            raise Unsupported("output:unknown FILE*")
        self.emit(st, [("chr", c[7:0])])
        return c[31:0].zero_extend(32) & 0xFF


class fputs(_Base, OutputMixin):
    def run(self, s, fp):
        st = self.stream_name(fp)
        if st is None:
            raise Unsupported("output:unknown FILE*")
        self.emit(st, [self.str_segment(s)])
        return claripy.BVV(1, 64)


class fwrite(_Base, OutputMixin):
    def run(self, ptr, size, n, fp):
        st = self.stream_name(fp)
        if st is None or size.symbolic or n.symbolic:
            raise Unsupported("output:fwrite symbolic")
        ln = self.state.solver.eval(size) * self.state.solver.eval(n)
        bs = [self.state.memory.load(ptr + i, 1) for i in range(ln)]
        cb = _concrete_bytes(self.state, bs)
        self.emit(st, [("lit", cb)] if cb is not None else [("chr", b) for b in bs])
        return n


class fprintf(printf):
    def run(self, fp, fmt_ptr):
        st = self.stream_name(fp)
        if st is None:
            raise Unsupported("output:unknown FILE*")
        self.do_format(fmt_ptr, arg_index=2, stream=st)
        return self.ret_value()


# ---------------------------------------------------------------- exact models
def bounded_cstring(state, ptr, max_len):
    """Bytes of a C string up to max_len. If a NUL is not certain within max_len bytes, inputs
    without a NUL in the first max_len bytes are excluded (constraint + 'string_narrowed' flag)."""
    bs, term = read_cstring(state, ptr, max_len)
    if not term:
        cond = claripy.Or(*[b == 0 for b in bs])
        if not state.solver.satisfiable(extra_constraints=[cond]):
            raise Unsupported("string:no NUL within %d bytes" % max_len)
        state.add_constraints(cond)
        state.globals["string_narrowed"] = state.globals.get("string_narrowed", 0) + 1
    return bs


class strlen(_Base):
    def run(self, s):
        bs = bounded_cstring(self.state, s, MAX_STR)
        expr = claripy.BVV(len(bs) - 1, 64)
        for i in range(len(bs) - 2, -1, -1):
            expr = claripy.If(bs[i] == 0, claripy.BVV(i, 64), expr)
        return expr


class memset(_Base):
    def run(self, dst, c, n):
        if n.symbolic:
            raise Unsupported("libc:memset symbolic length")
        ln = self.state.solver.eval(n)
        if ln:
            self.state.memory.store(dst, claripy.Concat(*([c[7:0]] * ln)))
        return dst


class memcpy(_Base):
    def run(self, dst, src, n):
        if n.symbolic:
            raise Unsupported("libc:memcpy symbolic length")
        ln = self.state.solver.eval(n)
        if ln:
            self.state.memory.store(dst, self.state.memory.load(src, ln))
        return dst


class sqrt(_Base):
    def run(self):
        xv = self.state.regs.xmm0[63:0].raw_to_fp()
        r = claripy.fpSqrt(claripy.fp.RM.RM_NearestTiesEven, xv).raw_to_bv()
        self.state.regs.xmm0 = claripy.Concat(claripy.BVV(0, 64), r)
        self.ret()


def _uf(state, name, args, bits=64):
    k = state.globals.get("nuf", 0)
    state.globals["nuf"] = k + 1
    side = state.globals.get("side", "x")
    sym = claripy.BVS(f"uf_{name}_{side}_{k}", bits, explicit_name=True)
    _append(state, "ufcalls", (name, tuple(args), sym))
    return sym


class _UF1(_Base):
    NAME = None

    def run(self):
        x = self.state.regs.xmm0[63:0]
        r = _uf(self.state, self.NAME, [x])
        self.state.regs.xmm0 = claripy.Concat(claripy.BVV(0, 64), r)
        self.ret()


class sin(_UF1):
    NAME = "sin"


class cos(_UF1):
    NAME = "cos"


class exp(_UF1):
    NAME = "exp"


class log(_UF1):
    NAME = "log"


class fmod(_Base):
    def run(self):
        x = self.state.regs.xmm0[63:0]
        y = self.state.regs.xmm1[63:0]
        r = _uf(self.state, "fmod", [x, y])
        self.state.regs.xmm0 = claripy.Concat(claripy.BVV(0, 64), r)
        self.ret()


class sincos(_Base):
    def run(self, sp, cp):
        x = self.state.regs.xmm0[63:0]
        s = _uf(self.state, "sin", [x])
        c = _uf(self.state, "cos", [x])
        self.state.memory.store(sp, s, endness="Iend_LE")
        self.state.memory.store(cp, c, endness="Iend_LE")
        return None


class abs_(_Base):
    def run(self, x):
        v = x[31:0]
        return claripy.If(v.SLT(0), -v, v).sign_extend(32)


# ---------------------------------------------------------------- heap
class malloc(_Base):
    def run(self, n):
        return self.alloc(n, zero=False)

    def alloc(self, n, zero):
        if n.symbolic:
            vals = self.state.solver.eval_upto(n, 2)
            if len(vals) != 1:
                raise Unsupported("heap:symbolic allocation size")
        ln = self.state.solver.eval(n)
        top = self.state.globals.get("heap_top", HEAP_BASE)
        addr = top
        top = (top + max(ln, 1) + 15) & ~15
        if top > HEAP_LIMIT:
            raise Unsupported("heap:exhausted model heap")
        self.state.globals["heap_top"] = top
        chunks = dict(self.state.globals.get("heap_chunks", {}))
        chunks[addr] = ln
        self.state.globals["heap_chunks"] = chunks
        if zero and ln:
            self.state.memory.store(addr, claripy.BVV(0, ln * 8))
        elif ln:
            # malloc'd memory is uninitialised; filled explicitly (see checker.py on lazy fills)
            k = len(self.state.globals.get("heap_events", ()))
            side = self.state.globals.get("side", "x")
            self.state.memory.store(addr, claripy.BVS(f"uninit_heap_{side}_{k}", ln * 8, explicit_name=True),
                                    inspect=False)   # not a write by the function
        _append(self.state, "heap_events", ("alloc", ln))
        return claripy.BVV(addr, 64)


class calloc(malloc):
    def run(self, a, b):
        if a.symbolic or b.symbolic:
            raise Unsupported("heap:symbolic allocation size")
        return self.alloc(claripy.BVV(self.state.solver.eval(a) * self.state.solver.eval(b), 64), zero=True)


class free(_Base):
    def run(self, p):
        if p.symbolic:
            vals = self.state.solver.eval_upto(p, 2)
            if len(vals) != 1:
                raise Unsupported("heap:free of symbolic pointer")
        v = self.state.solver.eval(p)
        if v == 0:
            return None
        chunks = dict(self.state.globals.get("heap_chunks", {}))
        if v not in chunks:
            raise Unsupported("heap:free of pointer not from model heap")
        del chunks[v]
        self.state.globals["heap_chunks"] = chunks
        _append(self.state, "heap_events", ("free", v))
        return None


class realloc(malloc):
    def run(self, p, n):
        if p.symbolic and len(self.state.solver.eval_upto(p, 2)) != 1:
            raise Unsupported("heap:realloc of symbolic pointer")
        v = self.state.solver.eval(p)
        if v == 0:
            return self.alloc(n, zero=False)
        chunks = dict(self.state.globals.get("heap_chunks", {}))
        if v not in chunks:
            raise Unsupported("heap:realloc of pointer not from model heap")
        old = chunks[v]
        newp = self.alloc(n, zero=False)
        ln = min(old, self.state.solver.eval(n))
        if ln:
            self.state.memory.store(newp, self.state.memory.load(v, ln))
        chunks = dict(self.state.globals.get("heap_chunks", {}))
        del chunks[v]
        self.state.globals["heap_chunks"] = chunks
        return newp


class exit_(_Base):
    NO_RET = True

    def run(self, code):
        self.state.globals["outcome"] = ("exit",)
        self.state.globals["exit_code"] = code[31:0]
        self.exit(code)


class abort(_Base):
    NO_RET = True

    def run(self):
        self.state.globals["outcome"] = ("abort",)
        self.exit(134)


class UnsupportedCall(angr.SimProcedure):
    def run(self, name=None):
        raise Unsupported(f"libc:{self.display_name}")


MODELS = {
    "printf": (printf, "OUTPUT"), "puts": (puts, "OUTPUT"), "putchar": (putchar, "OUTPUT"),
    "putc": (putc, "OUTPUT"), "_IO_putc": (putc, "OUTPUT"), "fputc": (putc, "OUTPUT"),
    "fputs": (fputs, "OUTPUT"), "fwrite": (fwrite, "OUTPUT"), "fprintf": (fprintf, "OUTPUT"),
    "strlen": (strlen, "EXACT"), "memset": (memset, "EXACT"), "memcpy": (memcpy, "EXACT"),
    "abs": (abs_, "EXACT"), "sqrt": (sqrt, "EXACT(IEEE)"),
    "sin": (sin, "UF"), "cos": (cos, "UF"), "exp": (exp, "UF"), "log": (log, "UF"), "fmod": (fmod, "UF"),
    "sincos": (sincos, "UF"),
    "malloc": (malloc, "HEAP"), "calloc": (calloc, "HEAP"), "free": (free, "HEAP"), "realloc": (realloc, "HEAP"),
    "exit": (exit_, "EXIT"), "abort": (abort, "EXIT"),
}
# __ctype_b_loc uses angr's own model.
ANGR_OWN = {"__ctype_b_loc": "EXACT(angr)", "__ctype_tolower_loc": "EXACT(angr)", "__ctype_toupper_loc": "EXACT(angr)"}
