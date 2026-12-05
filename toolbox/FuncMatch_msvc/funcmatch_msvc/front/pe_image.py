"""PE image, sections and RTTI classes read from the executable alone.

Copied verbatim from addrlib/cdaddr.py of the author's cd-toolbox (the file with sha256
4ba001016b4f031327e69dbd8ca5925d0831b9c0cc2ada213b8135b0d3acf016, the one pinned by the tool_loop-v2 freeze).
Only the functions the matcher's front end calls are here, with the module-level names they need; every
statement is unchanged.  tests/test_front_port.py compares them with the source file when it is available.
"""
import collections
import re
import struct
EXEC, WRITE, READ = 0x20000000, 0x80000000, 0x40000000


def hx(v, width=8):
    return "0x%0*X" % (width, v)


def demangle(m):
    """'.?AVName@ns@@' -> 'ns::Name' for plain names; anything with templates is returned unchanged."""
    if not m.startswith(".?A") or "?$" in m or not m.endswith("@@"):
        return m
    parts = m[4:-2].split("@")
    if not all(parts):
        return m
    return "::".join(reversed(parts))


class Image:
    def __init__(self, path):
        import pefile
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        self.pe = pefile.PE(data=self.data, fast_load=True)
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        self.size_of_image = self.pe.OPTIONAL_HEADER.SizeOfImage
        self.sections = []
        for s in self.pe.sections:
            self.sections.append({
                "name": s.Name.rstrip(b"\0").decode("latin1"), "rva": s.VirtualAddress,
                "vsize": s.Misc_VirtualSize, "raw": s.PointerToRawData, "rawsize": s.SizeOfRawData,
                "flags": s.Characteristics, "role": None})
        classify_sections(self.sections)

    def role(self, name):
        for s in self.sections:
            if s["role"] == name:
                return s
        return None

    def by_kind(self, kind):
        return [s for s in self.sections if s["role"] and s["role"].rstrip("0123456789") == kind]

    def sec_of(self, rva):
        for s in self.sections:
            if s["rva"] <= rva < s["rva"] + max(s["vsize"], s["rawsize"]):
                return s
        return None

    def off(self, rva):
        for s in self.sections:
            if s["rva"] <= rva < s["rva"] + s["rawsize"]:
                return s["raw"] + rva - s["rva"]
        return None

    def read(self, rva, n):
        o = self.off(rva)
        return None if o is None else self.data[o:o + n]

    def raw(self, s):
        return self.data[s["raw"]:s["raw"] + s["rawsize"]]

    def cstr(self, rva, maxlen=160):
        o = self.off(rva)
        if o is None:
            return None
        end = self.data.find(b"\0", o, o + maxlen)
        if end <= o:
            return None
        b = self.data[o:end]
        if any(c < 0x20 or c > 0x7E for c in b):
            return None
        return b.decode("ascii")


def classify_sections(sections):
    """Roles from characteristics only. code = executable and not writable; protector = executable and
    writable; rodata = neither executable nor writable; data = writable. The largest of each kind gets the
    bare role name, the others a numeric suffix."""
    kinds = collections.defaultdict(list)
    for s in sections:
        f = s["flags"]
        if f & EXEC and not f & WRITE:
            kinds["code"].append(s)
        elif f & EXEC and f & WRITE:
            kinds["protector"].append(s)
        elif f & WRITE:
            kinds["data"].append(s)
        else:
            kinds["rodata"].append(s)
    for kind, lst in kinds.items():
        lst.sort(key=lambda s: -max(s["vsize"], s["rawsize"]))
        for i, s in enumerate(lst):
            s["role"] = kind if i == 0 else "%s%d" % (kind, i + 1)
    return sections
TD_NAME = re.compile(rb"\.\?A[VUW][\x21-\x7e]{1,400}?@@\x00")


def extract_rtti(img, log, with_methods=False):
    import numpy as np
    base = img.base
    # 1. type descriptors: name string at +0x10, preceded by the type_info vtable pointer and a null
    cands = []
    for s in img.sections:
        if s["flags"] & EXEC or not s["rawsize"]:
            continue
        blob = img.raw(s)
        for m in TD_NAME.finditer(blob):
            if m.start() >= 0x10:
                cands.append((s["rva"] + m.start() - 0x10, blob[m.start() - 0x10:m.start() - 8], m.group()[:-1]))
    if not cands:
        return {"class_count": 0, "classes_with_vtable": 0, "classes": [], "type_info_vtable": None}
    ti_vt = collections.Counter(c[1] for c in cands).most_common(1)[0][0]
    tds = {rva: name.decode("latin1") for rva, vt, name in cands if vt == ti_vt}
    rejected_td = len(cands) - len(tds)
    td_arr = np.array(sorted(tds), dtype=np.uint32)

    # 2. complete object locators: signature 1, pTypeDescriptor in the set, pSelf equals own RVA
    cols = {}
    for s in img.sections:
        if s["flags"] & EXEC or s["rawsize"] < 24:
            continue
        a = np.frombuffer(img.raw(s), dtype="<u4", count=s["rawsize"] // 4)
        idx = np.nonzero(a[:-5] == 1)[0]
        if not len(idx):
            continue
        idx = idx[np.isin(a[idx + 3], td_arr)]
        idx = idx[a[idx + 5] == (s["rva"] + 4 * idx).astype(np.uint32)]
        for i in idx.tolist():
            cols[s["rva"] + 4 * i] = (int(a[i + 1]), int(a[i + 3]), int(a[i + 4]))  # offset, td, class descriptor

    # 3. vtables: an 8-aligned pointer to a locator, followed by method pointers into executable sections
    col_vas = np.array(sorted(base + c for c in cols), dtype=np.uint64)
    exec_ranges = [(base + s["rva"], base + s["rva"] + max(s["vsize"], s["rawsize"])) for s in img.sections if s["flags"] & EXEC]
    vtables = collections.defaultdict(list)
    for s in img.sections:
        if s["flags"] & EXEC or s["rawsize"] < 16:
            continue
        q = np.frombuffer(img.raw(s), dtype="<u8", count=s["rawsize"] // 8)
        hits = np.nonzero(np.isin(q, col_vas))[0]
        if not len(hits):
            continue
        is_code = np.zeros(len(q), dtype=bool)
        for lo, hi in exec_ranges:
            is_code |= (q >= lo) & (q < hi)
        for i in hits.tolist():
            j = i + 1
            while j < len(q) and is_code[j]:
                j += 1
            col_rva = int(q[i]) - base
            entry = {"rva": hx(s["rva"] + 8 * (i + 1)), "offset": cols[col_rva][0], "methods": j - i - 1}
            if with_methods:
                entry["method_rvas"] = [hx(int(x) - base) for x in q[i + 1:j].tolist()]
            vtables[cols[col_rva][1]].append(entry)

    # 4. base classes from the class hierarchy descriptor
    def bases_of(chd_rva):
        raw = img.read(chd_rva, 16)
        if not raw or len(raw) < 16:
            return []
        sig, attrs, nbase, parr = struct.unpack("<IIII", raw)
        if not 0 < nbase <= 128:
            return []
        arr = img.read(parr, 4 * nbase)
        if not arr or len(arr) < 4 * nbase:
            return []
        names = []
        for bcd in struct.unpack("<%dI" % nbase, arr)[1:]:
            t = img.read(bcd, 4)
            if t:
                nm = tds.get(struct.unpack("<I", t)[0])
                if nm:
                    names.append(nm)
        return names

    chd_of = {}
    for col_rva, (off, td, chd) in cols.items():
        chd_of.setdefault(td, chd)
    classes = []
    for td, name in tds.items():
        vts = sorted(vtables.get(td, []), key=lambda e: (e["offset"], e["rva"]))
        classes.append({"mangled": name, "name": demangle(name), "type_descriptor": hx(td), "vtables": vts,
                        "bases": bases_of(chd_of[td]) if td in chd_of else []})
    classes.sort(key=lambda c: c["mangled"])
    with_vt = sum(1 for c in classes if c["vtables"])
    log("rtti: %d type descriptors (%d candidates rejected), %d locators, %d classes with a vtable, %d vtables" % (
        len(tds), rejected_td, len(cols), with_vt, sum(len(c["vtables"]) for c in classes)))
    return {"class_count": len(classes), "classes_with_vtable": with_vt, "locators": len(cols),
            "vtable_count": sum(len(c["vtables"]) for c in classes), "rejected_type_descriptors": rejected_td,
            "type_info_vtable": hx(struct.unpack("<Q", ti_vt)[0] - base), "classes": classes}
