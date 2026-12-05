"""Analyst-side map of the executable's writable data, from the stripped executable alone.

Sources (no symbols, no PDB, no source):
  - PE section table: which sections are writable (.data with its zero-filled tail, etc.)
  - exception directory (.pdata): function ranges, which are decoded with capstone
  - RIP-relative memory operands into a writable section: a "cell start" (a variable the code
    addresses directly), with the access size and whether the instruction writes it
  - base relocations: 8-byte absolute pointers stored in the image that point into a
    writable section (address-of a variable, e.g. tables of pointers to settings)

A cell runs from its start to the next start. A changed address is attributed to the cell
with the greatest start <= address ("cell+offset").
"""
from __future__ import annotations

import bisect
import json
import struct
from pathlib import Path

import capstone
import numpy as np


class PE:
    def __init__(self, path: Path):
        self.d = Path(path).read_bytes()
        d = self.d
        e = struct.unpack_from("<I", d, 0x3C)[0]
        self.nsec = struct.unpack_from("<H", d, e + 6)[0]
        opt = e + 24
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        self.size_of_image = struct.unpack_from("<I", d, opt + 56)[0]
        dd = opt + 112
        self.dirs = [struct.unpack_from("<II", d, dd + 8 * i) for i in range(16)]
        sh = opt + struct.unpack_from("<H", d, e + 20)[0]
        self.sections = []
        for i in range(self.nsec):
            o = sh + 40 * i
            name = d[o:o + 8].rstrip(b"\0").decode("latin1")
            vsize, va, rsize, rptr = struct.unpack_from("<IIII", d, o + 8)
            ch = struct.unpack_from("<I", d, o + 36)[0]
            self.sections.append({"name": name, "va": va, "vsize": vsize, "rsize": rsize, "rptr": rptr,
                                  "chars": ch, "write": bool(ch & 0x80000000), "exec": bool(ch & 0x20000000)})

    def rva_to_off(self, rva):
        for s in self.sections:
            if s["va"] <= rva < s["va"] + s["rsize"]:
                return s["rptr"] + rva - s["va"]
        return None

    def read_rva(self, rva, n):
        o = self.rva_to_off(rva)
        return self.d[o:o + n] if o is not None else None

    def section_of(self, rva):
        for s in self.sections:
            if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
                return s
        return None

    def pdata(self):
        rva, size = self.dirs[3]
        raw = self.read_rva(rva, size)
        return [struct.unpack_from("<III", raw, i) for i in range(0, len(raw) - 11, 12)]

    def relocs(self):
        rva, size = self.dirs[5]
        raw = self.read_rva(rva, size)
        out, i = [], 0
        while i + 8 <= len(raw):
            page, bsize = struct.unpack_from("<II", raw, i)
            if bsize == 0:
                break
            for j in range(i + 8, i + bsize, 2):
                e = struct.unpack_from("<H", raw, j)[0]
                if e >> 12 == 10:                      # IMAGE_REL_BASED_DIR64
                    out.append(page + (e & 0xFFF))
            i += bsize
        return out


def build(exe: Path, out_json: Path | None = None) -> dict:
    pe = PE(exe)
    wsecs = [s for s in pe.sections if s["write"]]
    def writable(rva):
        return any(s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]) for s in wsecs)

    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    refs = {}            # rva -> {"reads": n, "writes": n, "sizes": set, "funcs": set}
    funcs = pe.pdata()
    decoded_bytes = undecodable = 0
    seen_starts = set()
    for beg, end, _unw in funcs:
        if beg in seen_starts:
            continue
        seen_starts.add(beg)
        code = pe.read_rva(beg, end - beg)
        if code is None:
            continue
        pos = 0
        for ins in md.disasm(code, pe.image_base + beg):
            pos = ins.address - pe.image_base - beg + ins.size
            for op in ins.operands:
                if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
                    tgt = ins.address + ins.size + op.mem.disp - pe.image_base
                    if writable(tgt):
                        r = refs.setdefault(tgt, {"reads": 0, "writes": 0, "sizes": set(), "funcs": set()})
                        if op.access & capstone.CS_AC_WRITE:
                            r["writes"] += 1
                        if op.access & capstone.CS_AC_READ or ins.mnemonic == "lea":
                            r["reads"] += 1
                        r["sizes"].add(op.size)
                        r["funcs"].add(beg)
        decoded_bytes += pos
        undecodable += (end - beg) - pos
    ptr_refs = 0
    for rva in pe.relocs():
        raw = pe.read_rva(rva, 8)
        if raw is None:            # relocation inside the zero-filled tail: no static value
            continue
        tgt = struct.unpack("<Q", raw)[0] - pe.image_base
        if writable(tgt):
            r = refs.setdefault(tgt, {"reads": 0, "writes": 0, "sizes": set(), "funcs": set()})
            r["ptr"] = r.get("ptr", 0) + 1
            ptr_refs += 1
    starts = sorted(refs)
    res = {"exe": str(exe), "image_base": pe.image_base,
           "writable_sections": [{k: s[k] for k in ("name", "va", "vsize", "rsize")} for s in wsecs],
           "functions_decoded": len(seen_starts), "code_bytes_decoded": decoded_bytes,
           "code_bytes_not_decoded": undecodable, "pointer_relocs_into_data": ptr_refs,
           "cells": [{"rva": a, "reads": refs[a]["reads"], "writes": refs[a]["writes"],
                      "sizes": sorted(refs[a]["sizes"]), "nfuncs": len(refs[a]["funcs"]),
                      "ptr": refs[a].get("ptr", 0)} for a in starts]}
    if out_json:
        Path(out_json).write_text(json.dumps(res))
    return res


class CellMap:
    def __init__(self, varmap: dict):
        self.cells = varmap["cells"]
        self.starts = np.array([c["rva"] for c in self.cells], dtype=np.int64)
        self.secs = varmap["writable_sections"]

    def section(self, rva):
        for s in self.secs:
            if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
                return s["name"]
        return None

    def cell_of(self, rva: int):
        i = bisect.bisect_right(self.starts, rva) - 1
        if i < 0:
            return None, None
        return int(self.starts[i]), rva - int(self.starts[i])

    def cells_of(self, rvas: np.ndarray):
        i = np.searchsorted(self.starts, rvas, side="right") - 1
        base = np.where(i >= 0, self.starts[np.maximum(i, 0)], -1)
        return base


def xrefs(exe: Path, targets: set[int], span: int = 1) -> dict:
    """Instructions (by function start) whose RIP-relative operand hits [t, t+span) for each target."""
    pe = PE(exe)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    out = {t: [] for t in targets}
    seen = set()
    for beg, end, _ in pe.pdata():
        if beg in seen:
            continue
        seen.add(beg)
        code = pe.read_rva(beg, end - beg)
        if code is None:
            continue
        for ins in md.disasm(code, pe.image_base + beg):
            for op in ins.operands:
                if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
                    tgt = ins.address + ins.size + op.mem.disp - pe.image_base
                    for t in targets:
                        if t <= tgt < t + span:
                            out[t].append({"func": beg, "ins_rva": ins.address - pe.image_base,
                                           "text": f"{ins.mnemonic} {ins.op_str}",
                                           "write": bool(op.access & capstone.CS_AC_WRITE), "size": op.size})
    return out
