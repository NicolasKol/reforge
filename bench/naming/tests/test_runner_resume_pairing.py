"""
test_runner_resume_pairing — the LLM runner and the results store agree on
what "already completed" means.

The runner resumes a run by asking the store for the completed keys and
skipping what comes back.  Both sides used the bare ``dwarf_function_id``;
both now use ``(test_case, dwarf_function_id)``:

* a runner keyed on the bare id  → a function is skipped as soon as *another*
  test case has completed the same DIE offset;
* a store that answers with bare ids only → nothing is ever skipped: every
  stored call is repeated and paid for again.

The real ``run_experiment`` (``dry_run=True``: no model call, no API key)
is run against the real results store on a miniature artifact tree.
Only the experiment registry and the function listing are stubbed.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List

import pytest

from bench.naming import runner
from bench.naming.records import LLMResultRow
from bench.naming.runner import _job_id

from .conftest import MAIN_ID, SHARED_ID, T01, T02, T03, results, result_row

EXP = "exp_test_gold_O0"
RUN = "run-1"
MODEL = "test/model"
TEMPLATE = "function_naming_v2_L0"

# What the function listing would return for this experiment.
FUNCTIONS = [
    {"test_case": T01, "opt": "O0", "dwarf_function_id": SHARED_ID, "c_raw": "void a(void){}"},
    {"test_case": T02, "opt": "O0", "dwarf_function_id": SHARED_ID, "c_raw": "void b(void){}"},
    {"test_case": T03, "opt": "O0", "dwarf_function_id": MAIN_ID, "c_raw": "int c(void){return 0;}"},
]


def _experiment(experiment_id: str) -> Dict[str, Any]:
    return {
        "id": experiment_id, "model": MODEL, "temperature": 0.0,
        "prompt_template_id": TEMPLATE, "opt": "O0", "tier": "GOLD",
        "metadata_mode": "STRICT", "context_level": "L0",
        "limit": 0, "top_k": 1,
    }


def _legacy_completed_ids(experiment_id: str, run_id: str) -> Dict[str, Any]:
    """A store built before the fix: bare ids only."""
    rows = results._read_results_jsonl(experiment_id)
    ids = sorted({r["dwarf_function_id"] for r in rows if r.get("run_id") == run_id})
    return {"run_id": run_id, "experiment_id": experiment_id,
            "completed_ids": ids, "count": len(ids)}


@pytest.fixture
def run_dry(monkeypatch, artifact_tree):
    """Return a callable that runs the runner (dry) against the store on the mini tree."""
    monkeypatch.setattr(runner, "_fetch_experiment", _experiment)
    monkeypatch.setattr(runner, "_fetch_functions", lambda **kwargs: list(FUNCTIONS))

    def _run(*, legacy_completed_ids: bool = False) -> Dict[str, Any]:
        if legacy_completed_ids:
            monkeypatch.setattr(results, "get_completed_ids", _legacy_completed_ids)
        return asyncio.run(runner.run_experiment(EXP, run_id=RUN, dry_run=True))

    return _run


def _post(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return results.post_results_batch([LLMResultRow(**r) for r in rows])


def _stored_row(test_case: str, fid: str) -> Dict[str, Any]:
    """A result row exactly as the runner would identify it."""
    jid = _job_id(EXP, RUN, fid, MODEL, TEMPLATE, 0.0, test_case=test_case, opt="O0")
    return result_row(test_case, fid, "x", experiment_id=EXP, run_id=RUN,
                      job_id=jid, model=MODEL)


class TestResumePairing:
    def test_fresh_run_skips_nothing(self, run_dry):
        summary = run_dry()
        assert (summary["total"], summary["skipped"], summary["new"]) == (3, 0, 3)

    def test_completed_function_of_one_test_case_does_not_skip_its_twin(self, run_dry):
        """t01's function is done.  t02's function has the same DIE offset
        and is NOT done: exactly one function is skipped."""
        assert _post([_stored_row(T01, SHARED_ID)])["rows_written"] == 1

        summary = run_dry()
        # a runner on the bare id: skipped == 2.  a store with bare ids: skipped == 0.
        assert (summary["total"], summary["skipped"], summary["new"]) == (3, 1, 2)

    def test_both_twins_stored_and_both_skipped(self, run_dry):
        """Both functions sharing the id are stored (distinct job ids) and
        both are recognised as completed."""
        out = _post([_stored_row(T01, SHARED_ID), _stored_row(T02, SHARED_ID)])
        assert (out["rows_written"], out["rows_skipped"]) == (2, 0)

        summary = run_dry()
        assert (summary["total"], summary["skipped"], summary["new"]) == (3, 2, 1)

    def test_everything_completed(self, run_dry):
        _post([_stored_row(T01, SHARED_ID), _stored_row(T02, SHARED_ID),
               _stored_row(T03, MAIN_ID)])
        summary = run_dry()
        assert (summary["skipped"], summary["new"]) == (3, 0)
        assert summary["completed"] == 3

    def test_other_run_id_is_not_resumed(self, run_dry):
        other = result_row(T01, SHARED_ID, "x", experiment_id=EXP,
                           run_id="run-OTHER", job_id="other-run-job", model=MODEL)
        _post([other])
        summary = run_dry()
        assert (summary["skipped"], summary["new"]) == (0, 3)

    def test_store_keys_equal_runner_keys(self, run_dry):
        """The contract in one place: the store's ``completed_keys`` are
        exactly the keys the runner derives from its function list."""
        _post([_stored_row(f["test_case"], f["dwarf_function_id"]) for f in FUNCTIONS])

        completed = runner._fetch_completed_ids(EXP, RUN)
        runner_keys = {((f.get("test_case") or ""), f["dwarf_function_id"]) for f in FUNCTIONS}
        assert completed == runner_keys
        assert all(isinstance(k, tuple) and len(k) == 2 for k in completed)


class TestRunnerAgainstOutdatedStore:
    def test_store_without_completed_keys_is_refused(self, run_dry):
        """A patched runner on an unpatched store must stop, not
        quietly repeat every stored call."""
        _post([_stored_row(T01, SHARED_ID)])
        with pytest.raises(RuntimeError, match="completed_keys"):
            run_dry(legacy_completed_ids=True)

    def test_refused_even_when_nothing_is_stored(self, run_dry):
        """The mismatch is detected on the first call, before any spend."""
        with pytest.raises(RuntimeError, match="completed_keys"):
            run_dry(legacy_completed_ids=True)
