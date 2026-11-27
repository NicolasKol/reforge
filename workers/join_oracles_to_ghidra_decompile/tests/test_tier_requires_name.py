"""
test_tier_requires_name — a confidence tier implies a ground-truth name.

A tier (GOLD / SILVER / BRONZE) is what admits a function into an LLM
naming experiment.  A function without ``dwarf_function_name`` cannot be
scored: the scorer would compare the prediction with an empty string and
record Token F1 = 0 by construction.  The published artifacts contained
37 such rows (concrete out-of-line instances whose name lives on the
abstract DIE); the oracle now inherits the name, and this guard makes
sure a nameless function can never be tiered again, whatever the cause.
"""
from __future__ import annotations

import pytest

from join_oracles_to_ghidra_decompile.core.address_join import (
    join_dwarf_to_ghidra,
)
from join_oracles_to_ghidra_decompile.core.build_context import BuildContext
from join_oracles_to_ghidra_decompile.core.diagnostics import (
    _assign_confidence_tier,
    build_joined_function_rows,
)
from join_oracles_to_ghidra_decompile.core.function_table import (
    apply_eligibility,
    build_dwarf_function_table,
    build_ghidra_function_table,
)
from join_oracles_to_ghidra_decompile.core.invariants import check_invariants
from join_oracles_to_ghidra_decompile.io.schema import JoinedFunctionRow
from join_oracles_to_ghidra_decompile.policy.profile import (
    JoinOraclesGhidraProfile,
)

from .conftest import TEST_SHA256


_CTX = BuildContext(
    binary_sha256=TEST_SHA256,
    job_id="test",
    test_case="test",
    opt="O2",
    variant="debug",
    builder_profile_id="test",
    ghidra_binary_sha256=TEST_SHA256,
    ghidra_variant="stripped",
)


def _rows_for(oracle_func: dict) -> list[JoinedFunctionRow]:
    """Join one oracle function against a Ghidra body that matches it exactly."""
    profile = JoinOraclesGhidraProfile.v1()
    low = int(oracle_func["ranges"][0]["low"], 16)
    high = int(oracle_func["ranges"][0]["high"], 16)
    ghidra = [{
        "binary_id": TEST_SHA256,
        "function_id": f"{TEST_SHA256}:{low}",
        "entry_va": low,
        "name": "FUN_x",
        "body_start_va": low,
        "body_end_va": high - 1,
        "size_bytes": high - low,
        "is_external_block": False,
        "is_thunk": False,
        "is_import": False,
        "decompile_status": "OK",
        "c_raw": "void FUN_x(void) { return; }\n",
        "warnings": [],
        "verdict": "OK",
        "is_plt_or_stub": False,
        "c_line_count": 1,
    }]
    dwarf_table = build_dwarf_function_table(
        {"binary_sha256": TEST_SHA256, "functions": [oracle_func]},
        {"binary_sha256": TEST_SHA256, "pairs": [], "non_targets": []},
    )
    apply_eligibility(dwarf_table, profile.aux_function_names)
    ghidra_table, index = build_ghidra_function_table(ghidra, [], [])
    results = join_dwarf_to_ghidra(dwarf_table, ghidra_table, index, profile)
    return build_joined_function_rows(results, _CTX, profile)


def _concrete_instance(name, linkage_name=None) -> dict:
    """Oracle entry shaped like a concrete out-of-line instance: it has an
    address range and line rows; ``name`` is whatever the oracle resolved."""
    return {
        "function_id": "cu0x0:die0x2a1",
        "name": name,
        "linkage_name": linkage_name,
        "decl_file": "/src/math_recurse.c" if name else None,
        "decl_line": 12 if name else None,
        "decl_column": 5 if name else None,
        "comp_dir": "/build",
        "cu_id": "cu0x0",
        "ranges": [{"low": "0x401200", "high": "0x401260"}],
        "verdict": "ACCEPT" if name else "WARN",
        "reasons": [] if name else ["NAME_MISSING"],
        "dominant_file": "/src/math_recurse.c",
        "dominant_file_ratio": 1.0,
        "n_line_rows": 6,
        "line_rows": [],
        "file_row_counts": {},
    }


class TestAssignConfidenceTierNameGuard:
    """Unit level: ``has_name=False`` wins over every other input."""

    @pytest.mark.parametrize(
        "hc,match_kind,eligible",
        [
            (True, "JOINED_STRONG", True),     # would be GOLD
            (False, "JOINED_STRONG", True),    # would be SILVER
            (False, "JOINED_STRONG", False),   # would be BRONZE
            (False, "JOINED_WEAK", False),     # would be BRONZE
            (False, "NO_MATCH", False),
        ],
    )
    def test_no_name_no_tier(self, hc, match_kind, eligible):
        assert _assign_confidence_tier(
            hc=hc, match_kind=match_kind, eligible_for_gold=eligible,
            has_name=False,
        ) == ""

    def test_default_keeps_old_behaviour_for_named_functions(self):
        assert _assign_confidence_tier(
            hc=False, match_kind="JOINED_WEAK", eligible_for_gold=False,
        ) == "BRONZE"
        assert _assign_confidence_tier(
            hc=False, match_kind="JOINED_WEAK", eligible_for_gold=False,
            has_name=True,
        ) == "BRONZE"


class TestTieredImpliesNamed:
    """Through ``build_joined_function_rows``."""

    def test_nameless_strong_join_gets_no_tier(self):
        """The published failure: nameless WARN function, perfect address
        join → used to be BRONZE and was sent to the models."""
        rows = _rows_for(_concrete_instance(None))
        assert len(rows) == 1
        r = rows[0]
        assert r.ghidra_match_kind == "JOINED_STRONG"
        assert r.pc_overlap_ratio == 1.0
        assert r.dwarf_function_name is None
        assert r.confidence_tier == ""
        assert r.is_high_confidence is False
        assert check_invariants(rows) == []

    @pytest.mark.parametrize("blank", ["", "   ", "\t"])
    def test_blank_name_gets_no_tier(self, blank):
        rows = _rows_for(_concrete_instance(None) | {"name": blank})
        assert rows[0].confidence_tier == ""

    def test_named_function_keeps_its_tier(self):
        """Same function once the oracle inherits the name from the
        abstract DIE: ACCEPT, strong join, no alignment pair → SILVER."""
        rows = _rows_for(_concrete_instance("fibonacci"))
        r = rows[0]
        assert r.dwarf_function_name == "fibonacci"
        assert r.confidence_tier == "SILVER"

    def test_linkage_name_counts_as_a_name(self):
        """The function table falls back to ``linkage_name``; such a row
        has something to score against and keeps its tier."""
        rows = _rows_for(
            _concrete_instance(None, linkage_name="_Z9fibonaccii")
            | {"verdict": "ACCEPT", "reasons": []}
        )
        assert rows[0].dwarf_function_name == "_Z9fibonaccii"
        assert rows[0].confidence_tier == "SILVER"

    def test_every_tiered_fixture_row_is_named(
        self, oracle_functions, alignment_pairs,
        ghidra_functions, ghidra_cfg, ghidra_variables,
    ):
        profile = JoinOraclesGhidraProfile.v1()
        dwarf_table = build_dwarf_function_table(oracle_functions, alignment_pairs)
        apply_eligibility(dwarf_table, profile.aux_function_names)
        ghidra_table, index = build_ghidra_function_table(
            ghidra_functions, ghidra_cfg, ghidra_variables,
        )
        results = join_dwarf_to_ghidra(dwarf_table, ghidra_table, index, profile)
        rows = build_joined_function_rows(results, _CTX, profile)
        tiered = [r for r in rows if r.confidence_tier]
        assert tiered, "fixture should contain tiered rows"
        assert all((r.dwarf_function_name or "").strip() for r in tiered)


class TestTierImpliesNameInvariant:
    """``tier_implies_name`` catches a tiered nameless row however it arose
    (e.g. rows written by an older joiner)."""

    def _row(self, **kw) -> JoinedFunctionRow:
        defaults = dict(
            binary_sha256=TEST_SHA256,
            job_id="j1",
            test_case="tc",
            opt="O2",
            variant="debug",
            builder_profile_id="p1",
            dwarf_function_id="cu0x0:die0x2a1",
            dwarf_function_name="fibonacci",
            confidence_tier="GOLD",
        )
        defaults.update(kw)
        return JoinedFunctionRow(**defaults)

    def test_named_tiered_row_passes(self):
        assert check_invariants([self._row()]) == []

    def test_untiered_nameless_row_passes(self):
        row = self._row(dwarf_function_name=None, confidence_tier="")
        assert check_invariants([row]) == []

    @pytest.mark.parametrize("tier", ["GOLD", "SILVER", "BRONZE"])
    @pytest.mark.parametrize("name", [None, "", "  "])
    def test_tiered_nameless_row_is_flagged(self, tier, name):
        row = self._row(dwarf_function_name=name, confidence_tier=tier)
        violations = check_invariants([row])
        assert [v["check"] for v in violations] == ["tier_implies_name"]
        assert violations[0]["ids"] == ["cu0x0:die0x2a1"]
