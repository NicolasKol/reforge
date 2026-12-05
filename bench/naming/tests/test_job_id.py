"""
test_job_id — the idempotency key identifies one function of one binary.

``dwarf_function_id`` (``cu0x0:die0x94``) is a DIE offset and repeats across
test cases.  The job id used to hash experiment, run, id, model, template
and temperature only; ``t01::array_range`` and ``t02::run_arith_tests``
(both GOLD at -O0, both ``cu0x0:die0x94``) got one job id and the results
API dropped whichever arrived second — seven paid predictions were lost.
"""
from __future__ import annotations

import hashlib

from bench.naming.runner import _job_id

EXP = "bench_gpt4omini_gold_O0"
RUN = "run-20260220T101500"
FID = "cu0x0:die0x94"
MODEL = "openai/gpt-4o-mini"
TEMPLATE = "function_naming_topk_L2"


def _jid(**kw) -> str:
    args = dict(test_case="t01_crossfile_calls", opt="O0")
    args.update(kw)
    return _job_id(EXP, RUN, FID, MODEL, TEMPLATE, 0.0, **args)


class TestJobId:
    def test_two_test_cases_sharing_an_id_get_distinct_job_ids(self):
        assert _jid(test_case="t01_crossfile_calls") != _jid(
            test_case="t02_shared_header_macros",
        )

    def test_opt_level_is_part_of_the_key(self):
        assert _jid(opt="O0") != _jid(opt="O3")

    def test_deterministic(self):
        assert _jid() == _jid()
        assert len(_jid()) == 16
        int(_jid(), 16)  # hex

    def test_recipe(self):
        """The documented recipe (data/schema.py::LLMResultRow.job_id)."""
        key = "|".join([
            EXP, RUN, "t01_crossfile_calls", "O0", FID, MODEL, TEMPLATE, "0.0",
        ])
        assert _jid() == hashlib.sha256(key.encode()).hexdigest()[:16]

    def test_every_component_changes_the_id(self):
        base = _jid()
        assert _job_id(EXP + "x", RUN, FID, MODEL, TEMPLATE, 0.0,
                       test_case="t01_crossfile_calls", opt="O0") != base
        assert _job_id(EXP, RUN + "x", FID, MODEL, TEMPLATE, 0.0,
                       test_case="t01_crossfile_calls", opt="O0") != base
        assert _job_id(EXP, RUN, FID + "0", MODEL, TEMPLATE, 0.0,
                       test_case="t01_crossfile_calls", opt="O0") != base
        assert _job_id(EXP, RUN, FID, MODEL + "x", TEMPLATE, 0.0,
                       test_case="t01_crossfile_calls", opt="O0") != base
        assert _job_id(EXP, RUN, FID, MODEL, TEMPLATE + "x", 0.0,
                       test_case="t01_crossfile_calls", opt="O0") != base
        assert _job_id(EXP, RUN, FID, MODEL, TEMPLATE, 0.2,
                       test_case="t01_crossfile_calls", opt="O0") != base

    def test_components_cannot_be_shifted_into_each_other(self):
        """'|'-joined fields: moving text across the test_case/opt boundary
        must not produce the same key."""
        assert _jid(test_case="t01", opt="O0") != _jid(test_case="t01|O0", opt="")

    def test_new_ids_differ_from_the_published_recipe(self):
        """Job ids changed with the fix.  Stored results carry ids of the
        old recipe; a resumed run must therefore rely on completed_keys,
        never on job-id dedupe across the two generations."""
        legacy_key = "|".join([EXP, RUN, FID, MODEL, TEMPLATE, "0.0"])
        legacy = hashlib.sha256(legacy_key.encode()).hexdigest()[:16]
        assert _jid() != legacy
