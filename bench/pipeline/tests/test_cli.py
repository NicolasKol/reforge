"""The stage command line: every stage resolves to a function and a request model, and its options are the
model's fields."""
import importlib

import pytest

from bench.pipeline.__main__ import STAGES, main, parser_for


@pytest.mark.parametrize("stage", sorted(STAGES))
def test_stage_resolves_and_parses(stage):
    module_name, model_name, func_name = STAGES[stage]
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as e:                       # a stage's third-party package (tree-sitter, ...)
        pytest.skip("not installed here: %s" % e.name)
    model = getattr(module, model_name)
    assert callable(getattr(module, func_name))
    ap = parser_for(stage, model)
    options = {a.dest for a in ap._actions if a.dest != "help"}
    assert options == set(model.model_fields)
    required = {a.dest for a in ap._actions if a.required}
    assert required == {n for n, f in model.model_fields.items() if f.is_required()}


def test_values_reach_the_request_model():
    from bench.pipeline import run_oracle_dwarf as m

    ns = parser_for("oracle-dwarf", m.OracleRunRequest).parse_args(
        ["--optimization-level", "O2", "--artifacts-root", "some/root", "--no-write-outputs"])
    req = m.OracleRunRequest(**{k: v for k, v in vars(ns).items() if v is not None})
    assert (req.optimization_level, req.artifacts_root, req.write_outputs) == ("O2", "some/root", False)
    with pytest.raises(Exception):
        m.OracleRunRequest(optimization_level="O9")


def test_missing_artifact_root_is_an_error(tmp_path):
    from bench.pipeline import run_oracle_dwarf as m

    with pytest.raises(LookupError, match="Artifacts root not found"):
        m.run(m.OracleRunRequest(optimization_level="O0", artifacts_root=str(tmp_path / "nowhere")))


def test_unknown_stage_prints_the_list(capsys):
    assert main(["no-such-stage"]) == 2
    assert "oracle-dwarf" in capsys.readouterr().out
