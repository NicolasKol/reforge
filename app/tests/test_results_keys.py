"""
test_results_keys — every post-hoc lookup is keyed on the binary as well.

``dwarf_function_id`` (``cu0x0:die0x94``) is a DIE offset: unique inside
one binary, repeated across the corpus.  The scorer used it as a global
key, so a prediction for ``t01::array_range`` could be scored against
``t02::run_arith_tests`` (or a libc prototype of a third program),
depending on set-iteration order, i.e. on ``PYTHONHASHSEED``.

These tests drive ``_build_gt_lookup``, ``_build_stable_key_lookup``, the
scoring endpoint and the batch / completed-ids endpoints with two (three)
test cases that share one id.  See ``conftest.py`` for the tree.
"""
from __future__ import annotations

import asyncio
import itertools
import json

import pandas as pd
import pytest
from fastapi import HTTPException

from data.loader import load_functions_with_decompiled
from data.schema import LLMResultRow

from .conftest import (
    results,
    MAIN_ID,
    NAMELESS_ID,
    SHARED_ID,
    T01,
    T02,
    T03,
    read_scored,
    result_row,
    write_results,
)

EXP = "exp_test_gold_O0"


def _rows_all_three():
    return [
        result_row(T01, SHARED_ID, "compute_array_range"),
        result_row(T02, SHARED_ID, "run_arithmetic_tests"),
        result_row(T03, MAIN_ID, "main"),
    ]


# ═══════════════════════════════════════════════════════════════════════════════
# _build_gt_lookup
# ═══════════════════════════════════════════════════════════════════════════════

class TestGroundTruthLookup:
    def test_same_id_in_two_test_cases_keeps_both_names(self, artifact_tree):
        gt = results._build_gt_lookup(_rows_all_three())
        assert gt[(T01, "O0", SHARED_ID)] == "array_range"
        assert gt[(T02, "O0", SHARED_ID)] == "run_arith_tests"
        assert gt[(T03, "O0", MAIN_ID)] == "main"

    def test_untiered_declaration_of_another_program_does_not_leak(self, artifact_tree):
        """t03's row with the shared id is a libc prototype.  It is a valid
        entry for *its* binary and must not answer for t01 or t02."""
        gt = results._build_gt_lookup(_rows_all_three())
        assert gt[(T03, "O0", SHARED_ID)] == "printf"
        assert {gt[(T01, "O0", SHARED_ID)], gt[(T02, "O0", SHARED_ID)]} == {
            "array_range", "run_arith_tests",
        }

    def test_key_is_the_triple_never_the_bare_id(self, artifact_tree):
        gt = results._build_gt_lookup(_rows_all_three())
        assert all(isinstance(k, tuple) and len(k) == 3 for k in gt)
        assert SHARED_ID not in gt

    def test_nameless_function_has_no_entry(self, artifact_tree):
        gt = results._build_gt_lookup(_rows_all_three())
        assert (T02, "O0", NAMELESS_ID) not in gt

    def test_result_is_independent_of_row_order(self, artifact_tree):
        """Old behaviour: last writer wins in set-iteration order."""
        rows = _rows_all_three()
        expected = results._build_gt_lookup(rows)
        for perm in itertools.permutations(rows):
            assert results._build_gt_lookup(list(perm)) == expected

    def test_combos_are_sorted(self):
        rows = [
            {"test_case": "t09", "opt": "O3"},
            {"test_case": "t01", "opt": "O2"},
            {"test_case": "t09", "opt": "O0"},
            {"test_case": "t01", "opt": "O2"},
            {"test_case": None, "opt": "O0"},
            {"test_case": "t05"},
        ]
        assert results._result_combos(rows) == [
            ("t01", "O2"), ("t09", "O0"), ("t09", "O3"),
        ]

    def test_fn_key(self):
        row = {"test_case": T01, "opt": "O0", "dwarf_function_id": SHARED_ID}
        assert results._fn_key(row) == (T01, "O0", SHARED_ID)
        assert results._fn_key({}) == ("", "", "")

    def test_unloadable_artifacts_raise(self, artifact_tree, monkeypatch):
        """A binary whose artifacts cannot be read is an error; it used to
        be logged and every prediction of it scored against ''."""
        def boom(**kwargs):
            raise OSError("joined_functions.jsonl unreadable")

        monkeypatch.setattr(results, "load_functions_with_decompiled", boom)
        with pytest.raises(OSError):
            results._build_gt_lookup(_rows_all_three())

    def test_conflicting_names_for_one_key_raise(self, artifact_tree, monkeypatch):
        def dup(**kwargs):
            return [
                {"dwarf_function_id": SHARED_ID, "dwarf_function_name": "a"},
                {"dwarf_function_id": SHARED_ID, "dwarf_function_name": "b"},
            ]

        monkeypatch.setattr(results, "load_functions_with_decompiled", dup)
        with pytest.raises(ValueError, match="ambiguous ground truth"):
            results._build_gt_lookup([result_row(T01, SHARED_ID, "x")])


# ═══════════════════════════════════════════════════════════════════════════════
# _build_stable_key_lookup
# ═══════════════════════════════════════════════════════════════════════════════

class TestStableKeyLookup:
    def test_each_test_case_gets_its_own_stable_key(self, artifact_tree):
        sk = results._build_stable_key_lookup(_rows_all_three())
        a = sk[(T01, "O0", SHARED_ID)]
        b = sk[(T02, "O0", SHARED_ID)]
        assert a["stable_key"] == (
            f"{T01}|/tmp/reforge_builds/{T01}/src/arrays.c|41|5|array_range"
        )
        assert b["stable_key"] == (
            f"{T02}|/tmp/reforge_builds/{T02}/src/arith.c|29|6|run_arith_tests"
        )
        assert a["stable_key"].split("|")[0] == T01
        assert b["stable_key"].split("|")[0] == T02

    def test_column_slot_is_filled(self, artifact_tree):
        """The loader used to drop ``decl_column``: every stored key has an
        empty slot (``…|29||run_arith_tests``).  New keys carry the column,
        so old and new ``scored_results.jsonl`` files never pair up."""
        sk = results._build_stable_key_lookup(_rows_all_three())
        for entry in sk.values():
            if entry["stable_key"].startswith("_unstable_"):
                continue
            parts = entry["stable_key"].split("|")
            assert len(parts) == 5
            assert parts[3] != "", entry["stable_key"]
            assert int(parts[3]) == entry["decl_column"]
        old_style = f"{T02}|/tmp/reforge_builds/{T02}/src/arith.c|29||run_arith_tests"
        assert sk[(T02, "O0", SHARED_ID)]["stable_key"] != old_style

    def test_same_recipe_as_metrics_merge_key(self, artifact_tree, joined_rows):
        """One recipe for cross-opt identity: the scorer's key equals the
        key ``data.metrics.compute_transitions`` builds for the same row
        (``tc|file|line|column|name_norm``)."""
        sk = results._build_stable_key_lookup(_rows_all_three())
        for tc, rows in joined_rows.items():
            for r in rows:
                if not r["dwarf_function_name"]:
                    continue
                df = pd.DataFrame([r])
                expected = (
                    df["test_case"].astype(str) + "|"
                    + df["decl_file"].fillna("").astype(str) + "|"
                    + df["decl_line"].fillna(-1).astype(int).astype(str) + "|"
                    + df["decl_column"].fillna(-1).astype(int).astype(str) + "|"
                    + df["dwarf_function_name_norm"].astype(str)
                ).iloc[0]
                key = (tc, "O0", r["dwarf_function_id"])
                assert sk[key]["stable_key"] == expected

    def test_missing_column_becomes_minus_one(self, artifact_tree, monkeypatch):
        def one(**kwargs):
            return [{
                "dwarf_function_id": SHARED_ID,
                "dwarf_function_name": "Helper ",
                "decl_file": "/src/a.c", "decl_line": 7, "decl_column": None,
            }]

        monkeypatch.setattr(results, "load_functions_with_decompiled", one)
        sk = results._build_stable_key_lookup([result_row(T01, SHARED_ID, "x")])
        assert sk[(T01, "O0", SHARED_ID)]["stable_key"] == f"{T01}|/src/a.c|7|-1|helper"

    def test_nameless_function_gets_unpairable_sentinel(self, artifact_tree):
        """No name / no declaration → a key that can never match another
        optimization level (and never the string 'None')."""
        rows = _rows_all_three() + [result_row(T02, NAMELESS_ID, "fib")]
        sk = results._build_stable_key_lookup(rows)
        key = sk[(T02, "O0", NAMELESS_ID)]["stable_key"]
        assert key == f"_unstable_{T02}_O0_{NAMELESS_ID}"
        assert "None" not in key

    def test_structure_metadata_is_populated(self, artifact_tree):
        """bb_count / cyclomatic live on the joined row (from cfg.jsonl),
        not in Ghidra's functions.jsonl; overlap_ratio is the alignment
        ratio.  All three were null on every published scored row."""
        entry = results._build_stable_key_lookup(_rows_all_three())[(T01, "O0", SHARED_ID)]
        assert entry["bb_count"] == 5
        assert entry["cyclomatic"] == 3
        assert entry["overlap_ratio"] == 0.97
        assert entry["loc_decompiled"] == 11     # Ghidra c_line_count wins
        assert entry["confidence_tier"] == "GOLD"
        assert entry["decl_column"] == 5

    def test_tier_is_per_test_case(self, artifact_tree):
        sk = results._build_stable_key_lookup(_rows_all_three())
        assert sk[(T01, "O0", SHARED_ID)]["confidence_tier"] == "GOLD"
        assert sk[(T03, "O0", SHARED_ID)]["confidence_tier"] == ""


# ═══════════════════════════════════════════════════════════════════════════════
# Loader pass-through used by both lookups
# ═══════════════════════════════════════════════════════════════════════════════

class TestLoaderPassThrough:
    def test_decl_column_and_structure_fields(self, artifact_tree):
        rows = load_functions_with_decompiled(
            T01, "O0", "stripped", artifacts_root=results.SYNTHETIC_ROOT,
        )
        assert len(rows) == 1
        r = rows[0]
        assert r["decl_column"] == 5
        assert r["cyclomatic"] == 3
        assert r["bb_count"] == 5
        assert r["overlap_ratio"] == 0.97
        assert r["pc_overlap_ratio"] == 1.0
        assert r["loc_decompiled"] == 11
        assert r["c_raw"].startswith("void FUN_")


# ═══════════════════════════════════════════════════════════════════════════════
# POST /results/{experiment_id}/score
# ═══════════════════════════════════════════════════════════════════════════════

class TestScoreEndpoint:
    def test_each_prediction_scored_against_its_own_binary(self, artifact_tree):
        write_results(artifact_tree, EXP, [
            result_row(T01, SHARED_ID, "array_range"),
            result_row(T02, SHARED_ID, "run_arith_tests"),
            result_row(T03, MAIN_ID, "main"),
        ])
        out = asyncio.run(results.score_results(EXP))
        assert out["scored"] == 3
        assert out["unscorable_no_ground_truth"] == 0
        assert out["exact_match_rate"] == 1.0
        assert out["mean_token_f1"] == 1.0

        scored = {(r["test_case"], r["dwarf_function_id"]): r
                  for r in read_scored(artifact_tree, EXP)}
        assert scored[(T01, SHARED_ID)]["ground_truth_name"] == "array_range"
        assert scored[(T02, SHARED_ID)]["ground_truth_name"] == "run_arith_tests"
        for (tc, _), r in scored.items():
            assert r["metadata"]["stable_key"].split("|")[0] == tc
            assert r["metadata"]["confidence_tier"] == "GOLD"
            assert r["metadata"]["cyclomatic"] == 3
            assert r["metadata"]["bb_count"] == 5
            assert r["metadata"]["overlap_ratio"] == 0.97

    def test_cross_scored_prediction_would_have_been_zero(self, artifact_tree):
        """Sanity of the scenario: against the other program's name the
        correct prediction scores 0 — the published failure mode."""
        from data.scoring import score_row

        assert score_row("array_range", "run_arith_tests").token_f1 == 0.0
        assert score_row("array_range", "array_range").token_f1 == 1.0

    def test_row_without_ground_truth_is_reported_not_scored(self, artifact_tree):
        """A tiered nameless function (legacy artifacts) must not become a
        Token-F1 = 0 row."""
        write_results(artifact_tree, EXP, [
            result_row(T02, SHARED_ID, "run_arith_tests"),
            result_row(T02, NAMELESS_ID, "fibonacci"),
        ])
        out = asyncio.run(results.score_results(EXP))
        assert out["scored"] == 1
        assert out["unscorable_no_ground_truth"] == 1

        scored = read_scored(artifact_tree, EXP)
        assert [r["dwarf_function_id"] for r in scored] == [SHARED_ID]
        assert all(r["ground_truth_name"] for r in scored)

    def test_only_unscorable_rows(self, artifact_tree):
        write_results(artifact_tree, EXP, [result_row(T02, NAMELESS_ID, "fib")])
        out = asyncio.run(results.score_results(EXP))
        assert out == {
            "status": "ok", "experiment_id": EXP,
            "scored": 0, "unscorable_no_ground_truth": 1,
        }

    def test_function_unknown_to_the_artifacts_is_unscorable(self, artifact_tree):
        write_results(artifact_tree, EXP, [
            result_row(T01, SHARED_ID, "array_range"),
            result_row(T01, "cu0x0:die0xdead", "ghost"),
        ])
        out = asyncio.run(results.score_results(EXP))
        assert (out["scored"], out["unscorable_no_ground_truth"]) == (1, 1)

    def test_other_opt_level_never_borrows_ground_truth(self, artifact_tree):
        """The same id at another optimization level is another DIE.  The
        tree has no -O3 rows, so the -O3 prediction has no ground truth; it
        must not be scored against the -O0 function of the same id."""
        write_results(artifact_tree, EXP, [
            result_row(T01, SHARED_ID, "array_range"),
            result_row(T01, SHARED_ID, "array_range", opt="O3"),
        ])
        out = asyncio.run(results.score_results(EXP))
        assert (out["scored"], out["unscorable_no_ground_truth"]) == (1, 1)
        scored = read_scored(artifact_tree, EXP)
        assert [r["opt"] for r in scored] == ["O0"]

    def test_scoring_is_deterministic(self, artifact_tree):
        rows = [
            result_row(T01, SHARED_ID, "compute_range"),
            result_row(T02, SHARED_ID, "run_tests"),
            result_row(T03, MAIN_ID, "entry_point"),
        ]
        write_results(artifact_tree, EXP, rows)
        asyncio.run(results.score_results(EXP))
        first = read_scored(artifact_tree, EXP)

        write_results(artifact_tree, EXP, list(reversed(rows)))
        asyncio.run(results.score_results(EXP))
        second = read_scored(artifact_tree, EXP)

        key = lambda r: (r["test_case"], r["dwarf_function_id"])  # noqa: E731
        assert sorted(first, key=key) == sorted(second, key=key)

    def test_no_results_is_404(self, artifact_tree):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(results.score_results("no_such_experiment"))
        assert exc.value.status_code == 404


# ═══════════════════════════════════════════════════════════════════════════════
# POST /results/batch  +  GET /results/{id}/completed-ids
# ═══════════════════════════════════════════════════════════════════════════════

class TestBatchAndCompletedIds:
    def _batch(self, rows):
        return asyncio.run(
            results.post_results_batch([LLMResultRow(**r) for r in rows])
        )

    def test_same_id_two_test_cases_both_stored(self, artifact_tree):
        from workers.llm.runner import _job_id

        rows = []
        for tc in (T01, T02):
            jid = _job_id(EXP, "run-1", SHARED_ID, "test/model",
                          "function_naming_v2_L0", 0.0, test_case=tc, opt="O0")
            rows.append(result_row(tc, SHARED_ID, "x", job_id=jid))
        assert rows[0]["job_id"] != rows[1]["job_id"]

        out = self._batch(rows)
        assert (out["rows_written"], out["rows_skipped"]) == (2, 0)
        stored = results._read_results_jsonl(EXP)
        assert sorted(r["test_case"] for r in stored) == [T01, T02]

    def test_legacy_job_id_drops_the_second_function(self, artifact_tree):
        """Documents the published loss: without the test case both rows
        get one job id and the batch endpoint discards the second."""
        from workers.llm.runner import _job_id

        legacy = _job_id(EXP, "run-1", SHARED_ID, "test/model",
                         "function_naming_v2_L0", 0.0)
        rows = [result_row(tc, SHARED_ID, "x", job_id=legacy) for tc in (T01, T02)]
        out = self._batch(rows)
        assert (out["rows_written"], out["rows_skipped"]) == (1, 1)

    def test_reposting_is_still_idempotent(self, artifact_tree):
        rows = [result_row(T01, SHARED_ID, "x"), result_row(T02, SHARED_ID, "y")]
        assert self._batch(rows)["rows_written"] == 2
        again = self._batch(rows)
        assert (again["rows_written"], again["rows_skipped"]) == (0, 2)
        # and after a restart (index rebuilt from disk)
        results._job_index.clear()
        again = self._batch(rows)
        assert (again["rows_written"], again["rows_skipped"]) == (0, 2)

    def test_completed_keys_distinguish_test_cases(self, artifact_tree):
        write_results(artifact_tree, EXP, [
            result_row(T01, SHARED_ID, "x"),
            result_row(T03, MAIN_ID, "y"),
            result_row(T02, SHARED_ID, "z", run_id="run-OTHER"),
        ])
        out = asyncio.run(results.get_completed_ids(EXP, run_id="run-1"))
        assert out["completed_keys"] == [[T01, SHARED_ID], [T03, MAIN_ID]]
        assert out["count"] == 2
        # the bare-id list is still sent for old clients ...
        assert out["completed_ids"] == sorted([SHARED_ID, MAIN_ID])
        # ... but cannot tell t01 from t02:
        assert [T02, SHARED_ID] not in out["completed_keys"]

    def test_completed_keys_are_json_and_sorted(self, artifact_tree):
        write_results(artifact_tree, EXP, [
            result_row(T03, MAIN_ID, "y"),
            result_row(T02, SHARED_ID, "z"),
            result_row(T01, SHARED_ID, "x"),
            result_row(T01, SHARED_ID, "x2", model="other/model"),
        ])
        out = asyncio.run(results.get_completed_ids(EXP, run_id="run-1"))
        assert json.loads(json.dumps(out)) == out
        assert out["completed_keys"] == sorted(out["completed_keys"])
        assert out["count"] == 3

    def test_no_results_yet(self, artifact_tree):
        out = asyncio.run(results.get_completed_ids("fresh_experiment", run_id="run-1"))
        assert out["completed_keys"] == []
        assert out["count"] == 0
