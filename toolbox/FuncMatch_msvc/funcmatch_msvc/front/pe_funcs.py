"""Function bounds from the exception directory and the code it does not list; virtual-slot names.

Copied verbatim from addrlib/cdfunc.py of the author's cd-toolbox (the file with sha256
bf297b24286b1dee49e3123adcf792b75395aab34ba57112bc2ffb1840ada877, the one pinned by the tool_loop-v2 freeze).
Only the functions the matcher's front end calls are here, with the module-level names they need; every
statement is unchanged.  tests/test_front_port.py compares them with the source file when it is available.
"""
import bisect
import collections
import re
import struct
MAX_FOLD = 3
RIP = re.compile(r"\[rip ([+-]) (0x[0-9a-f]+|\d+)\]")
TABLE = re.compile(r"\[\w+ \+ \w+(\*4)? \+ (0x[0-9a-f]{4,})\]")
ENDS = ("ret", "jmp", "int3", "retf", "iretq", "ud2")


def exception_rows(img):
    """Rows (begin, end, unwind) of the exception directory, sorted by begin."""
    import numpy as np
    d = img.pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    raw = img.read(d.VirtualAddress, d.Size) or b""
    a = np.frombuffer(raw[:len(raw) // 12 * 12], dtype="<u4").reshape(-1, 3)
    a = a[a[:, 0] != 0]
    return a[np.argsort(a[:, 0], kind="stable")]


def chain_parents(rows, read):
    """Index of the owning row for every row. A row whose unwind info has the CHAININFO flag (4) is a
    further piece of the function named in the RUNTIME_FUNCTION that follows its unwind codes."""
    begins = {b: i for i, (b, e, u) in enumerate(rows)}
    parent = list(range(len(rows)))
    unresolved = 0
    for i, (b, e, u) in enumerate(rows):
        h = read(u, 4)
        if not h or len(h) < 4:
            unresolved += 1
            continue
        if (h[0] >> 3) & 4:
            r = read(u + 4 + ((h[2] + 1) & ~1) * 2, 12)
            j = begins.get(struct.unpack("<I", r[:4])[0]) if r and len(r) >= 4 else None
            if j is None:
                unresolved += 1
            else:
                parent[i] = j
    for i in range(len(parent)):
        j = parent[i]
        while parent[j] != j:
            j = parent[j]
        parent[i] = j
    return parent, unresolved


def new_md():
    import capstone
    return capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)


def decode_chunk(md, img, b, e, refs, calls, jmps, tables, exec_lo=0, exec_hi=1 << 62):
    """Linear decode of one range that is known to start at an instruction. Appends
    (site, target, kind) to refs for every RIP-relative operand (kind 0 = lea, 1 = other),
    (site, target) to calls and to jmps (unconditional, direct). A jump table inside the range
    (`[reg + reg*4 + table]`) ends the code there. Returns (rva after the last instruction, first
    instruction as (mnemonic, operands), table start or None)."""
    raw = img.read(b, e - b) or b""
    base = img.base
    pos, first, limit = b, None, e
    for a, sz, mn, op in md.disasm_lite(raw, base + b):
        r = a - base
        if r >= limit:
            break
        if first is None:
            first = (mn, op)
        if "rip" in op:
            m = RIP.search(op)
            if m:
                d = int(m.group(2), 0)
                refs.append((r, r + sz + (d if m.group(1) == "+" else -d), 0 if mn == "lea" else 1))
        elif mn == "call":
            if op.startswith("0x"):
                calls.append((r, int(op, 16) - base))
        elif mn == "jmp":
            if op.startswith("0x"):
                jmps.append((r, int(op, 16) - base))
        elif "+ 0x" in op:
            m = TABLE.search(op)
            if m and (m.group(1) or "byte ptr" in op):
                v = int(m.group(2), 16)
                if exec_lo <= v < exec_hi:
                    tables.append(v)
                if r < v < limit:
                    limit = v
        pos = r + sz
    if limit < e:
        return e, first, limit
    return pos, first, None


def walk_gap(md, img, gs, ge, known, is_protector, refs, calls, jmps):
    """Code between two exception-directory ranges: leaf functions, thunks, exception funclets, and the
    remains of functions the protector moved away (a jump into the protector followed by junk).
    A function ends at a return or jump that no earlier conditional branch jumps over. Kinds: leaf,
    thunk, protector-thunk, import-thunk, lea-jmp (two instructions, the form of a cleanup stub), undecoded. After a jump
    into the protector the walk resumes at the next address in `known` (sorted entry points), because
    the bytes in between are not code. Returns [(start, end, kind, target)], junk bytes skipped."""
    raw = img.read(gs, ge - gs) or b""
    base = img.base
    out, junk, pos, n = [], 0, 0, len(raw)
    while pos < n:
        if raw[pos] == 0xCC:
            pos += 1
            continue
        start = gs + pos
        end, first, maxbr, closed, progress, count, last = start, None, start, False, True, 0, None
        while progress and not closed and end < ge:       # decode in windows: a gap can be megabytes long
            progress = False
            for a, sz, mn, op in md.disasm_lite(raw[end - gs:end - gs + 2048], base + end):
                r = a - base
                progress = True
                count += 1
                last = mn
                if first is None:
                    first = (mn, op)
                if "rip" in op:
                    m = RIP.search(op)
                    if m:
                        d = int(m.group(2), 0)
                        refs.append((r, r + sz + (d if m.group(1) == "+" else -d), 0 if mn == "lea" else 1))
                elif mn == "call":
                    if op.startswith("0x"):
                        calls.append((r, int(op, 16) - base))
                elif mn == "jmp":
                    if op.startswith("0x"):
                        jmps.append((r, int(op, 16) - base))
                elif mn[0] == "j" and op.startswith("0x"):
                    t = int(op, 16) - base
                    if r < t < ge:
                        maxbr = max(maxbr, t)
                end = r + sz
                if mn in ENDS and end > maxbr:
                    closed = True
                    break
        kind, target = "leaf", None
        if first and first[0] == "jmp" and first[1].startswith("0x"):
            target = int(first[1], 16) - base
            kind = "protector-thunk" if is_protector(target) else "thunk"
        elif first and first[0] == "jmp" and "rip" in first[1]:
            kind = "import-thunk"
        elif not closed:
            kind = "undecoded"
        elif count == 2 and first[0] == "lea" and last == "jmp":
            kind = "lea-jmp"                   # the form of an exception cleanup stub
        if end == start:                       # not a single instruction decoded
            end = start + 1
        out.append((start, end, kind, target))
        if kind == "protector-thunk" or not closed:
            i = bisect.bisect_right(known, max(end - 1, start))
            nxt = known[i] if i < len(known) and known[i] < ge else ge
            junk += sum(1 for c in raw[end - gs:nxt - gs] if c != 0xCC)
            pos = nxt - gs
        else:
            pos = end - gs
    return out, junk


def head(md, img, rva, n=4):
    """The first instructions of a function, as [(mnemonic, operands)]."""
    out = []
    for a, sz, mn, op in md.disasm_lite(img.read(rva, 16 * n) or b"", img.base + rva):
        out.append((mn, op))
        if mn in ENDS or len(out) >= n:
            break
    return out


def classify_body(insns, base, is_protector):
    """('import', None) for `jmp [rip+x]`, ('protector-thunk'|'thunk', target) for a leading direct jump,
    ('return', None) for at most three instructions without a memory operand ending in ret, else ('code', None)."""
    if not insns:
        return "code", None
    mn, op = insns[0]
    if mn == "jmp" and "rip" in op:
        return "import", None
    if mn == "jmp" and op.startswith("0x"):
        t = int(op, 16) - base
        return ("protector-thunk" if is_protector(t) else "thunk"), t
    if len(insns) <= 3 and insns[-1][0] == "ret" and not any("[" in o for _, o in insns):
        return "return", None
    return "code", None


def introducers(holders, bases):
    """Of the classes that hold a function in a vtable, those none of whose base classes holds it too."""
    return [c for c in holders if bases[c].isdisjoint(holders)]


def common_ancestor(holders, bases):
    """The most derived class that is a base of every holder, or None (also None when two tie)."""
    common = None
    for c in holders:
        common = set(bases[c]) if common is None else common & bases[c]
        if not common:
            return None
    best = sorted(common, key=lambda a: -len(bases[a]))
    if len(best) > 1 and len(bases[best[0]]) == len(bases[best[1]]):
        return None
    return best[0]


def name_vslots(classes, body_of, lea_targets=()):
    """classes: cdaddr rtti classes with method_rvas. body_of(rva) -> (kind, target) from classify_body,
    with kind 'purecall' for the pure-call stub. Returns (names, stubs, stats):
      names: {name: {"rva", "inh", "slots", "fold"?}} ; stubs: {kind: [functions, slots]}."""
    idx = {c["mangled"]: i for i, c in enumerate(classes)}
    bases = [frozenset(idx[b] for b in c["bases"] if b in idx) for c in classes]
    lea_targets = set(lea_targets)
    occ = collections.defaultdict(list)          # function -> [(class, offset, slot, slots in that vtable)]
    stats = collections.Counter()
    for ci, c in enumerate(classes):
        for v in c["vtables"]:
            methods = [int(m, 16) for m in v.get("method_rvas", [])]
            vt = int(v["rva"], 16)
            for si in range(1, len(methods)):     # a slot that code addresses as a vtable start is a neighbour
                if vt + 8 * si in lea_targets:
                    stats["vtables cut at a second vtable start"] += 1
                    methods = methods[:si]
                    break
            stats["vtables"] += 1
            stats["slots"] += len(methods)
            for si, m in enumerate(methods):
                occ[m].append((ci, v["offset"], si, len(methods)))
    stats["distinct slot functions"] = len(occ)
    names, stubs, clash, pending = {}, collections.defaultdict(lambda: [0, 0]), set(), []
    for f, lst in occ.items():
        kind, _ = body_of(f)
        holders = frozenset(ci for ci, _, _, _ in lst)
        if kind in ("purecall", "import"):
            stubs["pure-call" if kind == "purecall" else "import thunk"][0] += 1
            stubs["pure-call" if kind == "purecall" else "import thunk"][1] += len(lst)
            continue
        intro = introducers(holders, bases)
        if len(intro) > 1 and (kind != "code" or len(intro) > MAX_FOLD):
            anc = common_ancestor(intro, bases)
            slots = set(s for _, _, s, _ in lst)
            if anc is not None and len(slots) == 1:
                pending.append((anc, next(iter(slots)), f, len(holders), len(intro)))
                continue
            label = {"return": "shared constant return", "protector-thunk": "shared thunk into the protector",
                     "thunk": "shared thunk", "code": "identical code shared by more than %d unrelated classes" % MAX_FOLD}[kind]
            stubs[label][0] += 1
            stubs[label][1] += len(lst)
            continue
        for ci in intro:
            off, si, n = min((o, s, n) for c, o, s, n in lst if c == ci)
            nm = "%s::vslot_%d" % (classes[ci]["name"], si) + ("@0x%X" % off if off else "")
            if nm in names:
                clash.add(nm)
                continue
            e = {"rva": f, "inh": len(holders) - len(intro), "slots": n}
            if len(intro) > 1:
                e["fold"] = len(intro)
            names[nm] = e
    for nm in clash:
        del names[nm]
    # a function held only by classes that share an ancestor without a vtable of its own is that ancestor's
    seen = collections.Counter("%s::vslot_%d" % (classes[a]["name"], si) for a, si, _, _, _ in pending)
    for a, si, f, nh, ni in pending:
        nm = "%s::vslot_%d" % (classes[a]["name"], si)
        if seen[nm] > 1 or nm in names or nm in clash:
            clash.add(nm)
            stubs["shared inside one hierarchy, slot name not unique"][0] += 1
            stubs["shared inside one hierarchy, slot name not unique"][1] += nh
            continue
        names[nm] = {"rva": f, "inh": nh, "slots": 0, "anc": ni}
    stats["named after a common ancestor"] = sum(1 for e in names.values() if "anc" in e)
    stats["ambiguous names dropped"] = len(clash)
    return names, {k: v for k, v in stubs.items()}, dict(stats)


def read_exports(img):
    """[(name, rva)] from the export directory."""
    d = img.pe.OPTIONAL_HEADER.DATA_DIRECTORY[0]
    hdr = img.read(d.VirtualAddress, 40) if d.Size else None
    if not hdr or len(hdr) < 40:
        return []
    nfun, nnames, afun, anames, aord = struct.unpack("<IIIII", hdr[20:40])
    funs = struct.unpack("<%dI" % nfun, img.read(afun, 4 * nfun))
    nms = struct.unpack("<%dI" % nnames, img.read(anames, 4 * nnames))
    ords = struct.unpack("<%dH" % nnames, img.read(aord, 2 * nnames))
    out = []
    for n, o in zip(nms, ords):
        name = img.cstr(n, 400)
        if name and o < nfun:
            out.append((name, funs[o]))
    return out


def read_imports(img):
    """{rva of an import address table slot: imported name}."""
    import pefile
    out = {}
    try:
        img.pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        for entry in getattr(img.pe, "DIRECTORY_ENTRY_IMPORT", []):
            for imp in entry.imports:
                if imp.name:
                    out[imp.address - img.base] = imp.name.decode("latin1")
    except Exception:
        pass
    return out
