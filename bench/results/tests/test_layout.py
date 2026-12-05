"""The result layout: key=value folders, two separate roots, no unsafe names."""
from pathlib import Path

import pytest

from bench.results import layout


def test_claims_and_grades_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("REFORGE_RESULTS", str(tmp_path / "r"))
    c = layout.claims_dir("FuncMatch_msvc", "3.0.0", "pe_x64_msvc", "openttd", layout.subject("15.2_P", "15.3_P"), "run1")
    assert c == tmp_path / "r" / "claims" / "tool=FuncMatch_msvc" / "tool_version=3.0.0" / "binary_type=pe_x64_msvc" \
        / "target=openttd" / "subject=15.2_P__15.3_P" / "run=run1"
    g = layout.grades_dir("FuncJudge_msvc", "0.1.1", "pe_x64_msvc", "openttd", "15.3_P", "run1")
    assert layout.keys_of(g) == {"judge": "FuncJudge_msvc", "judge_version": "0.1.1", "binary_type": "pe_x64_msvc",
                                 "target": "openttd", "subject": "15.3_P", "run": "run1"}
    assert layout.consultations_log() == tmp_path / "r" / "grades" / "consultations.jsonl"
    assert layout.table("yield_by_level") == tmp_path / "r" / "tables" / "yield_by_level.parquet"
    assert layout.records_file() == tmp_path / "r" / "records" / "numbers.json"


def test_truth_is_a_separate_root(monkeypatch, tmp_path):
    monkeypatch.setenv("REFORGE_RESULTS", str(tmp_path / "results"))
    monkeypatch.setenv("REFORGE_TRUTH", str(tmp_path / "truth"))
    r, t = layout.results_root().resolve(), layout.truth_root().resolve()
    assert r != t and r not in t.parents and t not in r.parents


@pytest.mark.parametrize("bad", ["a/b", "..", "a b", "", "x=y", "a\\b"])
def test_values_that_cannot_be_folder_names(bad):
    with pytest.raises(ValueError):
        layout.claims_dir(bad, "1", "pe_x64_msvc", "openttd", "s", "r")


def test_layout_v1_is_still_there():
    from bench.results import layout_v1
    root = Path("artifacts/synthetic")
    assert layout_v1.oracle_report_path(root, "t01", "O0", "debug").name == "oracle_report.json"
