"""
pe_min.py - a minimal PE32+ reader written for the oracle side of the Windows arm.

Who calls it: oracle_pdb/oracle.py and oracle_pdb/crosscheck.py.  Reads one executable; writes nothing.

It deliberately shares no code with the method under test (cd-toolbox uses pefile), so that an error
in one PE reader cannot silently agree with itself.  Only what the cross-checks need is here:
headers, sections, RVA -> bytes, the exception directory with unwind chains, the debug directory's
RSDS record, and base relocations.  Layouts follow the PE/COFF specification and winnt.h.
"""
from __future__ import annotations

import struct

UNW_FLAG_EHANDLER = 1
UNW_FLAG_UHANDLER = 2
UNW_FLAG_CHAININFO = 4


class PEError(ValueError):
    pass


class PE:
    def __init__(self, path):
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        if d[:2] != b"MZ":
            raise PEError("no MZ header")
        nt = struct.unpack_from("<I", d, 0x3C)[0]
        if d[nt:nt + 4] != b"PE\0\0":
            raise PEError("no PE signature")
        (self.machine, nsec, self.timestamp, _symptr, _nsym, opt_size, self.characteristics) = struct.unpack_from("<HHIIIHH", d, nt + 4)
        opt = nt + 24
        magic = struct.unpack_from("<H", d, opt)[0]
        if magic != 0x20B:
            raise PEError("not PE32+ (optional header magic %#x)" % magic)
        self.entry_rva = struct.unpack_from("<I", d, opt + 16)[0]
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        self.section_alignment, self.file_alignment = struct.unpack_from("<II", d, opt + 32)
        self.size_of_image = struct.unpack_from("<I", d, opt + 56)[0]
        self.dll_characteristics = struct.unpack_from("<H", d, opt + 70)[0]
        ndirs = struct.unpack_from("<I", d, opt + 108)[0]
        self.dirs = [struct.unpack_from("<II", d, opt + 112 + 8 * i) for i in range(ndirs)]
        self.sections = []
        sec = opt + opt_size
        for i in range(nsec):
            name, vsize, va, rawsize, rawptr, _r, _l, _nr, _nl, flags = struct.unpack_from("<8sIIIIIIHHI", d, sec + 40 * i)
            self.sections.append({"index": i + 1, "name": name.rstrip(b"\0").decode("latin1"), "rva": va, "vsize": vsize,
                                  "raw": rawptr, "rawsize": rawsize, "flags": flags,
                                  "exec": bool(flags & 0x20000000), "write": bool(flags & 0x80000000)})

    # ---- addresses
    def section_of(self, rva):
        for s in self.sections:
            if s["rva"] <= rva < s["rva"] + max(s["vsize"], s["rawsize"]):
                return s
        return None

    def read(self, rva, n):
        """Bytes at an RVA; bytes past the raw data of a section read as zero, as the loader maps them."""
        s = self.section_of(rva)
        if s is None:
            return None
        off = rva - s["rva"]
        raw = self.data[s["raw"] + off: s["raw"] + min(s["rawsize"], off + n)] if off < s["rawsize"] else b""
        return raw + b"\0" * (n - len(raw))

    def u32(self, rva):
        return struct.unpack("<I", self.read(rva, 4))[0]

    def u64(self, rva):
        return struct.unpack("<Q", self.read(rva, 8))[0]

    def is_exec(self, rva):
        s = self.section_of(rva)
        return bool(s and s["exec"])

    # ---- exception directory (x64): RUNTIME_FUNCTION { BeginAddress, EndAddress, UnwindInfoAddress }
    def runtime_functions(self):
        rva, size = self.dirs[3]
        if not rva:
            return []
        blob = self.read(rva, size)
        out = []
        for i in range(size // 12):
            b, e, u = struct.unpack_from("<III", blob, 12 * i)
            if b == 0 and e == 0:
                continue
            out.append({"begin": b, "end": e, "unwind": u, "index": i})
        return out

    def unwind_info(self, rva):
        """UNWIND_INFO header; for a chained entry also the parent RUNTIME_FUNCTION."""
        b0, prolog, ncodes, frame = struct.unpack("<BBBB", self.read(rva, 4))
        info = {"version": b0 & 7, "flags": b0 >> 3, "prolog": prolog, "codes": ncodes}
        tail = rva + 4 + 2 * ((ncodes + 1) & ~1)
        if info["flags"] & UNW_FLAG_CHAININFO:
            info["chain"] = struct.unpack("<III", self.read(tail, 12))
        elif info["flags"] & (UNW_FLAG_EHANDLER | UNW_FLAG_UHANDLER):
            info["handler"] = self.u32(tail)
        return info

    def function_table(self):
        """Exception-directory entries with the primary entry each one belongs to.
        Returns (entries, problems); entry: begin, end, unwind, flags, chained, primary_begin."""
        entries = self.runtime_functions()
        problems = []
        by_begin = {e["begin"]: e for e in entries}
        for e in entries:
            try:
                ui = self.unwind_info(e["unwind"])
            except Exception as ex:  # noqa: BLE001 - reported, not hidden
                problems.append("entry %#x: unwind info unreadable (%s)" % (e["begin"], ex))
                e.update(flags=None, chained=False, primary_begin=e["begin"])
                continue
            e["flags"] = ui["flags"]
            e["version"] = ui["version"]
            e["chained"] = "chain" in ui
            e["chain_to"] = ui["chain"][0] if "chain" in ui else None
        for e in entries:
            seen, cur = set(), e
            while cur.get("chained") and cur["begin"] not in seen:
                seen.add(cur["begin"])
                nxt = by_begin.get(cur["chain_to"])
                if nxt is None:
                    problems.append("entry %#x: chain parent %#x is not an entry" % (e["begin"], cur["chain_to"]))
                    break
                cur = nxt
            e["primary_begin"] = cur["begin"]
        return entries, problems

    # ---- debug directory: the RSDS record ties an executable to one PDB
    def rsds(self):
        rva, size = self.dirs[6]
        out = []
        if not rva:
            return out
        for i in range(size // 28):
            _c, _ts, _maj, _min, typ, sz, addr, _ptr = struct.unpack("<IIHHIIII", self.read(rva + 28 * i, 28))
            if typ == 2 and sz >= 24:
                blob = self.read(addr, sz)
                if blob[:4] == b"RSDS":
                    d1, d2, d3 = struct.unpack_from("<IHH", blob, 4)
                    guid = "%08X-%04X-%04X-%s-%s" % (d1, d2, d3, blob[12:14].hex().upper(), blob[14:20].hex().upper())
                    age = struct.unpack_from("<I", blob, 20)[0]
                    out.append({"guid": guid, "age": age, "path": blob[24:].split(b"\0")[0].decode("utf-8", "replace")})
        return out

    # ---- base relocations: every 8-byte slot the loader rebases (type DIR64)
    def dir64_relocs(self):
        rva, size = self.dirs[5]
        out = set()
        if not rva:
            return out
        blob = self.read(rva, size)
        pos = 0
        while pos + 8 <= size:
            page, block = struct.unpack_from("<II", blob, pos)
            if block < 8:
                break
            for j in range((block - 8) // 2):
                ent = struct.unpack_from("<H", blob, pos + 8 + 2 * j)[0]
                if ent >> 12 == 10:
                    out.add(page + (ent & 0xFFF))
            pos += block
        return out
