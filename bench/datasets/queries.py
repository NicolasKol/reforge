"""
Function records of the artifact tree: ground-truth identity joined with decompiled C, and dataset counts.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional


from targets.lab import artifacts
from bench.datasets.join_dataset import load_functions_with_decompiled, _load_jsonl
from bench.results.layout_v1 import discover_test_cases, joined_functions_path

log = logging.getLogger(__name__)


SYNTHETIC_ROOT = artifacts() / "synthetic"


def list_functions(
    test_case: Optional[str] = None,
    opt: str = "O0",
    variant: str = "stripped",
    tier: Optional[str] = None,
    limit: int = 500,
    offset: int = 0,
):
    """Return joined function records with decompiled C attached.

    Combines ``joined_functions.jsonl`` (DWARF ground truth) with
    ``ghidra_decompile/functions.jsonl`` (``c_raw``).
    """
    if test_case is None:
        # Discover all test cases and aggregate
        try:
            all_tc = discover_test_cases(SYNTHETIC_ROOT)
        except FileNotFoundError:
            raise LookupError(f"Artifacts root not found: {SYNTHETIC_ROOT}")
        all_rows: list = []
        for tc in all_tc:
            rows = load_functions_with_decompiled(
                tc, opt, variant, tier=tier, artifacts_root=SYNTHETIC_ROOT,
            )
            all_rows.extend(rows)
    else:
        all_rows = load_functions_with_decompiled(
            test_case, opt, variant, tier=tier, artifacts_root=SYNTHETIC_ROOT,
        )

    # Paginate
    page = all_rows[offset : offset + limit]
    return page


def get_function(
    dwarf_function_id: str,
    test_case: str,
    opt: str = "O0",
    variant: str = "stripped",
):
    """Look up a single function record by its DWARF function ID."""
    rows = load_functions_with_decompiled(
        test_case, opt, variant, artifacts_root=SYNTHETIC_ROOT,
    )
    for row in rows:
        if row.get("dwarf_function_id") == dwarf_function_id:
            return row

    raise LookupError(f"Function {dwarf_function_id} not found in {test_case}/{opt}/{variant}")


def dataset_summary(
    variant: str = "stripped",
):
    """Return per-test-case, per-opt counts grouped by confidence tier.

    Useful for experiment planning — shows how many GOLD / SILVER / BRONZE
    functions are available in each cell.
    """
    try:
        all_tc = discover_test_cases(SYNTHETIC_ROOT)
    except FileNotFoundError:
        raise LookupError(f"Artifacts root not found: {SYNTHETIC_ROOT}")

    opt_levels = ["O0", "O1", "O2", "O3"]
    summary: list = []

    for tc in all_tc:
        for opt in opt_levels:
            joined_path = joined_functions_path(
                SYNTHETIC_ROOT, tc, opt, variant,
            )
            rows = _load_jsonl(joined_path)
            if not rows:
                continue

            tier_counts: dict = {}
            for r in rows:
                t = r.get("confidence_tier", "") or "NONE"
                tier_counts[t] = tier_counts.get(t, 0) + 1

            summary.append({
                "test_case": tc,
                "opt": opt,
                "total": len(rows),
                **{f"n_{k.lower()}": v for k, v in sorted(tier_counts.items())},
            })

    return {"cells": summary, "total_cells": len(summary)}


# ═══════════════════════════════════════════════════════════════════════════════
# Experiment Configuration Endpoints
# ═══════════════════════════════════════════════════════════════════════════════


