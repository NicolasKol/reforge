"""Normalisation and comparison of output traces (stdout/stderr) recorded by procs.py.

A trace is a sequence of segments: ("lit", bytes), ("int", spec, conv, bv), ("chr", bv8),
("str", (bv8, ...)), ("flt", spec, conv, bv64). Holes whose value is unique on the path are
rendered to literal bytes with C printf semantics; adjacent literals are merged. Two traces with the
same shape are equal iff every pair of holes is equal (one SMT disjunction). Traces of different
shape are rendered concretely under up to 3 joint models; a differing rendering gives a witness,
otherwise the pair is 'unresolved'.
"""
import struct

from angr import claripy


def _fmt_int(spec, conv, v, bits):
    s = spec.replace("hh", "").replace("ll", "").replace("l", "").replace("h", "").replace("z", "").replace("j", "").replace("t", "")
    if conv in "di":
        if v >> (bits - 1):
            v -= 1 << bits
        s = s[:-1] + "d"
    elif conv == "u":
        s = s[:-1] + "d"
    return (s % v).encode("latin-1")


def _fmt_flt(spec, conv, bits64):
    d = struct.unpack("<d", struct.pack("<Q", bits64))[0]
    s = spec.replace("l", "").replace("L", "")
    txt = s % d
    return txt.encode("latin-1")


def _render_seg(seg, ev):
    k = seg[0]
    if k == "lit":
        return seg[1]
    if k == "int":
        bv = seg[3]
        return _fmt_int(seg[1], seg[2], ev(bv), bv.size())
    if k == "chr":
        return bytes([ev(seg[1]) & 0xFF])
    if k == "str":
        out = b""
        for b in seg[1]:
            x = ev(b)
            if x == 0:
                break
            out += bytes([x])
        return out
    if k == "flt":
        return _fmt_flt(seg[1], seg[2], ev(seg[3]))
    raise ValueError(k)


def _vars(seg):
    k = seg[0]
    if k == "int":
        return [seg[3]]
    if k in ("chr",):
        return [seg[1]]
    if k == "str":
        return list(seg[1])
    if k == "flt":
        return [seg[3]]
    return []


def normalise(state, trace):
    segs = [seg for ev in trace for seg in ev]
    out = []
    for seg in segs:
        vs = _vars(seg)
        if vs and all((not v.symbolic) or state.solver.unique(v) for v in vs):
            seg = ("lit", _render_seg(seg, lambda e: state.solver.eval(e)))
        if seg[0] == "lit" and out and out[-1][0] == "lit":
            out[-1] = ("lit", out[-1][1] + seg[1])
        elif not (seg[0] == "lit" and seg[1] == b""):
            out.append(seg)
    return out


def cstr_ne(a, b):
    n = max(len(a), len(b))
    z = claripy.BVV(0, 8)
    a = list(a) + [z] * (n - len(a))
    b = list(b) + [z] * (n - len(b))
    eq = claripy.true()
    for i in range(n - 1, -1, -1):
        eq = claripy.And(a[i] == b[i], claripy.Or(a[i] == 0, eq))
    return claripy.Not(eq)


def same_shape(x, y):
    if len(x) != len(y):
        return False
    for p, q in zip(x, y):
        if p[0] != q[0]:
            return False
        if p[0] == "lit" and p[1] != q[1]:
            return False
        if p[0] in ("int", "flt") and (p[1] != q[1] or p[3].size() != q[3].size()):
            return False
    return True


def compare_traces(sa, ta, sb, tb, solver):
    """Returns ("ne", expr|None) | ("struct", description) with solver extended by the
    constraints of a model under which the renderings differ | ("unresolved", description)."""
    na, nb = normalise(sa, ta), normalise(sb, tb)
    if same_shape(na, nb):
        ne = []
        for p, q in zip(na, nb):
            if p[0] in ("int", "flt"):
                ne.append(p[3] != q[3])
            elif p[0] == "chr":
                ne.append(p[1] != q[1])
            elif p[0] == "str":
                ne.append(cstr_ne(p[1], q[1]))
        return ("ne", claripy.Or(*ne) if ne else None)
    # different shapes: render under joint models
    va = [v for s in na for v in _vars(s)]
    vb = [v for s in nb for v in _vars(s)]
    allv = va + vb
    if not allv:
        return ("struct", "different literal output")
    seen = []
    for _ in range(3):
        extra = [claripy.Not(claripy.And(*[v == x for v, x in zip(allv, vals)])) for vals in seen]
        try:
            vals = solver.batch_eval(allv, 1, extra_constraints=extra)
        except Exception:
            break
        if not vals:
            break
        vals = vals[0]
        seen.append(vals)
        m = {id(v): x for v, x in zip(allv, vals)}
        ra = b"".join(_render_seg(s, lambda e: m[id(e)] if id(e) in m else 0) for s in na)
        rb = b"".join(_render_seg(s, lambda e: m[id(e)] if id(e) in m else 0) for s in nb)
        if ra != rb:
            solver.add([v == x for v, x in zip(allv, vals)])
            return ("struct", f"output differs: {ra[:60]!r} vs {rb[:60]!r}")
    return ("unresolved", "output shapes differ but sampled renderings agree")
