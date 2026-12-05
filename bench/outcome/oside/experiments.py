"""Measurements: coverage and attribution of the outcome method against construction truth.

The analyst side (infer.py) writes claims under runs/<run>/analysis/; the truth side
(truth/grade.py) grades them and writes checks under truth/<build>/grading/<run>/.
This driver only wires the two together and tabulates; it passes no truth to infer.py.
"""
from __future__ import annotations

import collections
import itertools
import json
import shutil
from pathlib import Path

from . import infer
from . import records as R
from .truth import grade as G
from .truth.symbolize import Truth

ACTION_KINDS = ["set_spread", "set_growth", "sign", "found_town", "town_growth", "town_text"]


def precision(grades):
    c = collections.Counter(g["grade"] for g in grades)
    right = c["RIGHT"] + c["PARTLY_RIGHT"]
    graded = right + c["BYSTANDER"]
    return {"claims": len(grades), "RIGHT": c["RIGHT"], "PARTLY_RIGHT": c["PARTLY_RIGHT"], "BYSTANDER": c["BYSTANDER"],
            "UNGRADED": c["UNGRADED"], "precision": round(right / graded, 3) if graded else None}


def coverage_table(rows, save_only):
    t = collections.defaultdict(lambda: {"elements": 0, "watcher": 0, "save": 0, "both": 0, "neither": 0})
    for r in rows:
        for key in ((r["kind_action"], r["kind"]), ("ALL", r["kind"]), (r["kind_action"], "ALL"), ("ALL", "ALL")):
            x = t[key]
            x["elements"] += 1
            x["watcher"] += r["watcher"]
            x["save"] += r["save"]
            x["both"] += r["watcher"] and r["save"]
            x["neither"] += (not r["watcher"]) and (not r["save"])
    so = collections.Counter((s["kind_action"], s["chunk"]) for s in save_only)
    return {f"{a}|{k}": v for (a, k), v in sorted(t.items())}, {f"{a}|{c}": n for (a, c), n in so.items()}


def run_lockstep(run_dir: Path, build_dir: Path, truth_dir: Path, L_ms: float = 300.0) -> dict:
    run_dir, build_dir, truth_dir = Path(run_dir), Path(build_dir), Path(truth_dir)
    vm = json.loads((build_dir / "varmap.json").read_text())
    rd = infer.RunData(run_dir, vm)
    T = Truth(truth_dir)
    rt = G.RunTruth(T, run_dir)
    rt.effects()
    L_ns = int(L_ms * 1e6)
    gdir = truth_dir / "grading" / run_dir.name
    gdir.mkdir(parents=True, exist_ok=True)
    adir = run_dir / "analysis"
    shutil.rmtree(adir, ignore_errors=True)
    adir.mkdir()
    res = {"run": run_dir.name, "L_ms": L_ms, "interval_ms": rd.interval_ms}

    # ---- effect sets (what truth says each action changes)
    eff_summary = collections.defaultdict(collections.Counter)
    for ins in rt.instances:
        e = rt.eff.get(ins["begin_seq"])
        if e and ins["kind"] not in G.CONTROL_KINDS:
            for n, v in e["effects"].items():
                eff_summary[ins["kind"]][v["kind"]] += 1
            eff_summary[ins["kind"]]["heap_unresolved_words"] += len(e["unresolved"])
            eff_summary[ins["kind"]]["instances"] += 1
    res["effects"] = {k: dict(v) for k, v in eff_summary.items()}
    res["effect_examples"] = {}
    for ins in rt.instances:
        if ins["kind"] not in G.CONTROL_KINDS and ins["kind"] not in res["effect_examples"] and ins["begin_seq"] in rt.eff:
            names = sorted(rt.eff[ins["begin_seq"]]["effects"])
            res["effect_examples"][ins["kind"]] = {"n": len(names), "first": names[:25]}

    # ---- coverage
    rows, save_only = G.coverage(rt, rd, L_ns)
    res["coverage"], res["save_only"] = coverage_table(rows, save_only)
    res["save_only_examples"] = save_only[:30]
    with open(gdir / "coverage_rows.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    # ---- attribution sweep (memory watcher)
    wins = infer.window_sets(rd, L_ns)
    n_inst = collections.Counter(w["kind"] for w in wins)
    sweep = []
    controls = {"none": (), "bare_mark": ("noop",), "placebo": ("noop_gs", "noop_rcon"),
                "all": G.CONTROL_KINDS}
    for ctrl_name, ckinds in controls.items():
        nk = sum(n_inst[k] for k in ckinds)
        for n_used in (1, 2, 3, 5):
            for k_used in sorted({0, 1, 3, nk} & set(range(nk + 1))) if ckinds else [0]:
                # every way of choosing n consecutive instances, averaged
                grades_all = []
                offs = range(0, 5 - n_used + 1)
                for off in offs:
                    p = adir / f"claims_{ctrl_name}_n{n_used}_k{k_used}_o{off}.jsonl"
                    infer.analyse(rd, L_ns, p, kinds=ACTION_KINDS, n_used=n_used, k_used=k_used,
                                  control_kinds=ckinds, wins=wins, instance_offset=off,
                                  rule_tag=f":{ctrl_name}:n{n_used}:k{k_used}")
                    gr = G.grade_claims(rt, p, rd, L_ns)
                    grades_all += gr
                byspace = collections.defaultdict(list)
                byact = collections.defaultdict(list)
                for g in grades_all:
                    byspace[g["space"]].append(g)
                    byact[g["action"]].append(g)
                sweep.append({"controls": ctrl_name, "n": n_used, "k": k_used, "offsets": len(offs),
                              **precision(grades_all),
                              "by_space": {s: precision(v) for s, v in byspace.items()},
                              "by_action": {a: precision(v) for a, v in byact.items()}})
    res["attribution"] = sweep

    # ---- attribution sweep (save comparison)
    ssweep = []
    for ctrl_name, ckinds in controls.items():
        nk = sum(n_inst[k] for k in ckinds)
        for n_used in (1, 2, 3, 5):
            for k_used in sorted({0, 1, 3, nk} & set(range(nk + 1))) if ckinds else [0]:
                grades_all = []
                for off in range(0, 5 - n_used + 1):
                    p = adir / f"saveclaims_{ctrl_name}_n{n_used}_k{k_used}_o{off}.jsonl"
                    infer.analyse_saves(rd, p, kinds=ACTION_KINDS, n_used=n_used, k_used=k_used,
                                        control_kinds=ckinds, instance_offset=off,
                                        rule_tag=f":{ctrl_name}:n{n_used}:k{k_used}")
                    grades_all += G.grade_save_claims(rt, p)
                byact = collections.defaultdict(list)
                for g in grades_all:
                    byact[g["action"]].append(g)
                ssweep.append({"controls": ctrl_name, "n": n_used, "k": k_used, **precision(grades_all),
                               "by_action": {a: precision(v) for a, v in byact.items()},
                               "bystander_keys": collections.Counter(tuple(g["key"][:1] + g["key"][-1:]) and "|".join(map(str, g["key"])) for g in grades_all if g["grade"] == "BYSTANDER").most_common(8)})
    res["save_attribution"] = ssweep
    (gdir / "lockstep_result.json").write_text(json.dumps(res, indent=1))
    return res


def _sweep(rd, rt, adir, L_ns, controls, ns=(1, 3, 5), tag=""):
    wins = infer.window_sets(rd, L_ns)
    n_inst = collections.Counter(w["kind"] for w in wins)
    out = []
    for ctrl_name, ckinds in controls.items():
        nk = sum(n_inst[k] for k in ckinds)
        for n_used in ns:
            for k_used in (sorted({0, nk}) if ckinds else [0]):
                grades_all = []
                for off in range(0, 5 - n_used + 1):
                    p = adir / f"claims{tag}_{ctrl_name}_n{n_used}_k{k_used}_o{off}.jsonl"
                    infer.analyse(rd, L_ns, p, kinds=ACTION_KINDS, n_used=n_used, k_used=k_used, control_kinds=ckinds,
                                  wins=wins, instance_offset=off, rule_tag=f"{tag}:{ctrl_name}:n{n_used}:k{k_used}")
                    grades_all += G.grade_claims(rt, p, rd, L_ns)
                byspace, byact = collections.defaultdict(list), collections.defaultdict(list)
                for g in grades_all:
                    byspace[g["space"]].append(g)
                    byact[g["action"]].append(g)
                out.append({"controls": ctrl_name, "n": n_used, "k": k_used, **precision(grades_all),
                            "by_space": {s: precision(v) for s, v in byspace.items()},
                            "by_action": {a: precision(v) for a, v in byact.items()}})
    return out


def predicate_truth(T, rt_lock, rt):
    """Effects of every instance of rt by the lockstep-calibrated predicate (grade.predicate_effects)."""
    classes = G.effect_classes(rt_lock)
    diffs, objs = {}, {}
    from .truth.symbolize import symbolized_diff
    for ins in rt.instances:
        p = rt.snap_pair(ins)
        if p:
            diffs[ins["begin_seq"]] = symbolized_diff(T, *p)
            objs[ins["begin_seq"]] = (G.object_names(T, p[0]), G.object_names(T, p[1]))
    ambient = set()
    for ins in rt.instances:
        if ins["kind"] in G.CONTROL_KINDS and ins["begin_seq"] in diffs:
            ambient |= {G.ambient_key(n) for n in diffs[ins["begin_seq"]]}
    eff = {}
    for ins in rt.instances:
        d = diffs.get(ins["begin_seq"])
        if d is None:
            continue
        pe = G.predicate_effects(classes, ins["kind"], ins["spec"], d, *objs[ins["begin_seq"]])
        unres = {n: v for n, v in d.items() if v["kind"] == "heap_unresolved" and G.ambient_key(n) not in ambient}
        eff[ins["begin_seq"]] = {"effects": pe, "unresolved": unres, "all": d}
    return eff, ambient


def predicate_validation(T, rt_lock):
    """Agreement of the predicate with the exact lockstep effect sets (element level)."""
    eff, _ = predicate_truth(T, rt_lock, rt_lock)
    tp = fp = fn = 0
    by = collections.defaultdict(lambda: [0, 0, 0])
    for ins in rt_lock.instances:
        if ins["kind"] in G.CONTROL_KINDS or ins["begin_seq"] not in rt_lock.eff:
            continue
        ex = set(rt_lock.eff[ins["begin_seq"]]["effects"])
        pr = set(eff[ins["begin_seq"]]["effects"])
        a, b, c = len(ex & pr), len(pr - ex), len(ex - pr)
        tp, fp, fn = tp + a, fp + b, fn + c
        x = by[ins["kind"]]
        x[0] += a; x[1] += b; x[2] += c
    return {"tp": tp, "fp": fp, "fn": fn, "by_kind": {k: {"tp": v[0], "fp": v[1], "fn": v[2]} for k, v in by.items()}}


def run_live(run_dir: Path, build_dir: Path, truth_dir: Path, lockstep_dir: Path, multipliers=(1,), L_ms=None) -> dict:
    run_dir, build_dir, truth_dir = Path(run_dir), Path(build_dir), Path(truth_dir)
    vm = json.loads((build_dir / "varmap.json").read_text())
    T = Truth(truth_dir)
    rt_lock = G.RunTruth(T, lockstep_dir)
    rt_lock.effects()
    rt = G.RunTruth(T, run_dir)
    rt.eff, rt.ambient = predicate_truth(T, rt_lock, rt)
    rd = infer.RunData(run_dir, vm)
    gdir = truth_dir / "grading" / run_dir.name
    gdir.mkdir(parents=True, exist_ok=True)
    adir = run_dir / "analysis"
    shutil.rmtree(adir, ignore_errors=True)
    adir.mkdir()
    res = {"run": run_dir.name, "base_interval_ms": rd.interval_ms, "lockstep_reference": Path(lockstep_dir).name,
           "predicate_validation_on_lockstep": predicate_validation(T, rt_lock)}
    # instrument cost and the revert limit: word changes seen at each simulated interval
    res["by_interval"] = {}
    controls = {"none": (), "bare_mark": ("noop",), "placebo": ("noop_gs", "noop_rcon"), "all": G.CONTROL_KINDS}
    for m in multipliers:
        rdm = rd if m == 1 else infer.coarsen(rd, m)
        import numpy as np
        eff_iv = float(np.median(np.diff(rdm.s_start)) / 1e6) if len(rdm.s_start) > 1 else 0.0
        L_ns = int((L_ms if L_ms else max(300.0, 2 * eff_iv + 100)) * 1e6)
        words = sum(len(x[1]) for v in rdm.by_sample.values() for x in v)
        cov_by_L = {}
        for Lc in sorted({L_ns, int(1000e6), int(300e6)}):
            if Lc < L_ns:
                continue
            rows, save_only = G.coverage(rt, rdm, Lc)
            cov, so = coverage_table(rows, save_only)
            cov_by_L[str(int(Lc / 1e6))] = cov
        res["by_interval"][f"x{m}"] = {"effective_interval_ms": round(eff_iv, 1), "L_ms": L_ns / 1e6,
                                       "samples": len(rdm.s_no), "word_changes_logged": words,
                                       "revert_stats": getattr(rdm, "revert_stats", None),
                                       "coverage_by_L": cov_by_L, "save_only": so,
                                       "attribution": _sweep(rdm, rt, adir, L_ns, controls, tag=f"_x{m}")}
    # save attribution (independent of the interval)
    ssweep = []
    n_inst = collections.Counter(i["kind"] for i in rd.instances)
    for ctrl_name, ckinds in controls.items():
        nk = sum(n_inst[k] for k in ckinds)
        for n_used in (1, 3, 5):
            for k_used in (sorted({0, nk}) if ckinds else [0]):
                grades_all = []
                for off in range(0, 5 - n_used + 1):
                    p = adir / f"saveclaims_{ctrl_name}_n{n_used}_k{k_used}_o{off}.jsonl"
                    infer.analyse_saves(rd, p, kinds=ACTION_KINDS, n_used=n_used, k_used=k_used, control_kinds=ckinds,
                                        instance_offset=off, rule_tag=f":{ctrl_name}:n{n_used}:k{k_used}")
                    grades_all += G.grade_save_claims(rt, p)
                byact = collections.defaultdict(list)
                for g in grades_all:
                    byact[g["action"]].append(g)
                ssweep.append({"controls": ctrl_name, "n": n_used, "k": k_used, **precision(grades_all),
                               "by_action": {a: precision(v) for a, v in byact.items()},
                               "bystander_keys": collections.Counter("|".join(map(str, g["key"])) for g in grades_all if g["grade"] == "BYSTANDER").most_common(10)})
    res["save_attribution"] = ssweep
    (gdir / "live_result.json").write_text(json.dumps(res, indent=1))
    return res
