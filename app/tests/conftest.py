"""
Fixtures for the results-router tests.

A miniature artifact tree is written to ``tmp_path`` and the router's
module-level roots are pointed at it.  No real artifact, no network and no
model call is involved.

The tree reproduces the collision that corrupted the published scores:
``dwarf_function_id`` is a DIE offset (``cu0x0:die0x94``) and repeats
across binaries — here in three test cases at -O0:

=========================  ================  =====  ==========================
test case                  function          tier   note
=========================  ================  =====  ==========================
t01_crossfile_calls        array_range       GOLD
t02_shared_header_macros   run_arith_tests   GOLD   same id as t01
t03_header_dominant        printf            (none) same id, a libc prototype
t03_header_dominant        main              GOLD   id ``cu0x0:die0x1a0``
t02_shared_header_macros   (nameless)        BRONZE legacy row without a name
=========================  ================  =====  ==========================
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

from data import paths


def _load_results_router():
    """Load ``app/routers/results.py`` as a stand-alone module.

    ``import app.routers`` executes the package ``__init__``, which imports
    every router: the builder router needs psycopg2 and redis, the Ghidra
    router needs the worker packages at top level as in the API image.
    None of that is under test here.  ``results.py`` itself only uses
    absolute imports (``app.config``, ``data.*``), so it loads cleanly on
    its own under a private module name.
    """
    name = "reforge_results_router_under_test"
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).resolve().parents[1] / "routers" / "results.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


results = _load_results_router()

SHARED_ID = "cu0x0:die0x94"
MAIN_ID = "cu0x0:die0x1a0"
NAMELESS_ID = "cu0x5e7:die0x792"

T01 = "t01_crossfile_calls"
T02 = "t02_shared_header_macros"
T03 = "t03_header_dominant"


def _joined_row(
    test_case: str,
    fid: str,
    name,
    *,
    tier: str,
    decl_file,
    decl_line,
    decl_column,
    entry_va: int,
    opt: str = "O0",
) -> Dict[str, Any]:
    return {
        "test_case": test_case,
        "opt": opt,
        "variant": "debug",
        "dwarf_function_id": fid,
        "dwarf_function_name": name,
        "dwarf_function_name_norm": name.strip().lower() if name else None,
        "decl_file": decl_file,
        "decl_line": decl_line,
        "decl_column": decl_column,
        "ghidra_func_id": f"sha-{test_case}:{entry_va}",
        "ghidra_entry_va": entry_va,
        "ghidra_name": f"FUN_{entry_va:08x}",
        "ghidra_match_kind": "JOINED_STRONG" if tier else "NO_RANGE",
        "confidence_tier": tier,
        "quality_weight": 1.0 if tier == "GOLD" else 0.0,
        "align_overlap_ratio": 0.97 if tier == "GOLD" else None,
        "pc_overlap_ratio": 1.0 if tier else 0.0,
        "is_high_confidence": tier == "GOLD",
        "eligible_for_gold": tier == "GOLD",
        "decompile_status": "OK",
        "loc_decompiled": 14,
        "cyclomatic": 3,
        "bb_count": 5,
    }


def _ghidra_row(joined: Dict[str, Any]) -> Dict[str, Any]:
    # functions.jsonl has c_line_count but neither cyclomatic nor bb_count
    return {
        "function_id": joined["ghidra_func_id"],
        "entry_va": joined["ghidra_entry_va"],
        "c_raw": f"void {joined['ghidra_name']}(void) {{ return; }}\n",
        "decompile_status": "OK",
        "c_line_count": 11,
    }


def _write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


@pytest.fixture
def joined_rows() -> Dict[str, List[Dict[str, Any]]]:
    src = "/tmp/reforge_builds"
    return {
        T01: [
            _joined_row(
                T01, SHARED_ID, "array_range", tier="GOLD",
                decl_file=f"{src}/{T01}/src/arrays.c",
                decl_line=41, decl_column=5, entry_va=0x401196,
            ),
        ],
        T02: [
            _joined_row(
                T02, SHARED_ID, "run_arith_tests", tier="GOLD",
                decl_file=f"{src}/{T02}/src/arith.c",
                decl_line=29, decl_column=6, entry_va=0x4011C6,
            ),
            _joined_row(
                T02, NAMELESS_ID, None, tier="BRONZE",
                decl_file=None, decl_line=None, decl_column=None,
                entry_va=0x4013C0,
            ),
        ],
        T03: [
            _joined_row(
                T03, SHARED_ID, "printf", tier="",
                decl_file="/usr/include/stdio.h",
                decl_line=363, decl_column=12, entry_va=0x401030,
            ),
            _joined_row(
                T03, MAIN_ID, "main", tier="GOLD",
                decl_file=f"{src}/{T03}/src/main.c",
                decl_line=12, decl_column=5, entry_va=0x401146,
            ),
        ],
    }


@pytest.fixture
def artifact_tree(tmp_path, monkeypatch, joined_rows) -> Path:
    """Write the mini tree and point the results router at it."""
    root = tmp_path / "artifacts"
    synthetic = root / "synthetic"
    for tc, rows in joined_rows.items():
        _write_jsonl(
            paths.joined_functions_path(synthetic, tc, "O0", "stripped"), rows,
        )
        _write_jsonl(
            paths.ghidra_functions_path(synthetic, tc, "O0", "stripped"),
            [_ghidra_row(r) for r in rows],
        )

    monkeypatch.setattr(results, "SYNTHETIC_ROOT", synthetic)
    monkeypatch.setattr(results, "RESULTS_ROOT", root / "results" / "llm")
    monkeypatch.setattr(results, "RUNS_ROOT", root / "results" / "runs")
    monkeypatch.setattr(results, "_job_index", {})
    return root


def result_row(
    test_case: str,
    fid: str,
    predicted: str,
    *,
    experiment_id: str = "exp_test_gold_O0",
    run_id: str = "run-1",
    job_id: str | None = None,
    opt: str = "O0",
    model: str = "test/model",
) -> Dict[str, Any]:
    """A result row as the runner posts it (no ground truth)."""
    return {
        "experiment_id": experiment_id,
        "run_id": run_id,
        "job_id": job_id or f"job-{test_case}-{fid}-{model}",
        "timestamp": "2026-02-20T10:00:00+00:00",
        "test_case": test_case,
        "opt": opt,
        "dwarf_function_id": fid,
        "ghidra_func_id": None,
        "model": model,
        "prompt_template_id": "function_naming_v2_L0",
        "temperature": 0.0,
        "prompt_text": "…",
        "response_text": predicted,
        "predicted_name": predicted,
        "ground_truth_name": None,
        "metadata": {"metadata_mode": "STRICT", "context_level": "L0"},
    }


def write_results(root: Path, experiment_id: str, rows: List[Dict[str, Any]]) -> Path:
    path = root / "results" / "llm" / experiment_id / "results.jsonl"
    _write_jsonl(path, rows)
    return path


def read_scored(root: Path, experiment_id: str) -> List[Dict[str, Any]]:
    path = root / "results" / "llm" / experiment_id / "scored_results.jsonl"
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]
