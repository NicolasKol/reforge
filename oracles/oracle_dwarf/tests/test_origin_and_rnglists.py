"""
test_origin_and_rnglists — name/declaration inheritance and range lists.

Two defects are covered here.

1. **Abstract / concrete instances.**  From -O1 on GCC describes a function
   that is inlined somewhere *and* kept out of line as two DIEs: an abstract
   instance (``DW_AT_name``, ``DW_AT_decl_*``, ``DW_AT_inline``, no PC) and a
   concrete instance (PC range, ``DW_AT_abstract_origin``, no name, no decl).
   The oracle used to read name and declaration from the concrete DIE only,
   so the one DIE that has machine code had no ground-truth name.

2. **Range lists.**  ``_normalize_ranges`` read ``DW_AT_ranges`` without the
   CU and swallowed every exception.  With pyelftools 0.33 the read raises
   for DWARF 5 ``.debug_rnglists`` and a multi-range function silently
   became ``MISSING_RANGE``.

The unit tests use hand-built DIE stand-ins and need nothing installed
besides pyelftools.  The corpus tests run the oracle in memory on the
stored debug binaries of the published corpus (there is no gcc requirement)
and are skipped when the artifact tree is not present.  Nothing is written.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional

import pytest
from elftools.dwarf.ranges import BaseAddressEntry, RangeEntry

from oracle_dwarf.core import function_index as fi
from oracle_dwarf.core.function_index import (
    AddressRange,
    _inherited,
    _normalize_ranges,
    _origin_chain,
    index_functions,
)
from oracle_dwarf.runner import run_oracle


# ═══════════════════════════════════════════════════════════════════════
#  Stand-ins for pyelftools objects
# ═══════════════════════════════════════════════════════════════════════

def _attr(value, form: str = "DW_FORM_data1"):
    return SimpleNamespace(value=value, form=form)


class FakeDIE:
    """Just enough of ``elftools.dwarf.die.DIE`` for function_index."""

    def __init__(self, offset: int, tag: str = "DW_TAG_subprogram",
                 cu: Optional[SimpleNamespace] = None, **attrs):
        self.offset = offset
        self.tag = tag
        self.cu = cu
        self.attributes: Dict[str, SimpleNamespace] = {
            k: (v if isinstance(v, SimpleNamespace) else _attr(v))
            for k, v in attrs.items()
        }
        self.refs: Dict[str, "FakeDIE"] = {}
        self.children: List["FakeDIE"] = []

    def iter_children(self):
        return iter(self.children)

    def get_DIE_from_attribute(self, name: str) -> "FakeDIE":
        return self.refs[name]


def _fake_cu(cu_offset: int = 0x0, *dies: FakeDIE, low_pc: Optional[int] = None):
    cu = SimpleNamespace(cu_offset=cu_offset)
    top_attrs = {} if low_pc is None else {"DW_AT_low_pc": low_pc}
    top = FakeDIE(cu_offset + 0xB, tag="DW_TAG_compile_unit", cu=cu, **top_attrs)
    top.children = list(dies)
    for d in dies:
        if d.cu is None:
            d.cu = cu
    cu.get_top_DIE = lambda: top
    return cu


def _abstract(offset=0x40, **extra) -> FakeDIE:
    return FakeDIE(
        offset,
        DW_AT_name=b"fibonacci",
        DW_AT_decl_file=1,
        DW_AT_decl_line=4,
        DW_AT_decl_column=5,
        DW_AT_external=True,
        DW_AT_inline=3,
        **extra,
    )


def _concrete(origin: FakeDIE, offset=0x90, **extra) -> FakeDIE:
    die = FakeDIE(
        offset,
        DW_AT_abstract_origin=_attr(origin.offset, "DW_FORM_ref4"),
        DW_AT_low_pc=_attr(0x401200, "DW_FORM_addr"),
        DW_AT_high_pc=_attr(0x60, "DW_FORM_data8"),
        **extra,
    )
    die.refs["DW_AT_abstract_origin"] = origin
    return die


# ═══════════════════════════════════════════════════════════════════════
#  Unit tests — origin chain
# ═══════════════════════════════════════════════════════════════════════

class TestOriginChain:
    def test_no_origin(self):
        die = FakeDIE(0x10, DW_AT_name=b"f")
        assert _origin_chain(die) == [die]

    def test_abstract_origin_followed(self):
        a = _abstract()
        c = _concrete(a)
        assert _origin_chain(c) == [c, a]

    def test_specification_followed(self):
        decl = FakeDIE(0x20, DW_AT_name=b"f", DW_AT_declaration=True)
        defn = FakeDIE(0x30, DW_AT_specification=_attr(0x20, "DW_FORM_ref4"))
        defn.refs["DW_AT_specification"] = decl
        assert _origin_chain(defn) == [defn, decl]

    def test_two_hops(self):
        """concrete -> abstract definition -> declaration."""
        decl = FakeDIE(0x20, DW_AT_name=b"f", DW_AT_declaration=True)
        a = FakeDIE(0x30, DW_AT_specification=_attr(0x20), DW_AT_inline=3)
        a.refs["DW_AT_specification"] = decl
        c = _concrete(a)
        assert _origin_chain(c) == [c, a, decl]
        assert _inherited(_origin_chain(c), "DW_AT_name") is decl

    def test_cycle_terminates(self):
        a = FakeDIE(0x20, DW_AT_abstract_origin=_attr(0x30))
        b = FakeDIE(0x30, DW_AT_abstract_origin=_attr(0x20))
        a.refs["DW_AT_abstract_origin"] = b
        b.refs["DW_AT_abstract_origin"] = a
        assert _origin_chain(a) == [a, b]

    def test_self_reference_terminates(self):
        a = FakeDIE(0x20, DW_AT_abstract_origin=_attr(0x20))
        a.refs["DW_AT_abstract_origin"] = a
        assert _origin_chain(a) == [a]

    def test_depth_is_bounded(self):
        dies = [FakeDIE(0x100 + i) for i in range(50)]
        for d, nxt in zip(dies, dies[1:]):
            d.attributes["DW_AT_abstract_origin"] = _attr(nxt.offset)
            d.refs["DW_AT_abstract_origin"] = nxt
        chain = _origin_chain(dies[0])
        assert chain[0] is dies[0]
        assert len(chain) == fi._MAX_ORIGIN_DEPTH + 1

    def test_unreadable_origin_is_loud(self):
        """A reference pyelftools cannot follow must raise, not yield a
        silently nameless function."""
        c = FakeDIE(0x90, DW_AT_abstract_origin=_attr(0xDEAD))
        with pytest.raises(KeyError):
            _origin_chain(c)

    def test_inherited_prefers_nearest(self):
        a = _abstract()
        c = _concrete(a, DW_AT_name=b"own_name")
        chain = _origin_chain(c)
        assert _inherited(chain, "DW_AT_name") is c
        assert _inherited(chain, "DW_AT_decl_line") is a
        assert _inherited(chain, "DW_AT_frame_base") is None


# ═══════════════════════════════════════════════════════════════════════
#  Unit tests — index_functions on an abstract / concrete pair
# ═══════════════════════════════════════════════════════════════════════

class TestIndexFunctionsInheritance:
    def _entries(self, *dies, cu_offset=0x0):
        cu = _fake_cu(cu_offset, *dies)
        return {e.die_offset: e for e in index_functions(cu, cu_offset, dwarf=None)}

    def test_concrete_inherits_name_and_declaration(self):
        a = _abstract()
        c = _concrete(a)
        by_off = self._entries(a, c)

        abstract, concrete = by_off[0x40], by_off[0x90]
        # abstract instance: named, no code
        assert abstract.name == "fibonacci"
        assert abstract.ranges == []
        # concrete instance: code + everything inherited
        assert concrete.ranges == [AddressRange(0x401200, 0x401260)]
        assert concrete.name == "fibonacci"
        assert concrete.decl_line == 4
        assert concrete.decl_column == 5
        assert concrete.decl_file_index == 1
        assert concrete.is_external is True
        assert concrete.is_inlined is True
        assert concrete.is_declaration is False
        # the two DIEs stay two entries with their own ids
        assert concrete.function_id == "cu0x0:die0x90"
        assert abstract.function_id == "cu0x0:die0x40"

    def test_own_attributes_win_over_origin(self):
        a = _abstract()
        c = _concrete(a, DW_AT_name=b"fibonacci.part.0", DW_AT_decl_line=9)
        concrete = self._entries(a, c)[0x90]
        assert concrete.name == "fibonacci.part.0"
        assert concrete.decl_line == 9
        assert concrete.decl_column == 5      # still inherited

    def test_linkage_name_inherited(self):
        a = _abstract(DW_AT_linkage_name=b"_Z9fibonaccii")
        concrete = self._entries(a, _concrete(a))[0x90]
        assert concrete.linkage_name == "_Z9fibonaccii"

    def test_declaration_flag_is_not_inherited(self):
        """A definition completing a declaration via DW_AT_specification is
        a definition: it keeps its ranges and is not DECLARATION_ONLY."""
        decl = FakeDIE(
            0x20, DW_AT_name=b"helper", DW_AT_declaration=True,
            DW_AT_decl_file=1, DW_AT_decl_line=7,
        )
        defn = FakeDIE(
            0x30,
            DW_AT_specification=_attr(0x20, "DW_FORM_ref4"),
            DW_AT_low_pc=_attr(0x401000, "DW_FORM_addr"),
            DW_AT_high_pc=_attr(0x401010, "DW_FORM_addr"),
        )
        defn.refs["DW_AT_specification"] = decl
        by_off = self._entries(decl, defn)
        assert by_off[0x20].is_declaration is True
        assert by_off[0x20].ranges == []
        assert by_off[0x30].is_declaration is False
        assert by_off[0x30].name == "helper"
        assert by_off[0x30].decl_line == 7
        assert by_off[0x30].ranges == [AddressRange(0x401000, 0x401010)]

    def test_cross_cu_origin_does_not_lend_its_file_index(self):
        """DW_AT_decl_file indexes the *owning* CU's file table.  A file
        index taken from another CU would resolve to the wrong path, so it
        is left unresolved; name and line are CU-independent and inherited."""
        other_cu = SimpleNamespace(cu_offset=0x500)
        a = _abstract(offset=0x540)
        a.cu = other_cu
        c = _concrete(a)
        concrete = self._entries(c)[0x90]
        assert concrete.name == "fibonacci"
        assert concrete.decl_line == 4
        assert concrete.decl_file_index is None

    def test_nameless_without_origin_stays_nameless(self):
        lone = FakeDIE(
            0x90,
            DW_AT_low_pc=_attr(0x401200, "DW_FORM_addr"),
            DW_AT_high_pc=_attr(0x10, "DW_FORM_data8"),
        )
        entry = self._entries(lone)[0x90]
        assert entry.name is None
        assert entry.decl_line is None


# ═══════════════════════════════════════════════════════════════════════
#  Unit tests — DW_AT_ranges
# ═══════════════════════════════════════════════════════════════════════

class _FakeRangeLists:
    def __init__(self, entries=None, exc: Optional[BaseException] = None):
        self.entries = entries or []
        self.exc = exc
        self.calls: list = []

    def get_range_list_at_offset(self, offset, cu=None):
        self.calls.append((offset, cu))
        if self.exc is not None:
            raise self.exc
        return self.entries


def _ranges_die(offset=0xC):
    return FakeDIE(0x318, DW_AT_ranges=_attr(offset, "DW_FORM_sec_offset"))


def _dwarf(range_lists):
    return SimpleNamespace(range_lists=lambda: range_lists)


class TestNormalizeRangesLists:
    def test_cu_is_passed_to_pyelftools(self):
        rl = _FakeRangeLists([RangeEntry(12, 11, 0x401510, 0x4017F8, True)])
        cu = _fake_cu(0x0)
        _normalize_ranges(_ranges_die(0xC), cu, _dwarf(rl))
        assert rl.calls == [(0xC, cu)]

    def test_absolute_entries_are_not_rebased(self):
        """DW_RLE_start_end / start_length come back absolute.  The CU base
        must not be added again (latent while the CU base was 0)."""
        rl = _FakeRangeLists([
            RangeEntry(12, 11, 0x401510, 0x4017F8, True),
            RangeEntry(23, 10, 0x401070, 0x401078, True),
        ])
        cu = _fake_cu(0x0, low_pc=0x400000)
        assert _normalize_ranges(_ranges_die(), cu, _dwarf(rl)) == [
            AddressRange(0x401070, 0x401078),
            AddressRange(0x401510, 0x4017F8),
        ]

    def test_relative_entries_use_cu_base(self):
        rl = _FakeRangeLists([RangeEntry(0, 16, 0x10, 0x30, False)])
        cu = _fake_cu(0x0, low_pc=0x400000)
        assert _normalize_ranges(_ranges_die(), cu, _dwarf(rl)) == [
            AddressRange(0x400010, 0x400030),
        ]

    def test_base_address_entry_rebases_following_entries(self):
        rl = _FakeRangeLists([
            BaseAddressEntry(entry_offset=0, base_address=0x500000),
            RangeEntry(9, 3, 0x10, 0x30, False),
            RangeEntry(12, 9, 0x401070, 0x401078, True),
        ])
        cu = _fake_cu(0x0, low_pc=0x400000)
        assert _normalize_ranges(_ranges_die(), cu, _dwarf(rl)) == [
            AddressRange(0x401070, 0x401078),
            AddressRange(0x500010, 0x500030),
        ]

    def test_empty_absolute_entry_dropped(self):
        rl = _FakeRangeLists([RangeEntry(0, 3, 0x401000, 0x401000, True)])
        assert _normalize_ranges(_ranges_die(), _fake_cu(), _dwarf(rl)) == []

    def test_no_range_section(self):
        assert _normalize_ranges(_ranges_die(), _fake_cu(), _dwarf(None)) == []

    @pytest.mark.parametrize(
        "exc", [AssertionError(), KeyError("x"), ValueError("bad rnglist")],
    )
    def test_parse_failure_propagates(self, exc):
        """No blanket ``except``: an unreadable range list must not turn a
        function that exists into a quiet MISSING_RANGE reject."""
        rl = _FakeRangeLists(exc=exc)
        with pytest.raises(type(exc)):
            _normalize_ranges(_ranges_die(), _fake_cu(), _dwarf(rl))


# ═══════════════════════════════════════════════════════════════════════
#  Corpus tests — stored debug binaries (skipped when absent)
# ═══════════════════════════════════════════════════════════════════════

ARTIFACTS = (
    Path(os.environ.get("REFORGE_ARTIFACTS")
         or Path(__file__).resolve().parents[3] / "docker" / "local-files" / "artifacts")
    / "synthetic"
)

# Fields the abstract-origin fix is allowed to change in an oracle record.
_NAME_FIELDS = {
    "name", "linkage_name", "decl_file", "decl_line", "decl_column",
    "decl_missing_reason", "verdict", "reasons",
}


def _debug_binary(test_case: str, opt: str) -> Path:
    path = ARTIFACTS / test_case / opt / "debug" / "bin" / test_case
    if not path.is_file():
        pytest.skip(f"stored debug binary not available: {path}")
    return path


_ORACLE_CACHE: dict = {}


def _oracle(test_case: str, opt: str) -> List[dict]:
    """Run the oracle in memory (no output_dir) and return function dicts."""
    key = (test_case, opt)
    if key not in _ORACLE_CACHE:
        binary = _debug_binary(test_case, opt)
        report, functions = run_oracle(str(binary), output_dir=None)
        assert report.verdict == "ACCEPT", report.reasons
        _ORACLE_CACHE[key] = json.loads(functions.model_dump_json())["functions"]
    return _ORACLE_CACHE[key]


def _stored(test_case: str, opt: str) -> Dict[str, dict]:
    path = ARTIFACTS / test_case / opt / "debug" / "oracle" / "oracle_functions.json"
    if not path.is_file():
        pytest.skip(f"stored oracle output not available: {path}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {f["function_id"]: f for f in doc["functions"]}


class TestAbstractConcretePairOnStoredBinary:
    """t06_recursion_inline at -O2: ``fibonacci`` is inlined into its own
    recursion and kept out of line — an abstract and a concrete DIE."""

    def test_precondition_concrete_die_has_no_name_of_its_own(self):
        """Guards the test itself: the name really is only on the origin."""
        from oracle_dwarf.core.dwarf_loader import DwarfLoader

        binary = _debug_binary("t06_recursion_inline", "O2")
        found = []
        with DwarfLoader(str(binary)) as loader:
            for handle in loader.iter_cus():
                for die in fi._walk_dies(handle.cu.get_top_DIE()):
                    if die.tag != "DW_TAG_subprogram":
                        continue
                    if "DW_AT_abstract_origin" not in die.attributes:
                        continue
                    if "DW_AT_low_pc" not in die.attributes:
                        continue
                    origin = die.get_DIE_from_attribute("DW_AT_abstract_origin")
                    if origin.attributes["DW_AT_name"].value == b"fibonacci":
                        found.append(die)
        assert len(found) == 1
        concrete = found[0]
        assert "DW_AT_name" not in concrete.attributes
        assert "DW_AT_decl_line" not in concrete.attributes
        assert "DW_AT_decl_file" not in concrete.attributes

    def test_fibonacci_concrete_entry_inherits_name_and_declaration(self):
        funcs = _oracle("t06_recursion_inline", "O2")
        fib = [f for f in funcs if f["name"] == "fibonacci"]
        # Three DIEs carry the name: the prototype from recurse.h in the
        # CU of main.c, and the abstract + concrete instance in the CU of
        # math_recurse.c.
        prototypes = [f for f in fib if "DECLARATION_ONLY" in f["reasons"]]
        with_code = [f for f in fib if f["ranges"]]
        abstracts = [
            f for f in fib
            if not f["ranges"] and "DECLARATION_ONLY" not in f["reasons"]
        ]
        ids = [f["function_id"] for f in fib]
        assert len(fib) == 3, ids
        assert len(prototypes) == 1, ids
        assert len(with_code) == 1, ids
        assert len(abstracts) == 1, ids
        concrete, abstract = with_code[0], abstracts[0]

        # the prototype is declared elsewhere and is not the origin
        assert prototypes[0]["decl_file"].endswith("/recurse.h")
        assert prototypes[0]["cu_offset"] != concrete["cu_offset"]

        # abstract instance: no code -> REJECT, as before
        assert abstract["verdict"] == "REJECT"
        assert abstract["reasons"] == ["MISSING_RANGE"]

        # concrete instance: same identity, now usable ground truth
        assert concrete["function_id"] != abstract["function_id"]
        assert concrete["cu_offset"] == abstract["cu_offset"]
        assert concrete["decl_file"] == abstract["decl_file"]
        assert concrete["decl_file"].endswith("/math_recurse.c")
        assert concrete["decl_line"] == abstract["decl_line"] == 4
        assert concrete["decl_column"] == abstract["decl_column"] == 5
        assert concrete["decl_missing_reason"] is None
        assert concrete["verdict"] == "ACCEPT"
        assert "NAME_MISSING" not in concrete["reasons"]
        assert concrete["n_line_rows"] > 0

    @pytest.mark.parametrize("opt", ["O0", "O1", "O2", "O3"])
    def test_no_function_with_code_is_nameless(self, opt):
        """Every DIE of this program that owns machine code has a name."""
        funcs = _oracle("t06_recursion_inline", opt)
        nameless = [
            f["function_id"] for f in funcs
            if f["verdict"] != "REJECT" and not f["name"]
        ]
        assert nameless == []
        assert not any(
            "NAME_MISSING" in f["reasons"] for f in funcs
        )

    @pytest.mark.parametrize(
        "test_case,opt",
        [
            ("t06_recursion_inline", "O0"),
            ("t06_recursion_inline", "O2"),
            ("t01_crossfile_calls", "O3"),
            ("t09_string_format", "O2"),
        ],
    )
    def test_only_name_and_declaration_fields_change(self, test_case, opt):
        """Against the stored oracle output: ranges, line rows and dominant
        file are untouched for every function, and a record changes only
        if it used to be nameless."""
        stored = _stored(test_case, opt)
        new = {f["function_id"]: f for f in _oracle(test_case, opt)}
        assert set(new) == set(stored)
        for fid, f in new.items():
            old = stored[fid]
            changed = {k for k in f if k in old and f[k] != old[k]}
            assert changed <= _NAME_FIELDS, (fid, changed)
            if changed:
                assert old["name"] is None, (fid, changed)
                assert f["name"], (fid, changed)

    def test_O0_output_is_unchanged(self):
        """No inlining at -O0, so nothing may differ at all."""
        stored = _stored("t06_recursion_inline", "O0")
        new = {f["function_id"]: f for f in _oracle("t06_recursion_inline", "O0")}
        assert new == stored


class TestMultiRangeFunctionOnStoredBinary:
    """t09_string_format::format_int_array is split into a hot and a cold
    part at -O2/-O3 (DW_AT_ranges -> DWARF 5 .debug_rnglists).  It is the
    only multi-range function of the corpus and must be read identically by
    every supported pyelftools."""

    EXPECTED = {
        "O2": [("0x401070", "0x401078"), ("0x401510", "0x4017f8")],
        "O3": [("0x401070", "0x401078"), ("0x401510", "0x4018a8")],
    }

    @pytest.mark.parametrize("opt", ["O2", "O3"])
    def test_format_int_array_ranges(self, opt):
        funcs = _oracle("t09_string_format", opt)
        hits = [f for f in funcs if f["name"] == "format_int_array" and f["ranges"]]
        assert len(hits) == 1
        f = hits[0]
        assert [(r["low"], r["high"]) for r in f["ranges"]] == self.EXPECTED[opt]
        assert f["verdict"] == "ACCEPT"
        assert "MISSING_RANGE" not in f["reasons"]
        assert f["n_line_rows"] > 0

    @pytest.mark.parametrize("opt", ["O2", "O3"])
    def test_matches_stored_oracle_output(self, opt):
        stored = _stored("t09_string_format", opt)
        f = next(
            f for f in _oracle("t09_string_format", opt)
            if f["name"] == "format_int_array" and f["ranges"]
        )
        old = stored[f["function_id"]]
        for key in ("ranges", "n_line_rows", "line_rows", "dominant_file",
                    "dominant_file_ratio", "line_min", "line_max", "verdict"):
            assert f[key] == old[key], key

    def test_range_list_failure_rejects_the_binary_loudly(self, monkeypatch):
        """If pyelftools cannot read a range list the whole binary is
        reported as DWARF_PARSE_ERROR — never a per-function MISSING_RANGE
        that looks like a compiler decision."""
        binary = _debug_binary("t09_string_format", "O2")

        def boom(die, cu, dwarf):
            if "DW_AT_ranges" in die.attributes:
                raise AssertionError("simulated rnglists read failure")
            return _real(die, cu, dwarf)

        _real = fi._normalize_ranges
        monkeypatch.setattr(fi, "_normalize_ranges", boom)

        report, functions = run_oracle(str(binary), output_dir=None)
        assert report.verdict == "REJECT"
        assert report.reasons == ["DWARF_PARSE_ERROR"]
        assert functions.functions == []


# ═══════════════════════════════════════════════════════════════════════
#  Version string
# ═══════════════════════════════════════════════════════════════════════

class TestOracleVersionString:
    """``oracle_version`` identifies the generation of an oracle output.

    v0.1.2 = attribute inheritance + range lists read with their CU.  The
    published artifacts carry ``v0.1`` (v0.1.1 never changed the string).
    ``test_linespan.py`` asserts the same on a compiled fixture, but needs
    gcc; these do not.
    """

    def test_constant(self):
        from oracle_dwarf import ORACLE_VERSION, SCHEMA_VERSION

        assert ORACLE_VERSION == "v0.1.2"
        assert SCHEMA_VERSION == "0.3"

    def test_both_output_documents_carry_it(self):
        binary = _debug_binary("t06_recursion_inline", "O0")
        report, functions = run_oracle(str(binary), output_dir=None)
        assert report.oracle_version == "v0.1.2"
        assert functions.oracle_version == "v0.1.2"
        assert json.loads(report.model_dump_json())["oracle_version"] == "v0.1.2"
        assert json.loads(functions.model_dump_json())["oracle_version"] == "v0.1.2"

    def test_function_records_carry_no_version(self):
        """The version is document-level: per-function records are
        byte-comparable across versions (see test_O0_output_is_unchanged)."""
        funcs = _oracle("t06_recursion_inline", "O0")
        assert funcs and all("oracle_version" not in f for f in funcs)
