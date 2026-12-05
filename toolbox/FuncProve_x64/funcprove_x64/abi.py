"""DWARF type helpers shared by the checker and the native harness driver (no angr import)."""

RET_REGION = 0x10000000 + 0xF0 * 0x100000


# --------------------------------------------------------------------------- types
def int_width(t):
    k = t["k"]
    if k == "base":
        return t["size"] * 8, t["enc"] in (0x05, 0x06, 0x0D)  # DW_ATE_signed, signed_char, signed_fixed
    if k == "enum":
        return (t.get("size") or 4) * 8, False
    if k == "ptr":
        return 64, False
    return None, None


def is_float(t):
    return t["k"] == "base" and t["enc"] == 0x04


def member_mask(t, base=0, out=None):
    """Byte offsets covered by real members (padding excluded)."""
    out = set() if out is None else out
    k = t["k"]
    if k in ("struct", "union") and t.get("members"):
        for m in t["members"]:
            member_mask(m["t"], base + (m["off"] or 0), out)
    elif k == "array" and t["dims"] and all(d for d in t["dims"]):
        n = 1
        for d in t["dims"]:
            n *= d
        el = type_size(t["of"])
        for i in range(n):
            member_mask(t["of"], base + i * el, out)
    else:
        for i in range(type_size(t)):
            out.add(base + i)
    return out


def type_size(t):
    k = t["k"]
    if k in ("base", "enum", "struct", "union"):
        return t.get("size") or 0
    if k in ("ptr", "func"):
        return 8
    if k == "array":
        n = 1
        for d in t["dims"]:
            n *= (d or 0)
        return n * type_size(t["of"])
    return 0


def struct_classes(t):
    """SysV classification of a <=16-byte aggregate: list of 'INT'/'SSE' per eightbyte, or None."""
    sz = type_size(t)
    if sz > 16 or sz == 0:
        return None
    classes = ["NONE"] * ((sz + 7) // 8)

    def walk(tt, off):
        k = tt["k"]
        if k in ("struct", "union"):
            for m in tt.get("members") or []:
                walk(m["t"], off + (m["off"] or 0))
        elif k == "array":
            n = 1
            for d in tt["dims"]:
                n *= (d or 0)
            for i in range(n):
                walk(tt["of"], off + i * type_size(tt["of"]))
        else:
            c = "SSE" if is_float(tt) else "INT"
            i = off // 8
            if classes[i] in ("NONE", "SSE") and c == "SSE":
                classes[i] = "SSE"
            else:
                classes[i] = "INT"
    walk(t, 0)
    return classes




def ptr_offsets(t, base=0, out=None, limit=4096):
    """Byte offsets at which a pointer field starts inside an object of type t (arrays expanded)."""
    out = set() if out is None else out
    k = t["k"]
    if base >= limit:
        return out
    if k in ("ptr", "func"):
        out.add(base)
    elif k in ("struct", "union"):
        for m in t.get("members") or []:
            ptr_offsets(m["t"], base + (m["off"] or 0), out, limit)
    elif k == "array" and t["dims"] and all(d for d in t["dims"]):
        n = 1
        for d in t["dims"]:
            n *= d
        el = type_size(t["of"])
        if el:
            for i in range(n):
                ptr_offsets(t["of"], base + i * el, out, limit)
    return out


def region_ptr_offsets(pointee, size=4096):
    """Pointer-field offsets in a parameter region seen as an array of the pointee type."""
    el = type_size(pointee) if pointee["k"] not in ("void", "func") else 0
    if not el:
        return set()
    one = ptr_offsets(pointee)
    return {k * el + p for k in range(size // el) for p in one if k * el + p + 8 <= size}


_RO = {}


def readonly_reader(binary):
    """Bytes of the read-only allocated sections of an ELF (their runtime content equals the file)."""
    if binary not in _RO:
        from elftools.elf.elffile import ELFFile
        segs = []
        with open(binary, "rb") as fh:
            elf = ELFFile(fh)
            for sec in elf.iter_sections():
                fl = sec["sh_flags"]
                if fl & 0x2 and not fl & 0x1 and not fl & 0x4 and sec["sh_type"] != "SHT_NOBITS":  # ALLOC, !WRITE, !EXEC
                    segs.append((sec["sh_addr"], sec.data()))
        _RO[binary] = segs
    return _RO[binary]


def normalise_ptr(value, symbols, ro=None):
    """Concrete pointer value -> ('sym', base name, offset) if inside a symbol; ('str', bytes) if it
    points into a read-only section without a symbol (string literals); else ('raw', value)."""
    if value == 0:
        return ("null",)
    for name, lo, size in symbols:
        if lo and lo <= value < lo + max(size, 1):   # lo == 0: undefined (imported) symbol
            return ("sym", name.split(".")[0].split("@")[0], value - lo)
    for lo, data in ro or ():
        if lo <= value < lo + len(data):
            off = value - lo
            end = data.find(b"\0", off, off + 64)
            return ("str", data[off:end if end >= 0 else off + 64].hex())
    return ("raw", value)
