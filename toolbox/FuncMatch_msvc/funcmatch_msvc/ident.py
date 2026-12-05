"""
ident.py - name-like identifiers for functions without a virtual slot (goal two of the tool loop).

Every route gives a function a key computed from one binary alone. A key is emitted only when exactly
one function in that binary carries it. A key is "stable" when the same key points at the same source
function in another build; that is what the pair grade measures. Routes:

  vslot   <class>::vslot_<k>                       the baseline (cd-toolbox name_vslots), the root of the others
  str     only function that references string s  key "str:<s>"
  strtab  code pointer stored next to a pointer to string s in a data table (registration tables)
          key "tab:<s>@<delta>" where delta is the distance from the string pointer to the code pointer
  vtst    function outside every vtable that stores a set of vtable addresses (constructors, destructors)
          key "vtst:<sorted set of class+offset>|<order of the stores>"
  callee  i-th distinct direct callee of a function that already has a key   key "<key>>c<i>"
  only    only callee of a keyed function / only caller of a keyed function  key "<key>>c!" / "<key><r!"
  imp     only function whose set of imported functions is S              key "imp:<sorted S>"
Derived keys (callee/only) are built from any key, up to max_depth steps from a root key.

Plain-name route (gradable with the existing name kind):
  ctor/dtor  a vtst function whose stores end with its own class's vtable at offset 0 is named
             <Class>::<Class> (constructor) when that store follows the base vtable stores, and
             <Class>::~<Class> (destructor) when the own vtable is stored first and base vtables after.
             Class names come from the RTTI type descriptor, demangled by demangle_class below
             (templates as Name<...>, which the grader's loose rule compares without arguments).
Nothing in here names the target program.
"""
from __future__ import annotations

import collections
import struct

from funcmatch_msvc import msvc_demangle

DEFAULTS = {"max_depth": 6, "routes": ["vslot", "str", "strtab", "vtst", "imp", "callee", "only", "cref", "tab"],
            "hash_min_n": 6, "tab_max": 512}


# ------------------------------------------------------------------ MSVC RTTI type-name demangling (classes only)
def demangle_class(m):
    """(full, loose) or (None, None) when msvc_demangle does not cover the name (counted by callers)."""
    try:
        return msvc_demangle.demangle_class(m)
    except Exception:
        return None, None


# ------------------------------------------------------------------ keys
def compute_keys(d, params=None):
    p = dict(DEFAULTS, **(params or {}))
    F = d["funcs"]
    entries = sorted(F)
    cands = collections.defaultdict(list)          # key -> [entry]
    route_of = {}

    def offer(key, e, route):
        cands[key].append(e)
        route_of[key] = route

    in_slot = {e for e, f in F.items() if f["slots"]}
    if "vslot" in p["routes"]:
        for rva, lst in d["vnames"].items():
            for name, _ in lst:
                offer("vslot:" + name, rva, "vslot")
    if "str" in p["routes"]:
        users = collections.defaultdict(set)
        for e, f in F.items():
            for _, s in f["strs"]:
                users[s].add(e)
        for s, us in users.items():
            if len(us) == 1:
                offer("str:" + s, next(iter(us)), "str")
    if "strtab" in p["routes"]:
        for key, e in string_tables(d):
            offer(key, e, "strtab")
    if "vtst" in p["routes"]:
        for e, f in F.items():
            if e in in_slot or not f["vts"]:
                continue
            order = []
            for _, c, o in f["vts"]:
                if (c, o) not in order:
                    order.append((c, o))
            offer("vtst:" + "|".join("%s+%d" % x for x in order), e, "vtst")
    if "hash" in p["routes"]:
        import hashlib
        for e, f in F.items():
            if f["n"] >= p["hash_min_n"]:
                h = hashlib.blake2b(chr(10).join(f["toks"]).encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()
                offer("hash:" + h, e, "hash")
    if "imp" in p["routes"]:
        for e, f in F.items():
            s = sorted(set(n for _, n in f["icalls"] + f["imps"]))
            if s:
                offer("imp:" + ",".join(s), e, "imp")
    keys = {}                                     # entry -> list of (key, route, depth)
    used = {}
    for k, es in cands.items():
        if len(set(es)) == 1:
            keys.setdefault(es[0], []).append((k, route_of[k], 0))
            used[k] = es[0]
    # derived keys from call graph
    callees = {}
    callers = collections.defaultdict(list)
    for e, f in F.items():
        seen, lst = set(), []
        for _, t in f["calls"]:
            if t != e and t not in seen:
                seen.add(t)
                lst.append(t)
        callees[e] = lst
        for t in lst:
            callers[t].append(e)
    tables = code_pointer_tables(d, p["tab_max"]) if "tab" in p["routes"] else {}
    frontier = {e: list(v) for e, v in keys.items()}
    for depth in range(1, p["max_depth"] + 1):
        dcands = collections.defaultdict(list)
        droute = {}
        for e, kl in frontier.items():
            if e not in F: continue   # tool_loop-v2: a keyed address that is not a function start is not expanded
            # only the shortest key of each function seeds (keeps key strings bounded)
            k0 = min(kl, key=lambda x: (x[2], len(x[0])))
            cl = callees.get(e, [])
            if "callee" in p["routes"]:
                for i, t in enumerate(cl):
                    kk = k0[0] + ">c%d/%d" % (i, len(cl))      # the parent's callee count guards against shifted positions
                    dcands[kk].append(t)
                    droute[kk] = "callee"
            if "cref" in p["routes"]:
                seenc = []
                for _, tr in F[e]["crefs"]:
                    if tr in F and tr not in seenc:
                        seenc.append(tr)
                for i, tr in enumerate(seenc):
                    dcands[k0[0] + ">p%d" % i].append(tr)
                    droute[k0[0] + ">p%d" % i] = "cref"
            if "tab" in p["routes"]:
                seend = []
                for _, r in F[e]["drefs"]:
                    if r not in seend:
                        seend.append(r)
                for i, r in enumerate(seend):
                    for j, tr in enumerate(tables.get(r, ())):
                        dcands[k0[0] + ">t%d[%d]" % (i, j)].append(tr)
                        droute[k0[0] + ">t%d[%d]" % (i, j)] = "tab"
            if "only" in p["routes"]:
                if len(cl) == 1:
                    dcands[k0[0] + ">c!"].append(cl[0])
                    droute[k0[0] + ">c!"] = "only"
                cr = callers.get(e, [])
                if len(cr) == 1:
                    dcands[k0[0] + "<r!"].append(cr[0])
                    droute[k0[0] + "<r!"] = "only"
        new = {}
        for k, es in dcands.items():
            if len(set(es)) == 1 and k not in used:
                e = es[0]
                used[k] = e
                keys.setdefault(e, []).append((k, droute[k], depth))
                if not any(x[2] < depth for x in keys[e]):
                    new.setdefault(e, []).append((k, droute[k], depth))
        frontier = new
        if not frontier:
            break
    return keys


def _image(d):
    import pefile
    with open(d["meta"]["exe"], "rb") as f:
        data = f.read()
    pe = pefile.PE(data=data, fast_load=True)
    secs = [(s.VirtualAddress, s.Misc_VirtualSize, s.PointerToRawData, s.SizeOfRawData, s.Characteristics) for s in pe.sections]
    return data, secs


def code_pointer_tables(d, tab_max=512):
    """{data rva: [function entries]} for every data address some function references whose 8-byte
    words, from that address on, are entries of located functions (at least two in a row). Vtables are
    included only when they were not recognised as vtables by RTTI (those are the vslot route)."""
    base = d["meta"]["image_base"]
    data, secs = _image(d)
    entries = set(d["funcs"])
    refd = set()
    for f in d["funcs"].values():
        for _, r in f["drefs"]:
            refd.add(r)
    out = {}
    for r in refd:
        for va, vs, raw, rs, ch in secs:
            if va <= r < va + rs and not ch & 0x20000000:
                o = raw + r - va
                lst = []
                while o + 8 <= raw + rs and len(lst) < tab_max:
                    x = struct.unpack_from("<Q", data, o)[0] - base
                    if x not in entries:
                        break
                    lst.append(x)
                    o += 8
                if len(lst) >= 2:
                    out[r] = lst
                break
    return out


def string_tables(d):
    """Code pointers in data stored next to pointers to strings: (key, entry)."""
    img_base = d["meta"]["image_base"]
    exe = d["meta"]["exe"]
    import pefile
    with open(exe, "rb") as f:
        data = f.read()
    pe = pefile.PE(data=data, fast_load=True)
    entries = set(d["funcs"])
    secs = [(s.VirtualAddress, s.Misc_VirtualSize, s.PointerToRawData, s.SizeOfRawData, s.Characteristics) for s in pe.sections]

    def read(rva, n):
        for va, vs, raw, rs, ch in secs:
            if va <= rva < va + rs:
                o = raw + rva - va
                return data[o:o + n]
        return None

    def cstr(rva):
        b = read(rva, 128)
        if not b:
            return None
        n = 0
        while n < len(b) and 32 <= b[n] < 127:
            n += 1
        return b[:n].decode("ascii") if n >= 3 and n < len(b) and b[n] == 0 else None
    # words inside RTTI vtables (and the locator word before each) are vtable slots, not table entries
    in_vt = set()
    for c in d["classes"]:
        for v in c["vtables"]:
            for k in range(-1, len(v["methods"])):
                in_vt.add(v["rva"] + 8 * k)
    out = collections.defaultdict(list)
    for va, vs, raw, rs, ch in secs:
        if ch & 0x20000000 or rs < 16:       # executable
            continue
        q = struct.unpack_from("<%dQ" % (rs // 8), data, raw)
        for i, x in enumerate(q):
            r = x - img_base
            if r in entries and (va + 8 * i) not in in_vt:
                # only an unambiguous association: exactly one string pointer within three words
                found = []
                for delta in (-3, -2, -1, 1, 2, 3):
                    j = i + delta
                    if 0 <= j < len(q):
                        s = cstr(q[j] - img_base) if img_base <= q[j] < img_base + (1 << 32) else None
                        if s:
                            found.append((delta, s))
                if len(found) == 1:
                    delta, s = found[0]
                    out["tab:%s@%d" % (s, -delta)].append(r)
    return [(k, v[0]) for k, v in out.items() if len(set(v)) == 1]


# ------------------------------------------------------------------ plain names: constructors / destructors
VOLATILE = {"rax", "rcx", "rdx", "r8", "r9", "r10", "r11"}
ARG_THIS = "rcx"            # Microsoft x64 calling convention: `this` arrives in rcx


def _ops(tok):
    mn, _, rest = tok.partition(" ")
    return mn, rest.split(",") if rest else []


def vtable_stores(f):
    """Vtable addresses stored into the object `this` points to, in instruction order:
    [(class, vtable offset, field offset)]. `this` is followed through register moves from rcx; a call
    clobbers the volatile registers. Stores into objects that did not arrive in rcx (an object the
    function allocates and constructs inline, a member, a global) are not counted."""
    toks = f["toks"]
    vt_at = {i: (c, o) for i, c, o in f["vts"]}
    this = {ARG_THIS}
    vreg = {}
    out = []
    for i, t in enumerate(toks):
        mn, ops = _ops(t)
        if i in vt_at and mn == "lea" and ops:
            vreg[ops[0]] = vt_at[i]
            continue
        if mn == "mov" and len(ops) == 2:
            dst, src = ops
            if dst.startswith("["):
                inner = dst[1:-1].split("+")
                if inner[0] in this and src in vreg and (len(inner) == 1 or inner[1].startswith("0x")) and                         (len(inner) <= 2):
                    fo = int(inner[1], 16) if len(inner) == 2 else 0
                    c, o = vreg[src]
                    out.append((c, o, fo))
                continue
            if src in this:
                this.add(dst)
            else:
                this.discard(dst)
            vreg.pop(dst, None)
            continue
        if mn == "call":
            this -= VOLATILE
            for r in list(vreg):
                if r in VOLATILE:
                    del vreg[r]
            continue
        if ops and not ops[0].startswith("["):
            this.discard(ops[0])
            vreg.pop(ops[0], None)
    return out


def returns_this(f):
    """The last return is preceded by `mov rax, <register holding this>` (MSVC constructors return this)."""
    toks = f["toks"]
    this = {ARG_THIS}
    last_rax_this = False
    for t in toks:
        mn, ops = _ops(t)
        if mn == "mov" and len(ops) == 2 and not ops[0].startswith("["):
            if ops[1] in this:
                this.add(ops[0])
            else:
                this.discard(ops[0])
            if ops[0] == "rax":
                last_rax_this = ops[1] in this
        elif mn == "call":
            this -= VOLATILE
            last_rax_this = False
        elif mn == "ret":
            pass
        elif ops and ops[0] == "rax" and mn not in ("test", "cmp"):
            last_rax_this = False
    return last_rax_this


def ctor_dtor_names(d, params=None):
    """[(entry, name, evidence)] for functions outside every vtable that store vtables into `this`."""
    F = d["funcs"]
    bases = {c["mangled"]: c["bases"] for c in d["classes"]}
    callers = collections.defaultdict(set)
    for e, f in F.items():
        for _, t in f["calls"]:
            callers[t].add(e)
    out = []
    for e, f in F.items():
        if f["slots"] or not f["vts"]:
            continue
        st = vtable_stores(f)
        seq = []
        for c, o, fo in st:
            if fo == 0 and o == 0 and (not seq or seq[-1] != c):
                seq.append(c)
        if not seq:
            continue
        first, last = seq[0], seq[-1]
        rt = returns_this(f)
        if len(set(seq)) == 1:
            cls, how = first, "single"
            kind = "ctor" if rt else "dtor"
            if kind == "dtor":
                # the compiler drops a vtable store that is dead, so a derived destructor may store only its
                # base's vtable: prefer the class whose vtable slot function calls this one
                dcls = set()
                for caller in callers.get(e, ()):
                    for c2, o2, k2 in F[caller]["slots"]:
                        if o2 == 0:
                            dcls.add(c2)
                dcls = {c2 for c2 in dcls if c2 == first or first in bases.get(c2, [])}
                if len(dcls) == 1:
                    c2 = next(iter(dcls))
                    how = "deleter-same" if c2 == first else "deleter-derived"
                    cls = c2
                elif len(dcls) > 1:
                    how = "deleter-ambiguous"
        elif first in bases.get(last, []):
            cls, how, kind = last, "order", "ctor"      # base stored first, own class last
        elif last in bases.get(first, []):
            cls, how, kind = first, "order", "dtor"     # own class first, base last
        else:
            continue
        full, loose = demangle_class(cls)
        if not loose:
            continue
        short = loose.split("::")[-1]
        name = "%s::%s%s" % (full, "~" if kind == "dtor" else "", short)
        out.append((e, name, {"kind": kind, "how": how, "returns_this": rt, "stores": len(st),
                              "classes_stored": len(set(seq))}))
    return out
