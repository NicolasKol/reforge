"""Grade the intervention experiment: the outcome (prediction) and the mechanism, separately.

Outcome: census (towns, houses, population) before and after, read from the runs' records
(the game script's answers); the prediction's criterion is taken verbatim from the claim.
Mechanism: the claimed cell and reader functions named by the PDB (truth side).
Checks go to outcome/intervention/checks.jsonl in the common record shape.
"""
from __future__ import annotations

import bisect
import glob
import json
from pathlib import Path

from .. import records as R
from .symbolize import Truth


def census(run_dir: Path):
    out = {}
    for r in R.read(Path(run_dir) / "records.jsonl"):
        if r["kind"] == "step_end" and str(r["value"]).startswith("census"):
            res = r["attrs"]["result"]
            out[r["value"]] = {"towns": res["res"][0], "houses": res["res"][1], "population": res["res"][2],
                               "date": res["date"]}
        if r["kind"] == "intervention":
            out["poke"] = r["value"]
    return out


def func_at(funcs, rva):
    starts = [f["rva"] for f in funcs]
    i = bisect.bisect_right(starts, rva) - 1
    while i >= 0:
        f = funcs[i]
        if f["rva"] <= rva < f["rva"] + max(f["len"], 1):
            return f
        if rva - f["rva"] > 0x10000:
            break
        i -= 1
    return None


def grade(outcome_dir: Path, build_id: str):
    od = Path(outcome_dir)
    T = Truth(od / "truth" / build_id)
    funcs = json.loads((od / "truth" / build_id / "functions.json").read_text())
    runs = {}
    for m in ("control0", "poke0", "setting0", "poke4", "setting4"):
        g = sorted(glob.glob(str(od / "runs" / build_id / f"I_{m}_*")))
        if g:
            runs[m] = g[-1]
    cen = {m: census(r) for m, r in runs.items()}
    claims = list(R.read(od / "intervention" / build_id / "claims.jsonl"))
    log = R.RecordLog(od / "intervention" / build_id / "checks.jsonl", claims[0]["run_id"], claims[0]["binary_sha256"], 0)
    growth = {m: c["census_day90"]["houses"] - c["census_before"]["houses"] for m, c in cen.items() if "census_day90" in c}
    pop = {m: c["census_day90"]["population"] - c["census_before"]["population"] for m, c in cen.items() if "census_day90" in c}
    g = growth
    p1 = (g["poke0"] <= g["setting0"] + 2 and g["control0"] >= g["poke0"] + 10) if {"poke0", "setting0", "control0"} <= set(g) else None
    p2 = (g["poke4"] >= g["control0"] + 5 and abs(g["poke4"] - g["setting4"]) <= max(3, 0.3 * g["setting4"])) if {"poke4", "setting4", "control0"} <= set(g) else None
    # parts of P1's criterion, so a failure can be told apart: "poke acts like setting" vs "control grows"
    p1_parts = {"poke_like_setting": g.get("poke0", 0) <= g.get("setting0", 0) + 2,
                "control_grows_10_more": g.get("control0", 0) >= g.get("poke0", 0) + 10} if "poke0" in g else None
    res = {"runs": {m: Path(r).name for m, r in runs.items()}, "census": cen, "house_growth": growth,
           "population_growth": pop, "P1_holds": p1, "P1_parts": p1_parts, "P2_holds": p2}
    for c in claims:
        if c["kind"] == "prediction":
            pid = c["attrs"].get("id", "P1")
            log.write("check", "prediction_outcome", evidence=[{"file": "intervention/claims.jsonl", "seq": c["seq"]}],
                      value={"id": pid, "holds": p1 if pid == "P1" else p2, "house_growth": growth, "population_growth": pop,
                             "parts": p1_parts if pid == "P1" else None},
                      route="grade:intervention:v1", attrs={"criterion": c["value"]["criterion"]})
        elif c["kind"] == "cell_holds_setting":
            n = T.name_rva(c["address"])
            ok = n["name"] == "G:_settings_game.economy.town_growth_rate"
            res["cell_truth_name"] = n["name"]
            log.write("check", "cell_identity", address=c["address"], evidence=[{"file": "intervention/claims.jsonl", "seq": c["seq"]}],
                      value={"truth_name": n["name"], "right": ok}, route="grade:intervention:v1")
        elif c["kind"] == "mechanism_readers":
            names = {}
            for f in c["value"]["reader_functions"]:
                fr = func_at(funcs, f)
                names[hex(f)] = {"function": fr["names"][:3] if fr else None,
                                 "function_start": hex(fr["rva"]) if fr else None,
                                 "claimed_address_is_start": bool(fr and fr["rva"] == f)}
            res["reader_functions_truth"] = names
            log.write("check", "mechanism_readers", address=c["address"], evidence=[{"file": "intervention/claims.jsonl", "seq": c["seq"]}],
                      value=names, route="grade:intervention:v1")
    log.close()
    (od / "intervention" / build_id / "result.json").write_text(json.dumps(res, indent=1))
    return res
