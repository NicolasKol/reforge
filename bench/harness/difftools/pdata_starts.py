"""Function starts from a stripped PE32+ executable's exception directory (.pdata), analyst-side only.

    python pdata_starts.py [build ...]

Reads only target.exe (no PDB, no map, no truth). For each RUNTIME_FUNCTION entry it reads the UNWIND_INFO
flags; an entry whose unwind info is chained (UNW_FLAG_CHAININFO, 0x4) describes a fragment of a function
(e.g. split-off cold code), not a function start, and is kept apart. Writes
out\\builds\\<build>\\pdata_starts.json and prints how many of the starts Ghidra's analysis already has.
"""
import json
import struct
import sys

from bench.harness.difftools.run import BUILDS, MOUNTS, OUT


def sections(pe):
    e_lfanew = struct.unpack_from("<I", pe, 0x3C)[0]
    assert pe[e_lfanew:e_lfanew + 4] == b"PE\0\0"
    coff = e_lfanew + 4
    nsec, opt_size = struct.unpack_from("<H", pe, coff + 2)[0], struct.unpack_from("<H", pe, coff + 16)[0]
    opt = coff + 20
    magic = struct.unpack_from("<H", pe, opt)[0]
    assert magic == 0x20B, "not PE32+"
    # data directory 3 = exception table
    exc_rva, exc_size = struct.unpack_from("<II", pe, opt + 112 + 3 * 8)
    secs = []
    for i in range(nsec):
        s = opt + opt_size + 40 * i
        name = pe[s:s + 8].rstrip(b"\0").decode("ascii", "replace")
        vsize, va, rawsize, rawptr = struct.unpack_from("<IIII", pe, s + 8)
        chars = struct.unpack_from("<I", pe, s + 36)[0]
        secs.append((name, va, max(vsize, rawsize), rawptr, rawsize, chars))
    return exc_rva, exc_size, secs


def rva_to_off(secs, rva):
    for _, va, vs, rp, rs, _ in secs:
        if va <= rva < va + vs and rva - va < rs:
            return rp + rva - va
    return None


def starts(path):
    pe = path.read_bytes()
    exc_rva, exc_size, secs = sections(pe)
    off = rva_to_off(secs, exc_rva)
    exec_ranges = [(va, va + vs) for _, va, vs, _, _, ch in secs if ch & 0x20000000]
    primary, chained, outside = set(), set(), 0
    for i in range(exc_size // 12):
        b, e, u = struct.unpack_from("<III", pe, off + 12 * i)
        if b == 0 and e == 0:
            continue
        if not any(lo <= b < hi for lo, hi in exec_ranges):
            outside += 1
            continue
        uo = rva_to_off(secs, u & ~1)
        flags = pe[uo] >> 3 if uo is not None else 0
        (chained if flags & 0x4 else primary).add(b)
    return {"entries": exc_size // 12, "primary_starts": sorted(primary), "chained_starts": sorted(chained - primary),
            "outside_exec": outside}


def main():
    for b in sys.argv[1:] or [k for k in BUILDS if not k.startswith("smoke")]:
        key, folder = BUILDS[b]
        r = starts(MOUNTS[key] / folder / "target.exe")
        d = OUT / "builds" / b
        (d / "pdata_starts.json").write_text(json.dumps(r), encoding="utf-8", newline="\n")
        line = {"build": b, "entries": r["entries"], "primary": len(r["primary_starts"]),
                "chained": len(r["chained_starts"])}
        for inv in ("functions.jsonl", "functions_final.jsonl"):
            p = d / inv
            if p.exists():
                have = {json.loads(x)["rva"] for x in p.read_text().splitlines()}
                prim = set(r["primary_starts"])
                line[inv] = {"ghidra": len(have), "pdata_primary_already_in": len(prim & have),
                             "pdata_primary_missing": len(prim - have),
                             "chained_that_are_ghidra_functions": len(set(r["chained_starts"]) & have)}
        print(json.dumps(line))


if __name__ == "__main__":
    main()
