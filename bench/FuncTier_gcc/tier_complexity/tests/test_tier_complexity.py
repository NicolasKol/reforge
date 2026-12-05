"""tier_complexity on a hand-made run: placeholder zeros stay out, empty tiers stay empty, tags join either way."""
from __future__ import annotations

import gzip
import json
import random
import statistics

import pytest

from tier_complexity import Dist, find_stage5, summarise_run, summarise_view
from tier_complexity.__main__ import main

# (id, tier, cyclomatic, bb_count, loc_decompiled, is_non_target, origin, folded, funclet)
ROWS = [
    ("fid-g1", "GOLD", 1, 1, 5, False, "prog", False, False),
    ("fid-g2", "GOLD", 3, 4, 20, False, "prog", True, False),
    ("fid-g3", "GOLD", 5, 7, 40, False, "vendored_3rdparty", False, False),
    ("fid-g4", "GOLD", 2, 2, None, False, "prog", False, False),        # a metric null on a kept row
    ("fid-b1", "BRONZE", 1, 1, 3, True, "stdlib", False, False),
    ("fid-b2", "BRONZE", 2, 3, 10, False, "prog", False, True),
    ("fid-b3", "BRONZE", 0, None, None, False, "prog", False, False),   # tiered, no Ghidra function
    ("fid-n1", "", 0, None, None, False, "prog", False, False),
    ("fid-n2", "", 0, None, None, True, "compiler_generated", False, False),
    ("fid-n3", "", 2, 2, 8, False, "prog", False, False),
]                                                                       # no SILVER row at all


def _write_gz(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def _joined(r):
    fid, tier, cyc, bb, loc, nt = r[:6]
    return {"dwarf_function_id": fid, "dwarf_function_name": "name_" + fid, "confidence_tier": tier,
            "cyclomatic": cyc, "bb_count": bb, "edge_count": None if bb is None else bb - 1,
            "loc_decompiled": loc, "is_non_target": nt, "test_case": "demo"}


def _tag(r, tier_override=None):
    fid, tier = r[0], r[1]
    view = {"tier": tier if tier_override is None else tier_override}
    return {"dwarf_function_id": fid, "origin": r[6], "folded": r[7], "is_funclet": r[8],
            "final_full": view, "final_selection": view, "as_written": view}


@pytest.fixture
def run(tmp_path):
    rd = tmp_path / "demo" / "truth" / "1.0" / "P" / "chain-msvc-v0.1.0"
    (rd / "stage5" / "join").mkdir(parents=True)                       # an older stage folder, ignored
    s5 = rd / "stage5_v2"
    _write_gz(s5 / "join" / "final_full" / "joined_functions.jsonl.gz", [_joined(r) for r in ROWS])
    _write_gz(s5 / "tiers_tagged.jsonl.gz", [_tag(r) for r in ROWS])
    return rd


def test_dist_quantiles_match_linear_interpolation():
    rnd = random.Random(7)
    vals = [rnd.randint(1, 40) for _ in range(501)]
    d = Dist()
    for v in vals:
        d.add(v)
    s = d.summary()
    q = statistics.quantiles(vals, n=20, method="inclusive")    # 5 %, 10 %, ..., 95 %
    assert s["median"] == pytest.approx(statistics.median(vals))
    assert s["p25"] == pytest.approx(q[4]) and s["p75"] == pytest.approx(q[14]) and s["p90"] == pytest.approx(q[17])
    assert (s["min"], s["max"], s["n"]) == (min(vals), max(vals), 501)
    assert s["mean"] == pytest.approx(statistics.fmean(vals), abs=1e-3)


def test_find_stage5_takes_the_highest_version(run):
    assert find_stage5(run).name == "stage5_v2"


def test_view_summary(run):
    v = summarise_view(run / "stage5_v2" / "join" / "final_full" / "joined_functions.jsonl.gz", "final_full",
                       run / "stage5_v2" / "tiers_tagged.jsonl.gz")
    assert v["rows"] == len(ROWS)
    assert v["tier_counts"] == {"GOLD": 4, "SILVER": 0, "BRONZE": 3, "none": 3}
    assert v["tiered_without_ghidra"] == {"GOLD": 0, "SILVER": 0, "BRONZE": 1}
    assert v["tag_join"] == "row order" and v["tag_tier_disagreements"] == 0

    g = v["groups"]["GOLD"]["all"]
    assert (g["n"], g["n_dropped_no_ghidra"], g["n_metric_null"]) == (4, 0, {"loc_decompiled": 1})
    assert g["cyclomatic"] == {"n": 4, "min": 1, "p25": 1.75, "median": 2.5, "p75": 3.5, "p90": 4.4, "max": 5,
                               "mean": 2.75}
    assert g["loc_decompiled"]["n"] == 3 and g["loc_decompiled"]["median"] == 20
    assert (g["n_stub"], g["stub_share"], g["n_folded"]) == (1, 0.25, 1)

    s = v["groups"]["SILVER"]["all"]                                       # the empty tier
    assert s["n_rows"] == 0 and s["stub_share"] is None and s["cyclomatic"]["median"] is None

    b = v["groups"]["BRONZE"]
    assert (b["all"]["n_rows"], b["all"]["n"], b["all"]["n_dropped_no_ghidra"]) == (3, 2, 1)
    assert b["all"]["cyclomatic"]["min"] == 1                              # the placeholder 0 stayed out
    assert b["all"]["cyclomatic"]["median"] == 1.5
    assert (b["targets"]["n"], b["targets"]["n_dropped_no_ghidra"], b["non_targets"]["n"]) == (1, 1, 1)
    assert b["by_origin"]["stdlib"]["n"] == 1 and b["by_flag"]["funclet"]["n"] == 1
    assert b["by_flag"]["plain"]["n_rows"] == 2

    n = v["groups"]["none"]["all"]
    assert (n["n"], n["n_dropped_no_ghidra"], n["cyclomatic"]["median"]) == (1, 2, 2)


def test_tags_out_of_order_fall_back_to_id_lookup(tmp_path, run):
    s5 = run / "stage5_v2"
    shuffled = ROWS[:]
    random.Random(3).shuffle(shuffled)
    tags = [_tag(r) for r in shuffled]
    tags[0] = _tag(shuffled[0], tier_override="SILVER" if shuffled[0][1] != "SILVER" else "GOLD")
    _write_gz(tmp_path / "tags.jsonl.gz", tags)
    joined = s5 / "join" / "final_full" / "joined_functions.jsonl.gz"
    a = summarise_view(joined, "final_full", s5 / "tiers_tagged.jsonl.gz")
    b = summarise_view(joined, "final_full", tmp_path / "tags.jsonl.gz")
    assert b["tag_join"] == "id lookup" and b["tag_tier_disagreements"] == 1
    assert a["groups"] == b["groups"]


def test_without_tags_there_is_no_origin_split(run):
    (run / "stage5_v2" / "tiers_tagged.jsonl.gz").unlink()
    doc = summarise_run(run, views=["final_full", "as_written"])
    assert doc["views"]["as_written"] == {"missing": True}
    assert "by_origin" not in doc["views"]["final_full"]["groups"]["GOLD"]
    assert doc["target"] == "demo" and (doc["version"], doc["build"], doc["stage5"]) == ("1.0", "P", "stage5_v2")


def test_cli_finds_the_run_from_the_lab_variable_and_writes_aggregates_only(tmp_path, run, monkeypatch):
    monkeypatch.setenv("REFORGE_LAB_DEMO", str(tmp_path / "demo"))
    out = tmp_path / "out"
    assert main(["--target", "demo", "--out", str(out)]) == 0
    doc = json.loads((out / "demo.json").read_text(encoding="utf-8"))
    assert doc["views"]["final_full"]["groups"]["BRONZE"]["all"]["n"] == 2
    md = (out / "RESULT.md").read_text(encoding="utf-8")
    assert "| demo | final_full | 4 / 2.50 / 3 |" in md
    for text in (md, (out / "demo.json").read_text(encoding="utf-8")):
        assert "fid-" not in text and "name_" not in text and str(tmp_path) not in text


def test_cli_refuses_an_ambiguous_run(tmp_path, run, monkeypatch):
    (run.parents[2] / "2.0" / "P" / "chain-msvc-v0.1.0").mkdir(parents=True)
    monkeypatch.setenv("REFORGE_LAB_DEMO", str(tmp_path / "demo"))
    with pytest.raises(SystemExit, match="2 runs match"):
        main(["--target", "demo", "--stdout"])
