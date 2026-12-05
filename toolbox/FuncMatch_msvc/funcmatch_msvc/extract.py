"""
extract.py - analyst side: turn one stripped PE executable into a per-function feature record.

Reads:  the executable only. Function bounds, RTTI and virtual-slot names come from cd-toolbox
        (cdaddr/cdfunc) driven by the spike's claims_vslot.run_tool, imported unchanged.
Adds:   a capstone decode (detail mode, operand types, no text parsing) of every function's chunks:
        masked instruction tokens, direct calls, import calls, RIP-relative references classified by
        what they point at (string, vtable, import slot, code, other data), large immediates.
Writes: <cache>/<folder>.pkl  {meta, funcs, rtti, vnames, ...}

Nothing here is specific to one program: no names, strings, addresses or tables of the target.
Masking rules (what moves between builds and is therefore not hashed):
  - branch/call targets      -> L (inside the function), F (a function entry), X (anything else)
  - RIP-relative memory      -> [S] string, [V:<rtti class>+off] vtable, [I:<import>] import slot,
                                [C] code, [R] read-only data, [W] writable data, [?] elsewhere
  - immediates inside the image's address range -> A
  - other immediates are kept (they are part of what the code does); the matcher may coarsen them
"""
from __future__ import annotations

import collections
import hashlib
import pickle
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
from funcmatch_msvc.front import baseline as claims_vslot  # noqa: E402  (unchanged)

EXTRACT_VERSION = 5
MIN_STR = 4


def sha256_file(p):
    return claims_vslot.sha256_file(p)


def _printable(c):
    return 32 <= c < 127 or c in (9, 10, 13)


def read_string(img, rva, sec_role):
    """ASCII or UTF-16LE NUL-terminated printable text at rva, or None.
    Code often loads a string in 16-byte pieces (movups xmm, [str+16]); a reference into the middle of
    printable text is reported as the whole string plus '@<offset>' so pieces of one string share a key."""
    if sec_role not in ("rodata", "data"):
        return None
    s = _read_string_at(img, rva)
    if s is None:
        return None
    prev = img.read(rva - 64, 64) if rva >= 64 else None
    if prev and _printable(prev[-1]):
        k = 63
        while k >= 0 and _printable(prev[k]):
            k -= 1
        if k >= 0 and prev[k] == 0:
            start = rva - (63 - k)
            whole = _read_string_at(img, start)
            if whole is not None:
                return "%s@%d" % (whole, rva - start)
    return s


def _read_string_at(img, rva):
    b = img.read(rva, 256)
    if not b:
        return None
    # ascii
    n = 0
    while n < len(b) and (32 <= b[n] < 127 or b[n] in (9, 10, 13)):
        n += 1
    if n >= MIN_STR and n < len(b) and b[n] == 0:
        return b[:n].decode("ascii")
    # utf-16le
    n = 0
    while n + 1 < len(b) and b[n + 1] == 0 and (32 <= b[n] < 127 or b[n] in (9, 10, 13)):
        n += 2
    if n >= 2 * MIN_STR and n + 1 < len(b) and b[n] == 0 and b[n + 1] == 0:
        return "u:" + b[:n:2].decode("ascii")
    return None


def extract(exe, log=print):
    import capstone
    from capstone import x86
    t0 = time.time()
    exe = Path(exe)
    t = claims_vslot.run_tool(exe, claims_vslot.DEFAULT_CD_TOOLBOX)
    img = t["img"]
    base = img.base
    rows, parent = t["rows"], t["parent"]
    # ---- functions: exception-directory roots with their chained fragments, plus gap functions
    chunks_of = collections.defaultdict(list)
    for i, (b, e, u) in enumerate(rows):
        chunks_of[rows[parent[i]][0]].append((int(b), int(e)))
    kind_of = {}
    for r in chunks_of:
        kind_of[r] = "pdata"
    for s, e, kind, target in t["gap_funcs"]:
        s, e = int(s), int(e)
        if s not in chunks_of:
            chunks_of[s].append((s, e))
            kind_of[s] = "gap:" + kind
    entries = sorted(chunks_of)
    entry_set = set(entries)
    # chunk -> owner lookup for "inside this function"
    sections = [(s["rva"], s["rva"] + max(s["vsize"], s["rawsize"]), (s["role"] or "?").rstrip("0123456789"), s["flags"])
                for s in img.sections]

    def role(rva):
        for lo, hi, r, fl in sections:
            if lo <= rva < hi:
                return r
        return None
    lo_img, hi_img = base, base + img.size_of_image
    imports = claims_vslot.load_tool(claims_vslot.DEFAULT_CD_TOOLBOX)[1].read_imports(img)
    # ---- RTTI: vtable start -> class, slot membership
    vt_class = {}
    slots_of = collections.defaultdict(list)
    for c in t["rtti"]["classes"]:
        for v in c["vtables"]:
            vrva = int(v["rva"], 16)
            vt_class[vrva] = (c["mangled"], v["offset"])
            for k, m in enumerate(v.get("method_rvas", [])):
                slots_of[int(m, 16)].append((c["mangled"], v["offset"], k))
    str_cache = {}

    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    BR = {capstone.CS_GRP_JUMP, capstone.CS_GRP_CALL}
    funcs = {}
    n_insn_total = 0
    decode_stops = collections.Counter()
    for ent in entries:
        chs = sorted(chunks_of[ent])
        inside = lambda a: any(b <= a < e for b, e in chs)  # noqa: E731
        toks, mnems = [], []
        calls, icalls, crefs, strs, vts, imps, drefs, consts = [], [], [], [], [], [], [], []
        size = 0
        n = 0
        for b, e in chs:
            size += e - b
            raw = img.read(b, e - b) or b""
            limit = e
            last = b
            for ins in md.disasm(raw, base + b):
                r = ins.address - base
                if r >= limit:
                    break
                n += 1
                mn = ins.mnemonic
                mnems.append(mn)
                ops = []
                is_br = any(g in BR for g in ins.groups)
                for op in ins.operands:
                    if op.type == x86.X86_OP_REG:
                        ops.append(ins.reg_name(op.reg))
                    elif op.type == x86.X86_OP_IMM:
                        v = op.imm & 0xFFFFFFFFFFFFFFFF
                        if is_br:
                            tr = v - base
                            if inside(tr):
                                ops.append("L")
                            elif tr in entry_set:
                                ops.append("F")
                                if mn == "call":
                                    calls.append((len(toks), tr))
                                else:
                                    calls.append((len(toks), tr))  # tail jump: also an outgoing edge
                            else:
                                ops.append("X")
                        elif lo_img <= v < hi_img:
                            ops.append("A")
                            drefs.append((len(toks), v - base))
                        else:
                            ops.append(hex(op.imm))
                            if abs(op.imm) >= 0x1000:
                                consts.append(op.imm)
                    elif op.type == x86.X86_OP_MEM:
                        m = op.mem
                        if m.base == x86.X86_REG_RIP:
                            tr = r + ins.size + m.disp
                            rl = role(tr)
                            if tr in imports:
                                tag = "I:" + imports[tr]
                                (icalls if mn in ("call", "jmp") else imps).append((len(toks), imports[tr]))
                            elif tr in vt_class:
                                cl, off = vt_class[tr]
                                tag = "V:%s+%d" % (cl, off)
                                vts.append((len(toks), cl, off))
                            elif rl == "code":
                                tag = "C"
                                crefs.append((len(toks), tr))
                            else:
                                if tr not in str_cache:
                                    str_cache[tr] = read_string(img, tr, rl)
                                s = str_cache[tr]
                                if s is not None:
                                    tag = "S"
                                    strs.append((len(toks), s))
                                else:
                                    tag = "R" if rl == "rodata" else ("W" if rl == "data" else "?")
                                    drefs.append((len(toks), tr))
                            ops.append("[%s]" % tag)
                        else:
                            parts = []
                            if m.base:
                                parts.append(ins.reg_name(m.base))
                            if m.index:
                                parts.append("%s*%d" % (ins.reg_name(m.index), m.scale))
                                # jump table inside the range ends the code there (as cdfunc.decode_chunk)
                                if m.disp and r < m.disp < limit:
                                    limit = m.disp
                                    decode_stops["jump_table"] += 1
                            if m.disp:
                                if lo_img <= (m.disp & 0xFFFFFFFFFFFFFFFF) < hi_img or (0x1000 <= m.disp < img.size_of_image and m.index):
                                    parts.append("A")   # image-relative table base
                                else:
                                    parts.append(hex(m.disp))
                            ops.append("[%s]" % "+".join(parts))
                toks.append(mn + " " + ",".join(ops))
                last = r + ins.size
            if last < limit:
                decode_stops["short"] += 1
        n_insn_total += n
        funcs[ent] = {
            "entry": ent, "kind": kind_of[ent], "chunks": chs, "size": size, "n": n,
            "toks": toks, "calls": calls, "icalls": icalls, "crefs": crefs, "strs": strs, "vts": vts,
            "imps": imps, "drefs": drefs, "consts": consts, "slots": slots_of.get(ent, []),
        }
    # vslot names exactly as the baseline claims write them (class demangled when RTTI demangles it)
    meta = {"exe": str(exe), "sha256": sha256_file(exe), "folder": exe.parent.name, "extract_version": EXTRACT_VERSION,
            "functions": len(funcs), "instructions": n_insn_total, "decode_stops": dict(decode_stops),
            "kinds": dict(collections.Counter(f["kind"] for f in funcs.values())),
            "seconds": round(time.time() - t0, 1), "image_base": base, "tool_stats": t["stats"]}
    vnames = {}
    for name, e in t["vnames"].items():
        vnames.setdefault(int(e["rva"]), []).append((name, e))
    classes = [{"mangled": c["mangled"], "name": c["name"], "bases": c["bases"],
                "vtables": [{"rva": int(v["rva"], 16), "offset": v["offset"], "methods": [int(m, 16) for m in v.get("method_rvas", [])]}
                            for v in c["vtables"]]} for c in t["rtti"]["classes"]]
    log("%s: %d functions, %d instructions, %.0fs" % (exe.parent.name, len(funcs), n_insn_total, time.time() - t0))
    return {"meta": meta, "funcs": funcs, "classes": classes, "vnames": vnames}


def load_or_extract(exe, cache_dir, log=print):
    exe = Path(exe)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    sha = sha256_file(exe)
    p = cache_dir / ("%s_%s.pkl" % (exe.parent.name, sha[:12]))
    if p.exists():
        with open(p, "rb") as f:
            d = pickle.load(f)
        if d["meta"].get("extract_version") == EXTRACT_VERSION:
            return d
    d = extract(exe, log)
    with open(p, "wb") as f:
        pickle.dump(d, f, protocol=pickle.HIGHEST_PROTOCOL)
    return d


if __name__ == "__main__":
    d = load_or_extract(sys.argv[1], sys.argv[2])
    print(d["meta"])
