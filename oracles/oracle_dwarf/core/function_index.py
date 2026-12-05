"""
Function index — enumerate subprogram DIEs and normalize code ranges.

Responsibilities:
  - Walk the DIE tree of each CU and collect DW_TAG_subprogram entries.
  - Skip declaration-only DIEs (DW_AT_declaration = true).
  - Normalize code ranges into a canonical list of [low, high) segments
    using DW_AT_low_pc / DW_AT_high_pc (DWARF v4 offset form or address
    form) and DW_AT_ranges (via .debug_ranges / .debug_rnglists).
  - Assign a stable function_id: "cu<cu_offset>:die<die_offset>".
  - Extract optional DW_AT_name and DW_AT_linkage_name.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Iterator

from elftools.dwarf.compileunit import CompileUnit
from elftools.dwarf.die import DIE
from elftools.dwarf.dwarfinfo import DWARFInfo
from elftools.dwarf.ranges import RangeLists


@dataclass(frozen=True)
class AddressRange:
    """A half-open address range [low, high)."""
    low: int
    high: int

    @property
    def size(self) -> int:
        return self.high - self.low


@dataclass
class FunctionEntry:
    """A single non-library function candidate extracted from DWARF."""

    function_id: str                      # stable key: "cu0x...:die0x..."
    die_offset: int
    cu_offset: int

    name: Optional[str] = None            # DW_AT_name
    linkage_name: Optional[str] = None    # DW_AT_linkage_name / DW_AT_MIPS_linkage_name

    ranges: List[AddressRange] = field(default_factory=list)

    is_declaration: bool = False          # DW_AT_declaration
    is_external: bool = False             # DW_AT_external
    is_inlined: bool = False              # DW_AT_inline (not resolved in v0)

    decl_file_index: Optional[int] = None  # raw DW_AT_decl_file index (before resolution)
    decl_file: Optional[str] = None        # resolved path from DW_AT_decl_file
    decl_line: Optional[int] = None        # DW_AT_decl_line
    decl_column: Optional[int] = None      # DW_AT_decl_column
    decl_missing_reason: Optional[str] = None  # why decl_file is None


def _decode_attr(die: DIE, attr_name: str) -> Optional[str]:
    """Decode a string attribute from a DIE, returning None if absent."""
    if attr_name not in die.attributes:
        return None
    raw = die.attributes[attr_name].value
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw)


# From -O1 on GCC describes a function that is inlined somewhere *and* kept
# out of line as two DIEs: an abstract instance (DW_AT_name, DW_AT_decl_*,
# DW_AT_inline, no PC) and a concrete out-of-line instance (DW_AT_low_pc /
# DW_AT_high_pc, DW_AT_abstract_origin -> abstract instance, no name, no
# decl).  DWARF 5 section 3.3.8.3: attributes missing on the concrete instance are
# inherited from the abstract one.  DW_AT_specification works the same way
# for a definition that completes an earlier declaration.
_ORIGIN_ATTRS = ("DW_AT_abstract_origin", "DW_AT_specification")
_MAX_ORIGIN_DEPTH = 8


def _origin_chain(die: DIE) -> List[DIE]:
    """Return ``[die, origin, origin-of-origin, ...]``.

    Raises on a reference pyelftools cannot follow: a concrete instance
    whose origin is unreadable has no trustworthy name, and that must be
    loud rather than silently nameless.
    """
    chain: List[DIE] = [die]
    seen = {die.offset}
    cur = die
    while len(chain) <= _MAX_ORIGIN_DEPTH:
        nxt: Optional[DIE] = None
        for attr in _ORIGIN_ATTRS:
            if attr in cur.attributes:
                nxt = cur.get_DIE_from_attribute(attr)
                break
        if nxt is None or nxt.offset in seen:
            break
        chain.append(nxt)
        seen.add(nxt.offset)
        cur = nxt
    return chain


def _inherited(chain: List[DIE], attr_name: str) -> Optional[DIE]:
    """First DIE in the origin chain that carries *attr_name*, else None."""
    for d in chain:
        if attr_name in d.attributes:
            return d
    return None


def _normalize_ranges(die: DIE, cu: CompileUnit, dwarf: DWARFInfo) -> List[AddressRange]:
    """
    Compute a list of [low, high) address ranges for a subprogram DIE.

    Handles three DWARF encodings:
      1. DW_AT_low_pc + DW_AT_high_pc  (address form — high is absolute)
      2. DW_AT_low_pc + DW_AT_high_pc  (offset form — high is size)
      3. DW_AT_ranges → .debug_ranges / .debug_rnglists section
    """
    attrs = die.attributes

    # ── Case 1 & 2: low_pc + high_pc ─────────────────────────────────
    if "DW_AT_low_pc" in attrs:
        low_pc = attrs["DW_AT_low_pc"].value

        if "DW_AT_high_pc" in attrs:
            high_attr = attrs["DW_AT_high_pc"]
            # DWARF v4: if form is DW_FORM_addr, high_pc is an address;
            # otherwise it's an offset (size) from low_pc.
            if high_attr.form == "DW_FORM_addr":
                high_pc = high_attr.value
            else:
                high_pc = low_pc + high_attr.value

            if high_pc > low_pc:
                return _merge_ranges([AddressRange(low=low_pc, high=high_pc)])

        # low_pc without high_pc — single-address function (unusual but valid)
        # Treat as zero-size; will be flagged MISSING_RANGE downstream.
        return []

    # ── Case 3: DW_AT_ranges ─────────────────────────────────────────
    if "DW_AT_ranges" in attrs:
        range_lists = dwarf.range_lists()
        if range_lists is None:
            return []
        # No blanket ``except``: a range list that cannot be parsed must
        # fail the binary (DWARF_PARSE_ERROR in the runner), not quietly
        # turn an existing function into MISSING_RANGE.  pyelftools 0.33
        # asserts when a DWARF 5 .debug_rnglists list is read without its
        # CU (0.32 still returned the list), which the old
        # ``except Exception: return []`` swallowed.
        entries = range_lists.get_range_list_at_offset(
            attrs["DW_AT_ranges"].value, cu=cu,
        )

        # Each entry has begin_offset / end_offset relative to CU base.
        # Obtain the CU base address.
        top_die = cu.get_top_DIE()
        cu_base = 0
        if "DW_AT_low_pc" in top_die.attributes:
            cu_base = top_die.attributes["DW_AT_low_pc"].value

        result: List[AddressRange] = []
        for entry in entries:
            # DWARF 5 DW_RLE_base_address(x): pyelftools BaseAddressEntry
            if hasattr(entry, "base_address"):
                cu_base = entry.base_address
                continue
            # DWARF 5 DW_RLE_start_end / start_length: already absolute,
            # the CU base must NOT be added a second time.
            if getattr(entry, "is_absolute", False):
                if entry.end_offset > entry.begin_offset:
                    result.append(AddressRange(
                        low=entry.begin_offset, high=entry.end_offset,
                    ))
                continue
            # A base-address-selection entry has begin == max addr; skip.
            if hasattr(entry, "is_absolute") or hasattr(entry, "entry_offset"):
                # pyelftools RangeEntry: begin_offset, end_offset
                begin = entry.begin_offset
                end = entry.end_offset

                # Sentinel: begin == end == 0 marks end-of-list
                if begin == 0 and end == 0:
                    continue
                # Base address selector: begin == max address
                if begin == 0xFFFFFFFFFFFFFFFF or begin == 0xFFFFFFFF:
                    cu_base = end
                    continue

                abs_begin = cu_base + begin
                abs_end = cu_base + end
                if abs_end > abs_begin:
                    result.append(AddressRange(low=abs_begin, high=abs_end))
            else:
                # Fallback for plain tuple-like objects
                try:
                    b, e = entry.begin_offset, entry.end_offset
                    if e > b:
                        result.append(AddressRange(low=cu_base + b, high=cu_base + e))
                except AttributeError:
                    continue
        return _merge_ranges(result)

    return []


def _merge_ranges(ranges: List[AddressRange]) -> List[AddressRange]:
    """Merge overlapping or adjacent [low, high) address ranges.

    Prevents inflated total_range_bytes in downstream consumers
    (e.g. join_oracles_to_ghidra_decompile) when a compiler emits
    overlapping range-list entries.

    Complexity: O(n log n) sort + O(n) merge pass.
    """
    if len(ranges) <= 1:
        return ranges

    by_low = sorted(ranges, key=lambda r: (r.low, r.high))
    merged: List[AddressRange] = [by_low[0]]

    for r in by_low[1:]:
        prev = merged[-1]
        if r.low <= prev.high:                     # overlap or adjacent
            merged[-1] = AddressRange(
                low=prev.low,
                high=max(prev.high, r.high),
            )
        else:
            merged.append(r)

    return merged


def _walk_dies(die: DIE) -> Iterator[DIE]:
    """Depth-first walk of the DIE tree."""
    yield die
    for child in die.iter_children():
        yield from _walk_dies(child)


def index_functions(
    cu: CompileUnit,
    cu_offset: int,
    dwarf: DWARFInfo,
) -> List[FunctionEntry]:
    """
    Enumerate all DW_TAG_subprogram DIEs in *cu* and return FunctionEntry
    objects with normalized ranges.

    Skips:
      - Declaration-only subprograms (DW_AT_declaration = True).
        These are still *recorded* with is_declaration=True so that policy
        can emit a proper DECLARATION_ONLY reason if needed — but we return
        them separately for transparency; the caller should skip them.
    """
    top_die = cu.get_top_DIE()
    entries: List[FunctionEntry] = []

    for die in _walk_dies(top_die):
        if die.tag != "DW_TAG_subprogram":
            continue

        is_decl = False
        if "DW_AT_declaration" in die.attributes:
            val = die.attributes["DW_AT_declaration"].value
            is_decl = bool(val)

        # DW_AT_declaration is NOT inherited: a definition that points at a
        # declaration through DW_AT_specification is still a definition.
        chain = _origin_chain(die)

        def _inh_str(attr_name: str) -> Optional[str]:
            owner = _inherited(chain, attr_name)
            return _decode_attr(owner, attr_name) if owner is not None else None

        name = _inh_str("DW_AT_name")
        linkage_name = (
            _inh_str("DW_AT_linkage_name")
            or _inh_str("DW_AT_MIPS_linkage_name")
        )

        is_external = False
        ext_owner = _inherited(chain, "DW_AT_external")
        if ext_owner is not None:
            is_external = bool(ext_owner.attributes["DW_AT_external"].value)

        is_inlined = _inherited(chain, "DW_AT_inline") is not None

        decl_line = None
        owner = _inherited(chain, "DW_AT_decl_line")
        if owner is not None:
            decl_line = owner.attributes["DW_AT_decl_line"].value

        decl_column = None
        owner = _inherited(chain, "DW_AT_decl_column")
        if owner is not None:
            decl_column = owner.attributes["DW_AT_decl_column"].value

        # DW_AT_decl_file is an index into the line-program file table of
        # the CU that owns the DIE carrying it.  Only inherit it when that
        # DIE lives in this CU (always true for GCC without LTO); a
        # cross-CU origin (DW_FORM_ref_addr) would need the other CU's
        # file table and is left unresolved rather than mis-resolved.
        decl_file_index = None
        owner = _inherited(chain, "DW_AT_decl_file")
        if owner is not None and owner.cu.cu_offset == cu.cu_offset:
            decl_file_index = owner.attributes["DW_AT_decl_file"].value

        ranges = _normalize_ranges(die, cu, dwarf) if not is_decl else []

        fid = f"cu{cu_offset:#x}:die{die.offset:#x}"

        entries.append(
            FunctionEntry(
                function_id=fid,
                die_offset=die.offset,
                cu_offset=cu_offset,
                name=name,
                linkage_name=linkage_name,
                ranges=ranges,
                is_declaration=is_decl,
                is_external=is_external,
                is_inlined=is_inlined,
                decl_file_index=decl_file_index,
                decl_line=decl_line,
                decl_column=decl_column,
            )
        )

    return entries
