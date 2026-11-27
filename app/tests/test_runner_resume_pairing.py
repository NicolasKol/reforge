"""
test_runner_resume_pairing — the LLM runner and the results API agree on
what "already completed" means.

The runner resumes a run by asking ``GET /results/{id}/completed-ids`` and
skipping what comes back.  Both sides used the bare ``dwarf_function_id``;
both now use ``(test_case, dwarf_function_id)``.  The two halves must be
deployed together:

* old runner + any API  → a function is skipped as soon as *another* test
  case has completed the same DIE offset;
* new runner + old API  → nothing is ever skipped: every stored call is
  repeated and paid for again.

The real ``run_experiment`` (``dry_run=True``: no model call, no API key)
is run against the real results router through an in-process ASGI app.
Only the experiment registry and the function listing are stubbed.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List

import httpx
import pytest
from fastapi import FastAPI

from workers.llm import runner
from workers.llm.runner import _job_id

from .conftest import MAIN_ID, SHARED_ID, T01, T02, T03, results, result_row

EXP = "exp_test_gold_O0"
RUN = "run-1"
MODEL = "test/model"
TEMPLATE = "function_naming_v2_L0"

# What GET /llm/functions would return for this experiment.
FUNCTIONS = [
    {"test_case": T01, "opt": "O0", "dwarf_function_id": SHARED_ID, "c_raw": "void a(void){}"},
    {"test_case": T02, "opt": "O0", "dwarf_function_id": SHARED_ID, "c_raw": "void b(void){}"},
    {"test_case": T03, "opt": "O0", "dwarf_function_id": MAIN_ID, "c_raw": "int c(void){return 0;}"},
]


def _make_app(*, legacy_completed_ids: bool = False) -> FastAPI:
    app = FastAPI()

    @app.get("/data/experiments/{experiment_id}")
    async def experiment(experiment_id: str) -> Dict[str, Any]:
        return {
            "id": experiment_id, "model": MODEL, "temperature": 0.0,
            "prompt_template_id": TEMPLATE, "opt": "O0", "tier": "GOLD",
            "metadata_mode": "STRICT", "context_level": "L0",
            "limit": 0, "top_k": 1,
        }

    @app.get("/llm/functions")
    async def functions() -> List[Dict[str, Any]]:
        return FUNCTIONS

    if legacy_completed_ids:
        # An API built before the fix: bare ids only.
        @app.get("/results/{experiment_id}/completed-ids")
        async def completed_ids(experiment_id: str, run_id: str) -> Dict[str, Any]:
            rows = results._read_results_jsonl(experiment_id)
            ids = sorted({r["dwarf_function_id"] for r in rows if r.get("run_id") == run_id})
            return {"run_id": run_id, "experiment_id": experiment_id,
                    "completed_ids": ids, "count": len(ids)}

    app.include_router(results.router, prefix="/results")
    return app


@pytest.fixture
def run_dry(monkeypatch, artifact_tree):
    """Return a callable that runs the runner (dry) against an ASGI app."""
    real_client = httpx.AsyncClient

    def _run(app: FastAPI) -> Dict[str, Any]:
        def client_factory(**kwargs):
            return real_client(transport=httpx.ASGITransport(app=app), **kwargs)

        monkeypatch.setattr(runner.httpx, "AsyncClient", client_factory)
        return asyncio.run(runner.run_experiment(
            EXP, api_base="http://reforge.test", run_id=RUN, dry_run=True,
        ))

    return _run


def _post(app: FastAPI, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    async def go():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://reforge.test",
        ) as client:
            resp = await client.post("/results/batch", json=rows)
            resp.raise_for_status()
            return resp.json()

    return asyncio.run(go())


def _stored_row(test_case: str, fid: str) -> Dict[str, Any]:
    """A result row exactly as the runner would identify it."""
    jid = _job_id(EXP, RUN, fid, MODEL, TEMPLATE, 0.0, test_case=test_case, opt="O0")
    return result_row(test_case, fid, "x", experiment_id=EXP, run_id=RUN,
                      job_id=jid, model=MODEL)


class TestResumePairing:
    def test_fresh_run_skips_nothing(self, run_dry):
        summary = run_dry(_make_app())
        assert (summary["total"], summary["skipped"], summary["new"]) == (3, 0, 3)

    def test_completed_function_of_one_test_case_does_not_skip_its_twin(self, run_dry):
        """t01's function is done.  t02's function has the same DIE offset
        and is NOT done: exactly one function is skipped."""
        app = _make_app()
        assert _post(app, [_stored_row(T01, SHARED_ID)])["rows_written"] == 1

        summary = run_dry(app)
        # old runner (bare id): skipped == 2.  new runner + old API: skipped == 0.
        assert (summary["total"], summary["skipped"], summary["new"]) == (3, 1, 2)

    def test_both_twins_stored_and_both_skipped(self, run_dry):
        """Both functions sharing the id are stored (distinct job ids) and
        both are recognised as completed."""
        app = _make_app()
        out = _post(app, [_stored_row(T01, SHARED_ID), _stored_row(T02, SHARED_ID)])
        assert (out["rows_written"], out["rows_skipped"]) == (2, 0)

        summary = run_dry(app)
        assert (summary["total"], summary["skipped"], summary["new"]) == (3, 2, 1)

    def test_everything_completed(self, run_dry):
        app = _make_app()
        _post(app, [_stored_row(T01, SHARED_ID), _stored_row(T02, SHARED_ID),
                    _stored_row(T03, MAIN_ID)])
        summary = run_dry(app)
        assert (summary["skipped"], summary["new"]) == (3, 0)
        assert summary["completed"] == 3

    def test_other_run_id_is_not_resumed(self, run_dry):
        app = _make_app()
        other = result_row(T01, SHARED_ID, "x", experiment_id=EXP,
                           run_id="run-OTHER", job_id="other-run-job", model=MODEL)
        _post(app, [other])
        summary = run_dry(app)
        assert (summary["skipped"], summary["new"]) == (0, 3)

    def test_endpoint_keys_equal_runner_keys(self, run_dry):
        """The contract in one place: the endpoint's ``completed_keys`` are
        exactly the keys the runner derives from its function list."""
        app = _make_app()
        _post(app, [_stored_row(f["test_case"], f["dwarf_function_id"]) for f in FUNCTIONS])

        async def fetch():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
                return await runner._fetch_completed_ids(
                    client, "http://reforge.test", EXP, RUN,
                )

        completed = asyncio.run(fetch())
        runner_keys = {((f.get("test_case") or ""), f["dwarf_function_id"]) for f in FUNCTIONS}
        assert completed == runner_keys
        assert all(isinstance(k, tuple) and len(k) == 2 for k in completed)


class TestRunnerAgainstOutdatedApi:
    def test_api_without_completed_keys_is_refused(self, run_dry):
        """A patched runner talking to an unpatched API must stop, not
        quietly repeat every stored call."""
        app = _make_app(legacy_completed_ids=True)
        _post(app, [_stored_row(T01, SHARED_ID)])
        with pytest.raises(RuntimeError, match="completed_keys"):
            run_dry(app)

    def test_refused_even_when_nothing_is_stored(self, run_dry):
        """The mismatch is detected on the first call, before any spend."""
        with pytest.raises(RuntimeError, match="completed_keys"):
            run_dry(_make_app(legacy_completed_ids=True))
