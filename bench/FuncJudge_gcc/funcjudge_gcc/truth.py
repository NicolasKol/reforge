"""Ground truth for one lab binary, with every address convention explicit.

All ranges inside the grader are HALF-OPEN integer pairs (start, end):
  * DWARF truth (oracle_functions.json) stores {low, high} with an EXCLUSIVE
    high. It is taken as is.
  * Ghidra and REA store an INCLUSIVE last address. Adapters add one.
No other conversion happens anywhere.

Two sources are read, and they are independent of each other:
  1. the DWARF oracle of the debug build (function ranges, names);
  2. the ELF symbol table of the debug build (function symbols with sizes)
     and the section headers of both builds.
Source 2 supplies what source 1 does not hold (which range of a split
function is the entry; which non-DWARF addresses are still real functions)
and is used to cross-check source 1.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from elftools.elf.elffile import ELFFile
from elftools.elf.constants import SH_FLAGS

Range = tuple[int, int]  # half-open


def merge(ranges: list[Range]) -> list[Range]:
    """Union of half-open ranges as a sorted list of disjoint half-open ranges."""
    out: list[Range] = []
    for s, e in sorted(r for r in ranges if r[1] > r[0]):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def size(ranges: list[Range]) -> int:
    return sum(e - s for s, e in merge(ranges))


def intersect(a: list[Range], b: list[Range]) -> list[Range]:
    a, b = merge(a), merge(b)
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        s, e = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if s < e:
            out.append((s, e))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def subtract(a: list[Range], b: list[Range]) -> list[Range]:
    """Bytes of a that are not in b."""
    out = []
    b = merge(b)
    for s, e in merge(a):
        cur = s
        for bs, be in b:
            if be <= cur or bs >= e:
                continue
            if bs > cur:
                out.append((cur, bs))
            cur = max(cur, be)
            if cur >= e:
                break
        if cur < e:
            out.append((cur, e))
    return out


def contains(ranges: list[Range], addr: int) -> bool:
    return any(s <= addr < e for s, e in ranges)


@dataclass
class TruthFunction:
    dwarf_function_id: str
    name: str
    verdict: str
    ranges: list[Range]            # half-open, as in DWARF
    entry: int                     # address of the function's entry
    entry_source: str              # "symtab" | "single-range-low" | "lowest-low"
    symtab_size_agrees: bool | None = None   # None: no symbol to compare with

    @property
    def n_bytes(self) -> int:
        return size(self.ranges)


@dataclass
class Truth:
    program: str
    level: str
    stripped_sha256: str
    debug_sha256: str
    functions: list[TruthFunction]
    func_symbols: dict[int, list[tuple[str, int]]]   # addr -> [(name, size)] (debug .symtab, STT_FUNC)
    sections: list[tuple[str, int, int, bool]]       # stripped: (name, start, end, executable), alloc only
    layout_identical: bool                           # alloc sections of debug == stripped (addr, size, bytes)
    notes: list[str] = field(default_factory=list)

    def section_of(self, addr: int) -> tuple[str, bool] | None:
        for name, s, e, x in self.sections:
            if s <= addr < e:
                return name, x
        return None

    def by_entry(self) -> dict[int, TruthFunction]:
        return {f.entry: f for f in self.functions}

    def classify_start(self, addr: int) -> str:
        """What a claimed function start at `addr` is, according to truth.

        dwarf_entry     entry of a function the DWARF oracle holds
        dwarf_fragment  first byte of a non-entry range of such a function
                        (a split-off cold part: real code, not a function)
        dwarf_interior  inside such a function, at no range start
        symtab_func     a function symbol of the debug build outside DWARF
                        (start-up and compiler support code)
        plt             inside a .plt* section
        other_exec      in an executable section, none of the above
        non_exec        in no executable section of the file
        """
        for f in self.functions:
            if addr == f.entry:
                return "dwarf_entry"
        for f in self.functions:
            for s, e in f.ranges:
                if addr == s:
                    return "dwarf_fragment"
                if s < addr < e:
                    return "dwarf_interior"
        sec = self.section_of(addr)
        if addr in self.func_symbols:
            return "symtab_func"
        if sec is None or not sec[1]:
            return "non_exec"
        if sec[0].startswith(".plt"):
            return "plt"
        return "other_exec"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _alloc_sections(path: Path):
    out = []
    with open(path, "rb") as fh:
        elf = ELFFile(fh)
        for sec in elf.iter_sections():
            fl = sec["sh_flags"]
            if not (fl & SH_FLAGS.SHF_ALLOC) or sec["sh_size"] == 0:
                continue
            data = b"" if sec["sh_type"] == "SHT_NOBITS" else sec.data()
            out.append((sec.name, sec["sh_addr"], sec["sh_addr"] + sec["sh_size"],
                        bool(fl & SH_FLAGS.SHF_EXECINSTR), hashlib.sha256(data).hexdigest()))
    return out


def _func_symbols(path: Path) -> dict[int, list[tuple[str, int]]]:
    out: dict[int, list[tuple[str, int]]] = {}
    with open(path, "rb") as fh:
        elf = ELFFile(fh)
        symtab = elf.get_section_by_name(".symtab")
        if symtab is None:
            return out
        for sym in symtab.iter_symbols():
            if sym["st_info"]["type"] != "STT_FUNC" or sym["st_shndx"] == "SHN_UNDEF":
                continue
            out.setdefault(sym["st_value"], []).append((sym.name, sym["st_size"]))
    return out


def load_truth(lab_root: Path, program: str, level: str) -> Truth:
    base = lab_root / program / level
    stripped = base / "stripped" / "bin" / program
    debug = base / "debug" / "bin" / program
    oracle = json.loads((base / "debug" / "oracle" / "oracle_functions.json").read_text(encoding="utf-8"))

    s_secs, d_secs = _alloc_sections(stripped), _alloc_sections(debug)
    # .note.gnu.build-id differs by construction when the id covers debug sections; ignore notes.
    key = lambda secs: [s for s in secs if not s[0].startswith(".note")]
    layout_identical = key(s_secs) == key(d_secs)

    symbols = _func_symbols(debug)
    notes: list[str] = []
    functions: list[TruthFunction] = []
    for f in oracle["functions"]:
        if not f["ranges"]:
            continue
        ranges = [(int(r["low"], 16), int(r["high"], 16)) for r in f["ranges"]]
        # Entry: the function symbol with this name that lies at a range start.
        cands = [s for s, _e in ranges
                 if any(n == f["name"] for n, _sz in symbols.get(s, []))]
        if len(cands) == 1:
            entry, src = cands[0], "symtab"
        elif len(ranges) == 1:
            entry, src = ranges[0][0], "single-range-low"
        else:
            entry, src = min(s for s, _ in ranges), "lowest-low"
            notes.append(f"{f['name']}: entry not confirmed by a symbol; lowest range start used")
        # Cross-check: symbol size against the DWARF range that starts at the entry.
        agrees = None
        for n, sz in symbols.get(entry, []):
            if n == f["name"]:
                entry_range = next(r for r in ranges if r[0] == entry)
                agrees = (sz == entry_range[1] - entry_range[0])
        functions.append(TruthFunction(f["function_id"], f["name"], f["verdict"], ranges, entry, src, agrees))

    dwarf_bytes = merge([r for f in functions for r in f.ranges])
    func_symbols = {a: v for a, v in symbols.items() if not contains(dwarf_bytes, a)}
    sections = [(n, s, e, x) for n, s, e, x, _h in s_secs]
    return Truth(program, level, _sha256(stripped), _sha256(debug), functions,
                 func_symbols, sections, layout_identical, notes)
