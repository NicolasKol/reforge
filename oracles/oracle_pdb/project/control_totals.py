"""
control_totals.py - totals a reader can re-derive from the files alone, with nothing but the Python
standard library and code that shares nothing with the oracle, pe_min.py or cd-toolbox.

    python control_totals.py <truth dir of one build>      e.g. ...\\lab-corpus\\openttd\\truth\\15.3\\P

Reads:  openttd.exe (PE headers, exception directory, unwind info), openttd.map (the linker's map),
        truth/oracle_functions.json (only to compare against).
Prints and writes truth/control_totals.json:
  exe:   exception-directory entries, of which chained; primary groups
  map:   public and static rows; function-flagged rows; distinct function-flagged addresses in an
         executable section
  oracle: function records, distinct start addresses, start addresses with an exception entry
  and the equalities that should hold:
    distinct function-flagged map addresses in code == oracle distinct start addresses (+ thunks/labels
      the map flags, listed as a difference rather than hidden)
    exception primary groups starting at an oracle start == oracle starts with an exception entry
"""
import json
import re
import struct
import sys
from pathlib import Path


def pe_sections(d):
    nt = struct.unpack_from("<I", d, 0x3C)[0]
    nsec, opt_size = struct.unpack_from("<H", d, nt + 6)[0], struct.unpack_from("<H", d, nt + 20)[0]
    opt = nt + 24
    base = struct.unpack_from("<Q", d, opt + 24)[0]
    dirs = [struct.unpack_from("<II", d, opt + 112 + 8 * i) for i in range(16)]
    secs = []
    for i in range(nsec):
        o = opt + opt_size + 40 * i
        name = d[o:o + 8].rstrip(b"\0").decode("latin1")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", d, o + 8)
        flags = struct.unpack_from("<I", d, o + 36)[0]
        secs.append((name, va, vsize, rptr, rsize, flags))
    return base, dirs, secs


def rva2off(secs, rva):
    for _, va, vs, rp, rs, _ in secs:
        if va <= rva < va + max(vs, rs):
            return rp + rva - va if rva - va < rs else None
    return None


def main(tdir):
    tdir = Path(tdir)
    d = (tdir / "openttd.exe").read_bytes()
    base, dirs, secs = pe_sections(d)
    exc_rva, exc_size = dirs[3]
    o = rva2off(secs, exc_rva)
    ents = [struct.unpack_from("<III", d, o + 12 * i) for i in range(exc_size // 12)]
    chained, parent = 0, {}
    for b, e, u in ents:
        uo = rva2off(secs, u & ~1)
        flags = d[uo] >> 3
        if flags & 4:
            chained += 1
            n = d[uo + 2]
            parent[b] = struct.unpack_from("<I", d, uo + 4 + 2 * ((n + 1) & ~1))[0]
    def root(b):
        seen = set()
        while b in parent and b not in seen:
            seen.add(b)
            b = parent[b]
        return b
    primaries = {root(b) for b, _, _ in ents}
    exec_ranges = [(va, va + max(vs, rs)) for _, va, vs, _, rs, fl in secs if fl & 0x20000000]
    # map
    row = re.compile(r"^ ([0-9a-f]{4}):([0-9a-f]{8})\s+(\S+)\s+([0-9a-f]{16})(.*)$")
    mode, pub, sta, fn_addrs, mbase = None, 0, 0, set(), None
    for line in (tdir / "openttd.map").read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(" Preferred load address is "):
            mbase = int(line.split()[-1], 16)
        elif "Publics by Value" in line:
            mode = "p"
        elif line.strip() == "Static symbols":
            mode = "s"
        elif line.startswith(" FIXUPS:") or line.strip() == "Exports":
            mode = None
        elif mode and (m := row.match(line)):
            if mode == "p":
                pub += 1
            else:
                sta += 1
            rest = m.group(5).split()
            if "f" in rest[:-1]:
                rva = int(m.group(4), 16) - mbase
                if any(lo <= rva < hi for lo, hi in exec_ranges):
                    fn_addrs.add(rva)
    orc = json.loads((tdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    starts = {f["pdb"]["rva"] for f in orc["functions"] if f["ranges"]}
    thunks = {t["rva"] for t in orc["thunks"]}
    out = {
        "exe": {"exception_entries": len(ents), "chained_entries": chained, "primary_groups": len(primaries)},
        "map": {"preferred_base": hex(mbase), "public_rows": pub, "static_rows": sta,
                "distinct_function_flagged_addresses_in_code": len(fn_addrs)},
        "oracle": {"function_records": len(orc["functions"]), "distinct_start_addresses": len(starts),
                   "thunk_records": len(thunks), "starts_with_exception_entry": len(starts & primaries)},
        "equalities": {
            "oracle starts that are function-flagged map addresses": len(starts & fn_addrs),
            "oracle starts without a function-flagged map address": len(starts - fn_addrs),
            "function-flagged map addresses that are no oracle start": len(fn_addrs - starts),
            "   of these at an oracle thunk record": len((fn_addrs - starts) & thunks),
            "exception primary groups not at an oracle start": len(primaries - starts),
            "   of these at an oracle thunk record": len((primaries - starts) & thunks),
        },
    }
    (tdir / "truth" / "control_totals.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
