"""
test_ghidra_inclusive_end — regression tests for the address-join interval.

``ExportDecompJsonl.java`` writes ``body_end_va = body.getMaxAddress()``:
the address of the LAST byte of the function body (inclusive).  DWARF
``[low_pc, high_pc)`` and the interval index are half-open.  The join used
to read the Ghidra end as exclusive, which

* cut one byte off every Ghidra function, so ``pc_overlap_ratio`` was
  ``(N-1)/N`` for an N-byte function and never 1.0 — every function of
  nine bytes or fewer fell below the 0.9 ``JOINED_STRONG`` threshold; and
* dropped one-byte functions (a lone ``ret``) from the index entirely.

All tests go through the real ``build_ghidra_function_table`` +
``join_dwarf_to_ghidra`` path with raw rows shaped like the exporter's.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import pytest

from join_oracles_to_ghidra_decompile.core.address_join import (
    join_dwarf_to_ghidra,
)
from join_oracles_to_ghidra_decompile.core.build_context import BuildContext
from join_oracles_to_ghidra_decompile.core.diagnostics import (
    build_joined_function_rows,
)
from join_oracles_to_ghidra_decompile.core.function_table import (
    apply_eligibility,
    build_dwarf_function_table,
    build_ghidra_function_table,
)
from join_oracles_to_ghidra_decompile.core.invariants import check_invariants
from join_oracles_to_ghidra_decompile.policy.profile import (
    JoinOraclesGhidraProfile,
)

from .conftest import TEST_SHA256


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════

def _oracle_func(fid: str, name: str, low: int, high: int) -> dict:
    """ACCEPT oracle entry with one half-open DWARF range ``[low, high)``."""
    return {
        "function_id": fid,
        "name": name,
        "linkage_name": None,
        "decl_file": "/src/s.c",
        "decl_line": 1,
        "decl_column": 1,
        "comp_dir": "/build",
        "cu_id": "cu0",
        "ranges": [{"low": hex(low), "high": hex(high)}],
        "verdict": "ACCEPT",
        "reasons": [],
        "dominant_file": "/src/s.c",
        "dominant_file_ratio": 1.0,
        "n_line_rows": 2,
        "line_rows": [],
        "file_row_counts": {},
    }


def _unique_match(fid: str, name: str) -> dict:
    """Alignment pair: unique MATCH with full line overlap."""
    return {
        "dwarf_function_id": fid,
        "dwarf_function_name": name,
        "dwarf_verdict": "ACCEPT",
        "overlap_count": 2,
        "total_count": 2,
        "overlap_ratio": 1.0,
        "gap_count": 0,
        "verdict": "MATCH",
        "reasons": ["UNIQUE_BEST"],
        "candidates": [{
            "ts_func_id": f"s.c.i:{name}",
            "tu_path": "s.c.i",
            "function_name": name,
            "context_hash": "ctx",
            "overlap_count": 2,
            "overlap_ratio": 1.0,
            "gap_count": 0,
        }],
    }


def _ghidra_func(start: int, last_byte: int, name: str = "FUN") -> dict:
    """Raw Ghidra row.  ``last_byte`` is ``getMaxAddress()`` (inclusive)."""
    return {
        "binary_id": TEST_SHA256,
        "function_id": f"{TEST_SHA256}:{start}",
        "entry_va": start,
        "entry_hex": hex(start),
        "name": name,
        "namespace": None,
        "body_start_va": start,
        "body_end_va": last_byte,
        "size_bytes": last_byte - start + 1,
        "is_external_block": False,
        "is_thunk": False,
        "is_import": False,
        "section_hint": ".text",
        "decompile_status": "OK",
        "c_raw": f"void {name}(void) {{ return; }}\n",
        "warnings": [],
        "warnings_raw": [],
        "verdict": "OK",
        "is_plt_or_stub": False,
        "is_init_fini_aux": False,
        "is_compiler_aux": False,
        "is_library_like": False,
        "asm_insn_count": 1,
        "c_line_count": 1,
        "insn_to_c_ratio": 1.0,
        "temp_var_count": 0,
        "fat_function_flag": False,
    }


_CTX = BuildContext(
    binary_sha256=TEST_SHA256,
    job_id="test",
    test_case="test",
    opt="O1",
    variant="debug",
    builder_profile_id="test",
    ghidra_binary_sha256=TEST_SHA256,
    ghidra_variant="stripped",
)


def _join(
    dwarf: List[Tuple[str, str, int, int]],
    ghidra: List[Tuple[int, int, str]],
):
    """Run stages 1-3 (+ row building).

    ``dwarf``  — ``(function_id, name, low, high)`` with half-open ranges.
    ``ghidra`` — ``(start, last_byte, name)`` with inclusive ends.

    Returns ``(results_by_name, rows_by_name)``.
    """
    profile = JoinOraclesGhidraProfile.v1()
    oracle = {
        "binary_sha256": TEST_SHA256,
        "functions": [_oracle_func(*d) for d in dwarf],
    }
    alignment = {
        "binary_sha256": TEST_SHA256,
        "pairs": [_unique_match(d[0], d[1]) for d in dwarf],
        "non_targets": [],
    }
    dwarf_table = build_dwarf_function_table(oracle, alignment)
    apply_eligibility(dwarf_table, profile.aux_function_names)
    ghidra_table, index = build_ghidra_function_table(
        [_ghidra_func(*g) for g in ghidra], [], [],
    )
    results = join_dwarf_to_ghidra(dwarf_table, ghidra_table, index, profile)
    rows = build_joined_function_rows(results, _CTX, profile)
    return (
        {r.dwarf.name: r for r in results},
        {r.dwarf_function_name: r for r in rows},
    )


# ═══════════════════════════════════════════════════════════════════════════════
# Exact matches of small functions
# ═══════════════════════════════════════════════════════════════════════════════

class TestSmallFunctionExactMatch:
    """A Ghidra body that equals the DWARF range must join at ratio 1.0."""

    def test_one_byte_body_joined_strong(self):
        """``void idle_exit(void) {}`` at -O1 is a single ``ret``.

        DWARF [0x401126, 0x401127); Ghidra min == max == 0x401126.
        Exclusive reading: empty interval → NO_MATCH, no tier.
        """
        results, rows = _join(
            [("cu0:0x100", "idle_exit", 0x401126, 0x401127)],
            [(0x401126, 0x401126, "FUN_00401126")],
        )
        r = results["idle_exit"]
        assert r.match_kind == "JOINED_STRONG"
        assert r.pc_overlap_bytes == 1
        assert r.pc_overlap_ratio == 1.0
        assert r.ghidra_entry_va == 0x401126
        assert r.join_warnings == []
        assert rows["idle_exit"].confidence_tier == "GOLD"

    def test_eight_byte_body_joined_strong(self):
        """``get_idle_state`` at -O1 is eight bytes.

        DWARF [0x401130, 0x401138); Ghidra 0x401130..0x401137.
        Exclusive reading: 7/8 = 0.875 < 0.9 → JOINED_WEAK → BRONZE.
        """
        results, rows = _join(
            [("cu0:0x200", "get_idle_state", 0x401130, 0x401138)],
            [(0x401130, 0x401137, "FUN_00401130")],
        )
        r = results["get_idle_state"]
        assert r.match_kind == "JOINED_STRONG"
        assert r.pc_overlap_bytes == 8
        assert r.pc_overlap_ratio == 1.0
        assert rows["get_idle_state"].is_high_confidence is True
        assert rows["get_idle_state"].confidence_tier == "GOLD"

    @pytest.mark.parametrize("size", [1, 2, 3, 5, 8, 9, 10, 11, 64, 4096])
    def test_exact_body_is_full_overlap_for_any_size(self, size):
        """The ratio of an exact match must not depend on function size."""
        low = 0x402000
        results, _ = _join(
            [("cu0:0x300", "f", low, low + size)],
            [(low, low + size - 1, "FUN_f")],
        )
        r = results["f"]
        assert r.pc_overlap_bytes == size
        assert r.pc_overlap_ratio == 1.0
        assert r.match_kind == "JOINED_STRONG"


# ═══════════════════════════════════════════════════════════════════════════════
# Neighbours: the extra byte must not leak into the next function
# ═══════════════════════════════════════════════════════════════════════════════

class TestAdjacentFunctions:
    """Back-to-back functions share no byte under the half-open index."""

    def test_adjacent_one_byte_functions_each_match_their_own(self):
        """Three consecutive one-byte functions (t12 ``*_exit`` at -O1 are
        laid out like this, with padding; here without, the hardest case)."""
        results, rows = _join(
            [
                ("cu0:0x10", "a_exit", 0x1000, 0x1001),
                ("cu0:0x20", "b_exit", 0x1001, 0x1002),
                ("cu0:0x30", "c_exit", 0x1002, 0x1003),
            ],
            [
                (0x1000, 0x1000, "FUN_a"),
                (0x1001, 0x1001, "FUN_b"),
                (0x1002, 0x1002, "FUN_c"),
            ],
        )
        for name, entry in (("a_exit", 0x1000), ("b_exit", 0x1001), ("c_exit", 0x1002)):
            r = results[name]
            assert r.match_kind == "JOINED_STRONG", name
            assert r.pc_overlap_ratio == 1.0, name
            assert r.ghidra_entry_va == entry, name
            assert r.n_near_ties == 0, name
            assert rows[name].n_dwarf_funcs_per_ghidra_func == 1, name

    def test_eight_byte_function_followed_by_one_byte_function(self):
        results, _ = _join(
            [
                ("cu0:0x10", "getter", 0x2000, 0x2008),
                ("cu0:0x20", "stub", 0x2008, 0x2009),
            ],
            [
                (0x2000, 0x2007, "FUN_getter"),
                (0x2008, 0x2008, "FUN_stub"),
            ],
        )
        assert results["getter"].ghidra_entry_va == 0x2000
        assert results["getter"].pc_overlap_bytes == 8
        assert results["getter"].n_near_ties == 0
        assert results["stub"].ghidra_entry_va == 0x2008
        assert results["stub"].pc_overlap_bytes == 1
        assert results["stub"].n_near_ties == 0

    def test_ghidra_body_one_byte_short_is_not_full_overlap(self):
        """A Ghidra body that really is one byte short of an eight-byte
        DWARF range still reports 7/8 — the fix restores a byte, it does
        not round up."""
        results, _ = _join(
            [("cu0:0x10", "f", 0x3000, 0x3008)],
            [(0x3000, 0x3006, "FUN_f")],
        )
        r = results["f"]
        assert r.pc_overlap_bytes == 7
        assert r.pc_overlap_ratio == pytest.approx(0.875)
        assert r.match_kind == "JOINED_WEAK"


# ═══════════════════════════════════════════════════════════════════════════════
# Invariant: a binary must contain at least one fully covered function
# ═══════════════════════════════════════════════════════════════════════════════

class TestExactOverlapInvariant:
    """``exact_pc_overlap_exists`` — the artifact-level symptom of the bug
    was that no joined row in any of the 60 binaries had ratio 1.0."""

    def test_exact_join_passes(self):
        _, rows = _join(
            [
                ("cu0:0x10", "getter", 0x2000, 0x2008),
                ("cu0:0x20", "big", 0x2010, 0x2110),
            ],
            [
                (0x2000, 0x2007, "FUN_getter"),
                (0x2010, 0x210F, "FUN_big"),
            ],
        )
        assert check_invariants(list(rows.values())) == []

    def test_every_row_one_byte_short_is_flagged(self):
        """Every Ghidra body stops one byte before the end of its DWARF
        range — what the old exclusive reading produced for all functions.
        No row is fully covered, so the binary is flagged."""
        _, rows = _join(
            [
                ("cu0:0x10", "f", 0x2000, 0x2040),
                ("cu0:0x20", "g", 0x2040, 0x20C0),
            ],
            [
                (0x2000, 0x203E, "FUN_f"),
                (0x2040, 0x20BE, "FUN_g"),
            ],
        )
        violations = check_invariants(list(rows.values()))
        flagged = [v for v in violations if v["check"] == "exact_pc_overlap_exists"]
        assert len(flagged) == 1
        assert flagged[0]["n_joined"] == 2
        assert flagged[0]["max_pc_overlap_ratio"] < 1.0

    def test_one_fully_covered_row_is_enough(self):
        """Partial overlaps are legitimate (cold splits, merged bodies);
        only their being universal is suspicious."""
        _, rows = _join(
            [
                ("cu0:0x10", "f", 0x2000, 0x2040),
                ("cu0:0x20", "g", 0x2040, 0x20C0),
            ],
            [
                (0x2000, 0x203F, "FUN_f"),
                (0x2040, 0x20A0, "FUN_g"),
            ],
        )
        violations = check_invariants(list(rows.values()))
        assert [v for v in violations if v["check"] == "exact_pc_overlap_exists"] == []

    def test_no_joined_rows_is_not_a_violation(self):
        """A binary where nothing joins has nothing to compare."""
        _, rows = _join(
            [("cu0:0x10", "f", 0x2000, 0x2040)],
            [(0x9000, 0x903F, "FUN_elsewhere")],
        )
        assert rows["f"].ghidra_match_kind == "NO_MATCH"
        violations = check_invariants(list(rows.values()))
        assert [v for v in violations if v["check"] == "exact_pc_overlap_exists"] == []
