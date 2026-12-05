"""
test_fold_groups.py - regression test for the fold-group representation of the PDB oracle (spike v0.0.2,
schema 0.3+pdb.1): a synthetic identical-code-folding group of 50,000 function records must go through
build_functions, fold_groups, build_vtables, the JSON document and the pilot grader's index within stated
memory bounds.

    python test_fold_groups.py            (or: pytest test_fold_groups.py)

Why 50,000: Godot 4.7.2 P_editor's largest group has 26,266 records.  With the per-record partner list of
schema 0.3+pdb.0 a 50,000-record group is 50,000 * 49,999 = 2.5e9 list entries (20 GB of pointers alone).
The bounds below are far under that and a few times above what the linear representation measures, so the
test fails if any per-record structure grows with the group size again.
"""
from __future__ import annotations

import json
import sys
import tempfile
import tracemalloc
from pathlib import Path

HERE = Path(__file__).resolve().parent
from oracle_pdb import oracle  # noqa: E402

N_BIG = 50_000
BOUND_ORACLE_MB = 400       # tracemalloc peak: build_functions + fold_groups + json.dumps of the document
BOUND_FILE_MB = 120         # size of the oracle_functions.json document
BOUND_VTABLES_MB = 100      # tracemalloc peak: build_vtables, 2,000 vftables with a slot at the 50,000-record group
BOUND_GRADER_MB = 600       # tracemalloc peak: json.loads of that document + grade_pilot.Side + pair grades


def synthetic_raw(n_big=N_BIG):
    """Raw records as parse_raw leaves them: one address with n_big funclet records, groups of 3 and 2, 1,000
    unfolded functions, and two records without a range (never in a group)."""
    fns = []

    def add(i, rva, length, name):
        fns.append({"symIndexId": i, "relativeVirtualAddress": rva, "length": length, "t": ["compilerGenerated"],
                    "lines": [[rva, length, 10 + i % 7, 10 + i % 7, 1]] if rva is not None else [], "name": name,
                    "undecoratedName": name, "_compiland": 1, "_inline": [], "_callees": [], "_labels": []})
    i = 0
    for k in range(n_big):
        add(i, 0x1000, 12, "`Cls%05d::method'::`1'::dtor$0" % k)
        i += 1
    for k in range(3):
        add(i, 0x2000, 52, "MethodBindT<%d>::`scalar deleting destructor'" % k)
        i += 1
    for k in range(2):
        add(i, 0x2100, 8, "stub%d" % k)
        i += 1
    for k in range(1000):
        add(i, 0x10000 + 64 * k, 48, "plain%d" % k)
        i += 1
    add(i, None, 0, "norange_a")
    add(i + 1, 0x1000, 0, "norange_b")          # at the big group's address but without a length: not a member
    return {"functions": fns, "publics": [], "udts": {}, "compilands": {1: {"name": r"c:\p\obj\a.obj", "library": None}},
            "linefiles": {1: {"fileName": r"c:\p\src\a.cpp"}}}


def old_folded_with(by_rva):
    """Schema 0.3+pdb.0's rule, verbatim from oracle.py v0.0.1 (lines 275-278), as {function_id: list}."""
    out = {}
    for group in by_rva.values():
        if len(group) > 1:
            for f in group:
                out[f["function_id"]] = sorted(g["function_id"] for g in group if g is not f)
    return out


def build(n_big=N_BIG):
    raw = synthetic_raw(n_big)
    functions, _, _, by_rva, _ = oracle.build_functions(raw, ["c:\\p\\src\\"], {1: True})
    return functions, by_rva, oracle.fold_groups(by_rva)


def test_small_groups_equal_old_rule():
    """With a group small enough for the old rule, the rebuilt per-record list equals it for every record."""
    functions, by_rva, groups = build(n_big=400)
    members = {g["rva"]: g["function_ids"] for g in groups}
    old = old_folded_with(by_rva)
    assert sum(len(v) for v in old.values()) == 400 * 399 + 3 * 2 + 2 * 1
    for f in functions:
        assert oracle.folded_with(f, members) == old.get(f["function_id"], []), f["function_id"]
        assert (f["pdb"]["folded_group_rva"] is not None) == (f["function_id"] in old)
        assert "folded_with" not in f["pdb"]
    assert [(g["rva"], len(g["function_ids"])) for g in groups] == [(0x1000, 400), (0x2000, 3), (0x2100, 2)]


def test_50000_member_group_within_memory_bound():
    tracemalloc.start()
    functions, by_rva, groups = build()
    doc = json.dumps({"functions": functions, "fold_groups": groups, "thunks": [], "public_only_code_symbols": []})
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_mb, file_mb = peak / 1e6, len(doc) / 1e6
    members = {g["rva"]: g["function_ids"] for g in groups}
    big = by_rva[0x1000]
    assert len(big) == N_BIG and len(members[0x1000]) == N_BIG
    assert all(f["pdb"]["folded_group_rva"] == 0x1000 and f["pdb"]["n_function_records_at_address"] == N_BIG for f in big)
    assert sum(len(g["function_ids"]) for g in groups) == N_BIG + 5          # every folded record listed exactly once
    ids = sorted(f["function_id"] for f in big)
    for f in (big[0], big[N_BIG // 2], big[-1]):                             # the old list, for three members
        assert oracle.folded_with(f, members) == [i for i in ids if i != f["function_id"]]
    assert peak_mb < BOUND_ORACLE_MB, "oracle peak %.0f MB >= %d MB" % (peak_mb, BOUND_ORACLE_MB)
    assert file_mb < BOUND_FILE_MB, "document %.0f MB >= %d MB" % (file_mb, BOUND_FILE_MB)
    return {"records": len(functions), "group": N_BIG, "oracle_tracemalloc_peak_mb": round(peak_mb, 1),
            "document_mb": round(file_mb, 1), "bound_oracle_mb": BOUND_ORACLE_MB, "bound_file_mb": BOUND_FILE_MB,
            "entries_under_schema_pdb0": N_BIG * (N_BIG - 1)}


def test_grader_index_within_memory_bound():
    """The pilot grader reads the records, never a partner list: its index (Side) and a folded pair grade on the
    50,000-record group stay linear."""
    from funcjudge_msvc import grade_pilot
    functions, by_rva, groups = build()
    for f in functions:
        f["origin"] = "compiler_generated"
    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        (tdir / "truth").mkdir()
        (tdir / "truth" / "oracle_functions.json").write_text(json.dumps(
            {"functions": functions, "fold_groups": groups, "thunks": [], "public_only_code_symbols": []}), encoding="utf-8")
        del functions, by_rva, groups
        tracemalloc.start()
        new, old = grade_pilot.Side(tdir), grade_pilot.Side(tdir)
        grades = [grade_pilot.grade_pair(new, old, b, a) for b, a in ((0x1000, 0x1000), (0x2000, 0x2000), (0x10000, 0x10000),
                                                                      (0x10000, 0x10040), (0x1000, 0x2000), (0x1004, 0x1000))]
        recs = new.by_rva[0x1000]
        name = grade_pilot.grade_plain_name({"entity": new.entity(0x1000), "records_at_address": len(recs),
                                             "exact_name_at_address": recs[7]["name"] in {r["name"] for r in recs},
                                             "loose_name_at_address": False})
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    assert grades == ["RIGHT_PAIR_FOLDED", "RIGHT_PAIR_FOLDED", "RIGHT_PAIR", "WRONG_PAIR", "WRONG_PAIR", "NOT_A_FUNCTION_START_NEW"], grades
    assert name == "RIGHT_FOLDED"
    assert peak / 1e6 < BOUND_GRADER_MB, "grader peak %.0f MB >= %d MB" % (peak / 1e6, BOUND_GRADER_MB)
    return {"grader_tracemalloc_peak_mb_two_sides": round(peak / 1e6, 1), "bound_grader_mb": BOUND_GRADER_MB, "grades": grades,
            "name_grade": name}


class FakePE:
    """Just what build_vtables reads: 8-byte slots at an RVA, the image base, the relocation set."""
    image_base = 0x140000000

    def __init__(self, slots):
        self.slots = slots

    def u64(self, rva):
        return self.slots.get(rva, 0) + self.image_base

    def dir64_relocs(self):
        return set(self.slots)


def vtable_fixture(n_big, n_tables):
    """n_tables vftables of 3 slots: the big fold group, the group of 3, one unfolded function."""
    raw = synthetic_raw(n_big)
    slots = {}
    for t in range(n_tables):
        rva = 0x900000 + 64 * t
        raw["publics"].append({"symIndexId": 10 ** 7 + t, "name": "??_7C%d@@6B@" % t, "relativeVirtualAddress": rva, "length": 24,
                               "undecoratedName": "const C%d::`vftable'" % t, "t": []})
        slots.update({rva: 0x1000, rva + 8: 0x2000, rva + 16: 0x10000 + 64 * (t % 1000)})
    for k in range(n_big):                      # one public code symbol per folded record, as the linker writes them
        raw["publics"].append({"symIndexId": 2 * 10 ** 7 + k, "name": "?f%d@@" % k, "relativeVirtualAddress": 0x1000,
                               "length": 12, "undecoratedName": "f%d" % k, "t": ["function"]})
    functions, _, _, by_rva, pub_by_rva = oracle.build_functions(raw, ["c:\\p\\src\\"], {1: True})
    return raw, FakePE(slots), by_rva, pub_by_rva


def test_vtable_slot_lists_equal_per_slot_rule_and_stay_linear():
    """Slots pointing at a folded address: the lists equal v0.0.1's per-slot lists (small case, every slot), and
    2,000 tables on the 50,000-record group stay under the bound (per slot: 2,000 * 3 * 50,000 = 3e8 entries)."""
    raw, pe, by_rva, pub_by_rva = vtable_fixture(300, 40)
    tables, _ = oracle.build_vtables(raw, pe, by_rva, pub_by_rva, {})
    n = 0
    for t in tables:
        for s_ in t["slots"]:
            fns = by_rva.get(s_["target_rva"], [])                     # v0.0.1, oracle.py lines 311-328
            assert s_["function_ids"] == [f["function_id"] for f in fns]
            assert s_["function_names"] == [f["name"] for f in fns]
            assert s_["public_names"] == [q["name"] for q in pub_by_rva.get(s_["target_rva"], [])]
            assert s_["kind"] == ("function" if fns else "unknown")
            n += 1
    assert n == 120 and len(tables[0]["slots"][0]["function_ids"]) == 300 and len(tables[0]["slots"][0]["public_names"]) == 300
    raw, pe, by_rva, pub_by_rva = vtable_fixture(N_BIG, 2000)
    tracemalloc.start()
    tables, stats = oracle.build_vtables(raw, pe, by_rva, pub_by_rva, {})
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert stats["slots"] == 6000 and all(len(t["slots"][0]["function_ids"]) == N_BIG for t in tables)
    assert peak / 1e6 < BOUND_VTABLES_MB, "build_vtables peak %.0f MB >= %d MB" % (peak / 1e6, BOUND_VTABLES_MB)
    return {"vtables": len(tables), "slots_at_the_big_group": 2000, "build_vtables_tracemalloc_peak_mb": round(peak / 1e6, 1),
            "bound_vtables_mb": BOUND_VTABLES_MB, "entries_with_per_slot_lists": 2000 * 3 * N_BIG}


if __name__ == "__main__":
    import hashlib
    test_small_groups_equal_old_rule()
    res = {"test": "test_fold_groups.py", "oracle_version": oracle.ORACLE_VERSION, "schema_version": oracle.SCHEMA_VERSION,
           "oracle_py_sha256": hashlib.sha256(Path(oracle.__file__).read_bytes()).hexdigest(),
           "small_groups_equal_old_rule": "pass", **test_50000_member_group_within_memory_bound(),
           **test_vtable_slot_lists_equal_per_slot_rule_and_stay_linear(), **test_grader_index_within_memory_bound()}
    try:
        from oracle_pdb.project.oracle_pilot import peak_rss_mb
        res["process_peak_working_set_mb"] = peak_rss_mb()
    except Exception as e:                                                # noqa: BLE001  (not on Windows)
        res["process_peak_working_set_mb"] = "n/a: %s" % e
    res["result"] = "PASS"
    print(json.dumps(res, indent=1))
