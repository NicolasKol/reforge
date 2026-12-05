"""
rename_equiv.py - part B, step 4: is the renamed build the same program as the original build?

Who calls it: a person, after both labs are built and the pilot's oracle ran in both.
    .venv\\Scripts\\python.exe rename_equiv.py --mapping <controls>/renamed/15.3/mapping_neutral.json
Reads:  <controls>/lab_orig|lab_renm/truth/15.3/P/{openttd.exe, build_receipt.json, truth/oracle_functions.json,
        truth/oracle_publics.json}, <controls>/lab_*/run/15.3/P/save/autosave/exit.sav
Writes: <controls>/renamed/15.3/equivalence_<mapping>.json

Checks, all mechanical:
  1. build and headless run of both (receipts), and the save file each run writes after 2000 ticks;
  2. PE structure: sections (name, virtual size, raw size), imports (dll -> names);
  3. function records: count, per-origin counts, size distribution;
  4. pairing: every record of the renamed build is mapped back by applying the inverse mapping to the
     identifier tokens of its undecorated name; pairs are formed by (normalised name, signature, order);
  5. per pair: raw bytes equal?  If not: the instruction streams are decoded (capstone) and compared with
     every relative branch, call and RIP-relative operand replaced by the symbol it reaches (function
     record or public symbol, normalised, plus offset).  Result per pair:
        BYTES_IDENTICAL, SAME_CODE_MODULO_LAYOUT (only addresses differ), REFERENCES_CHANGED_DATA (a
        referenced public symbol differs, e.g. a string literal whose text contains a renamed name, or an
        RTTI type name), CODE_DIFFERS (anything else; listed).
"""
from __future__ import annotations

import argparse
import bisect
import collections
import hashlib
import json
import os
import re
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def load(lab):
    t = CONTROLS / lab / "truth" / "15.3" / "P"
    o = json.loads((t / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    pubs = json.loads((t / "truth" / "oracle_publics.json").read_text(encoding="utf-8"))
    rec = json.loads((t / "build_receipt.json").read_text(encoding="utf-8"))
    return t, o, pubs, rec


class Image:
    def __init__(self, exe):
        import pefile
        self.pe = pefile.PE(str(exe), fast_load=False)
        self.sections = [(s.Name.rstrip(b"\0").decode(), s.VirtualAddress, s.Misc_VirtualSize, s.SizeOfRawData) for s in self.pe.sections]

    def data(self, rva, n):
        return self.pe.get_data(rva, n)

    def section_of(self, rva):
        for name, va, vs, _ in self.sections:
            if va <= rva < va + vs:
                return name
        return None

    def imports(self):
        out = {}
        for e in getattr(self.pe, "DIRECTORY_ENTRY_IMPORT", []):
            out[e.dll.decode().lower()] = sorted((i.name or b"#%d" % i.ordinal).decode() for i in e.imports)
        return out


def make_norm(inverse):
    def norm(s):
        return IDENT.sub(lambda m: inverse.get(m.group(0), m.group(0)), s or "")
    return norm


class Symbols:
    """Address -> (kind, normalised name, offset) from function records and public symbols."""
    def __init__(self, funcs, pubs, norm):
        items = []
        for f in funcs:
            for r in f["ranges"]:
                lo, hi = int(r["low"], 16), int(r["high"], 16)
                items.append((lo, hi, "F", norm(f["name"])))
        for p in pubs:
            if p.get("rva") is not None:
                items.append((p["rva"], p["rva"] + max(p.get("length") or 1, 1), "P", norm(p.get("undecorated_name") or p["name"])))
        items.sort()
        self.starts = [i[0] for i in items]
        self.items = items

    def at(self, addr):
        i = bisect.bisect_right(self.starts, addr) - 1
        best = None
        while i >= 0 and i >= len(self.starts) - 10**9:
            lo, hi, k, n = self.items[i]
            if lo <= addr < hi:
                if best is None or (k == "F" and best[0] != "F"):
                    best = (k, n, addr - lo)
            if addr - lo > 1 << 20:
                break
            i -= 1
            if best and best[0] == "F":
                break
        return best


def nearest(syms, img, addr):
    """Fallback for an address no symbol covers (jump tables, unnamed constants): the nearest symbol that
    starts at or before it in the same section, and the distance."""
    i = bisect.bisect_right(syms.starts, addr) - 1
    sec = img.section_of(addr)
    while i >= 0:
        lo, hi, k, n = syms.items[i]
        if img.section_of(lo) != sec:
            return None
        if k in ("F", "P"):
            return ("NEAR", k, n, addr - lo)
        i -= 1
    return None


def decode(md, img, rva, length, syms):
    code = img.data(rva, length)
    out = []
    for ins in md.disasm(code, rva):
        ops = ins.op_str
        tgt = None
        if ins.group(1) or ins.group(2) or ins.group(7):          # jump, call, relative branch
            if ops.startswith("0x"):
                tgt = int(ops, 16)
                ops = "<T>"
        if "rip" in ops:
            m = re.search(r"rip ([+-]) (0x[0-9a-f]+)", ops)
            if m:
                disp = int(m.group(2), 16) * (1 if m.group(1) == "+" else -1)
                tgt = ins.address + ins.size + disp
                ops = ops.replace(m.group(0), "rip <T>")
        ref = None
        if tgt is not None:
            if rva <= tgt < rva + length:
                ref = ("SELF", tgt - rva)
            else:
                s = syms.at(tgt)
                ref = s if s else ("SECTION", img.section_of(tgt))
        out.append((ins.mnemonic, ops, ref))
    return out, len(code)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--orig", default="lab_orig")
    ap.add_argument("--renm", default="lab_renm")
    ap.add_argument("--max-listed", type=int, default=60)
    a = ap.parse_args(argv)
    import capstone
    mapping = json.loads(Path(a.mapping).read_text(encoding="utf-8"))
    inverse = {v: k for k, v in mapping.items()}
    norm_r = make_norm(inverse)
    norm_o = lambda s: s or ""
    to, oo, po, ro = load(a.orig)
    tr, orr, pr, rr = load(a.renm)
    io, ir = Image(to / "openttd.exe"), Image(tr / "openttd.exe")
    res = {"mapping": a.mapping, "mapping_size": len(mapping)}
    res["builds"] = {lab: {"status": r["status"], "flags": r["flags"], "exe_sha256": r["artifacts"]["exe"]["sha256"],
                           "exe_bytes": r["artifacts"]["exe"]["size_bytes"], "smoke": r.get("smoke_run")} for lab, r in ((a.orig, ro), (a.renm, rr))}
    saves = {}
    for lab in (a.orig, a.renm):
        s = CONTROLS / lab / "run" / "15.3" / "P" / "save" / "autosave" / "exit.sav"
        saves[lab] = hashlib.sha256(s.read_bytes()).hexdigest() if s.is_file() else None
    res["exit_save_sha256"] = saves
    res["exit_save_identical"] = saves[a.orig] is not None and saves[a.orig] == saves[a.renm]
    sp = lambda lab: CONTROLS / lab / "run" / "15.3" / "P" / "save" / "autosave" / "exit.sav"
    res["exit_save_decompressed"] = save_diff(sp(a.orig), sp(a.renm)) if all(sp(l).is_file() for l in (a.orig, a.renm)) else None
    res["sections"] = {"orig": io.sections, "renm": ir.sections,
                       "same_names_and_order": [s[0] for s in io.sections] == [s[0] for s in ir.sections],
                       "text_size_equal": next(s[2] for s in io.sections if s[0] == ".text") == next(s[2] for s in ir.sections if s[0] == ".text")}
    res["imports_identical"] = io.imports() == ir.imports()
    fo, fr = oo["functions"], orr["functions"]
    org = lambda f: f.get("origin") or f.get("pdb", {}).get("origin") or "?"
    res["function_records"] = {"orig": len(fo), "renm": len(fr),
                               "by_origin_orig": dict(collections.Counter(org(f) for f in fo)),
                               "by_origin_renm": dict(collections.Counter(org(f) for f in fr)),
                               "total_bytes_orig": sum(int(r["high"], 16) - int(r["low"], 16) for f in fo for r in f["ranges"]),
                               "total_bytes_renm": sum(int(r["high"], 16) - int(r["low"], 16) for f in fr for r in f["ranges"])}
    so, sr = Symbols(fo, po, norm_o), Symbols(fr, pr, norm_r)

    def key(f, norm):
        u = f.get("pdb", {}).get("undecorated_name") or f["name"]
        return norm(u)
    go, gr = collections.defaultdict(list), collections.defaultdict(list)
    for f in fo:
        go[key(f, norm_o)].append(f)
    for f in fr:
        gr[key(f, norm_r)].append(f)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    verdicts = collections.Counter()
    by_origin = collections.defaultdict(collections.Counter)
    listed = collections.defaultdict(list)
    unpaired = {"orig_only": [], "renm_only": []}
    size_diff = 0
    for k in sorted(set(go) | set(gr)):
        A, B = sorted(go.get(k, []), key=lambda f: int(f["ranges"][0]["low"], 16)), sorted(gr.get(k, []), key=lambda f: int(f["ranges"][0]["low"], 16))
        if len(A) != len(B):
            unpaired["orig_only" if len(A) > len(B) else "renm_only"].append({"name": k, "orig": len(A), "renm": len(B)})
        for fa, fb in zip(A, B):
            la = sum(int(r["high"], 16) - int(r["low"], 16) for r in fa["ranges"])
            lb = sum(int(r["high"], 16) - int(r["low"], 16) for r in fb["ranges"])
            ra, rb = int(fa["ranges"][0]["low"], 16), int(fb["ranges"][0]["low"], 16)
            o = org(fa)
            if la != lb:
                v = "SIZE_DIFFERS"
                size_diff += 1
            elif io.data(ra, la) == ir.data(rb, lb):
                v = "BYTES_IDENTICAL"
            else:
                da, _ = decode(md, io, ra, la, so)
                db, _ = decode(md, ir, rb, lb, sr)
                if [(m, op) for m, op, _ in da] != [(m, op) for m, op, _ in db]:
                    v = "CODE_DIFFERS"
                else:
                    diffs = [(x[2], y[2]) for x, y in zip(da, db) if x[2] != y[2]]
                    if not diffs:
                        v = "SAME_CODE_MODULO_LAYOUT"
                    else:
                        v = "REFERENCES_CHANGED_DATA" if all(p[0] and p[1] and p[0][0] == "P" and p[1][0] == "P" for p in diffs) else "REFERENCE_TARGET_DIFFERS"
                        if len(listed[v]) < a.max_listed:
                            listed[v].append({"function": k, "origin": o, "first_differences": [[str(p[0]), str(p[1])] for p in diffs[:3]]})
            if v in ("CODE_DIFFERS", "SIZE_DIFFERS") and len(listed[v]) < a.max_listed:
                listed[v].append({"function": k, "origin": o, "bytes": [la, lb]})
            verdicts[v] += 1
            by_origin[o][v] += 1
    res["pairs"] = dict(verdicts)
    res["pairs_by_origin"] = {k: dict(v) for k, v in by_origin.items()}
    res["unpaired"] = {k: v[:a.max_listed] for k, v in unpaired.items()}
    res["unpaired_counts"] = {k: len(v) for k, v in unpaired.items()}
    res["examples"] = dict(listed)
    res["leak_scan"] = {"orig": leak_scan(to / "openttd.exe", mapping), "renm": leak_scan(tr / "openttd.exe", mapping)}
    out = CONTROLS / "renamed" / "15.3" / ("equivalence_%s.json" % Path(a.mapping).stem)
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("exit save (decompressed):", res["exit_save_decompressed"] and res["exit_save_decompressed"]["verdict"],
          res["exit_save_decompressed"] and len(res["exit_save_decompressed"]["ranges"]))
    print(json.dumps({k: res[k] for k in ("exit_save_identical", "imports_identical", "function_records", "pairs", "unpaired_counts")}, indent=1))
    print("leak scan:", {k: {kk: vv for kk, vv in v.items() if kk in ("old_spellings_found", "old_spelling_occurrences", "source_file_paths")} for k, v in res["leak_scan"].items()})
    print("sections same:", res["sections"]["same_names_and_order"], "text size equal:", res["sections"]["text_size_equal"])


def save_payload(path):
    """OpenTTD save: 4-byte format tag, 2-byte version, 2 bytes, then the compressed chunk stream."""
    import lzma
    import struct
    import zlib
    b = Path(path).read_bytes()
    tag, ver = b[:4], struct.unpack(">H", b[4:6])[0]
    body = b[8:]
    data = lzma.decompress(body) if tag == b"OTTX" else zlib.decompress(body) if tag == b"OTTZ" else body
    return tag.decode(), ver, data


def save_diff(pa, pb):
    """Decompress both saves and list the byte ranges that differ.  A range that is exactly one 32-digit
    hexadecimal token in both files is classed as a random identifier (the game's unique id)."""
    ta, va, a = save_payload(pa)
    tb, vb, b = save_payload(pb)
    out = {"format": [ta, va, tb, vb], "payload_bytes": [len(a), len(b)], "ranges": []}
    if len(a) != len(b):
        out["verdict"] = "LENGTH_DIFFERS"
        return out
    i, n = 0, len(a)
    while i < n:
        if a[i] != b[i]:
            j = i
            while j < n and a[j] != b[j]:
                j += 1
            lo, hi = i, j
            while lo > 0 and chr(a[lo - 1]) in "0123456789ABCDEFabcdef":
                lo -= 1
            while hi < n and chr(a[hi]) in "0123456789ABCDEFabcdef":
                hi += 1
            tok_a, tok_b = a[lo:hi], b[lo:hi]
            is_id = hi - lo == 32 and all(chr(c) in "0123456789ABCDEFabcdef" for c in tok_a + tok_b)
            out["ranges"].append({"offset": i, "length": j - i, "random_hex_id": is_id,
                                  "a": tok_a.decode("ascii", "replace") if is_id else a[i:j][:40].hex(),
                                  "b": tok_b.decode("ascii", "replace") if is_id else b[i:j][:40].hex()})
            i = max(j, hi)
        else:
            i += 1
    out["verdict"] = ("IDENTICAL" if not out["ranges"] else
                      "IDENTICAL_EXCEPT_RANDOM_ID" if all(r["random_hex_id"] for r in out["ranges"]) else "DIFFERS")
    return out


def leak_scan(exe, mapping, min_len=6):
    """Printable strings (ASCII, >= 5 chars) in the non-code sections of an executable; which of them still
    contain an OLD spelling from the mapping as a whole identifier, and which name an OpenTTD source file."""
    import pefile
    pe = pefile.PE(str(exe), fast_load=True)
    strings = []
    for s in pe.sections:
        name = s.Name.rstrip(b"\0").decode()
        if name in (".text",):
            continue
        for m in re.finditer(rb"[\x20-\x7e]{5,}", s.get_data()):
            strings.append((name, m.group(0).decode("ascii")))
    # only spellings that cannot be ordinary English words: an inner capital letter, an underscore or a digit
    olds = {k for k in mapping if len(k) >= min_len and (re.search(r"[a-z][A-Z]|_|\d", k))}
    leaked = collections.Counter()
    examples = {}
    src_paths = []
    for sec, st in strings:
        for tok in IDENT.findall(st):
            if tok in olds:
                leaked[tok] += 1
                examples.setdefault(tok, st[:120])
        low = st.lower().replace("/", "\\")
        if "\\src\\" in low and (low.endswith(".cpp") or low.endswith(".h") or low.endswith(".hpp")):
            src_paths.append(st)
    return {"strings_scanned": len(strings), "old_spellings_found": len(leaked), "old_spelling_occurrences": sum(leaked.values()),
            "examples": dict(list(examples.items())[:40]), "source_file_paths": len(src_paths), "source_file_path_examples": src_paths[:10]}


if __name__ == "__main__":
    main()
