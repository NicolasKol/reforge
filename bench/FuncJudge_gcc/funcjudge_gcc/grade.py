"""Grade every arm against truth and write tables, row files and checks.

Arms (folders under --results):
  unwind          REA's .eh_frame reader             (rea-<v>/…/unwind.json)
  ghidra-old      stock Ghidra, older version         (ghidra-<old>/…/body_ranges.jsonl)
  ghidra-new      stock Ghidra, newer version         (ghidra-<new>/…/body_ranges.jsonl)
  rea             REA through its Ghidra provider     (rea-<v>/…/functions.jsonl)
  stored          the lab's stored Ghidra output      (<lab>/…/stripped/ghidra_decompile/functions.jsonl)
                  graded only to cross-check this grader against the existing join

Output (under <results>/grade/):
  claims/<arm>/<program>__<level>.jsonl   neutral claim records
  truth_rows.csv, claim_rows.csv          one row per (arm, truth function) / (arm, claim)
  diff_*.csv                              function-by-function differences between arms
  tables.md                               every table of the report
  checks.md                               control totals and cross-checks of the grader itself
  summary.json                            the numbers behind tables.md
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from funcjudge_gcc import calls as call_oracle  # noqa: E402
from funcjudge_gcc import claims as C  # noqa: E402
from funcjudge_gcc import score as S  # noqa: E402
from adapters.ghidra_inventory.common import LAB_ROOT, read_binlist, split_rel  # noqa: E402
from funcjudge_gcc.truth import load_truth  # noqa: E402

LEVELS = ["O0", "O1", "O2", "O3"]
CLASSES = ["dwarf_entry", "dwarf_fragment", "dwarf_interior", "symtab_func", "plt", "other_exec", "non_exec"]


def pct(a, b):
    return "–" if not b else f"{100.0 * a / b:.1f} %"


def md_table(header: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    return "\n".join(out) + "\n"


def load_arm_claims(arm: str, cfg: dict, results: Path, program: str, level: str, sha: str):
    """Returns (claims, adapter_stats) or (None, reason)."""
    if arm == "stored":
        p = LAB_ROOT / program / level / "stripped" / "ghidra_decompile"
        rep = json.loads((p / "report.json").read_text(encoding="utf-8"))
        if rep["binary_sha256"] != sha:
            return None, "stored report is for another binary"
        return C.ghidra_from_pipeline_functions(p / "functions.jsonl", sha, rep["ghidra_version"]), {}
    base = results / cfg[arm] / program / level
    if arm in ("ghidra-old", "ghidra-new"):
        if not (base / "meta.json").exists():
            return None, "no result"
        meta = json.loads((base / "meta.json").read_text(encoding="utf-8"))
        if meta["binary_sha256"] != sha:
            return None, "result is for another binary"
        cl = C.ghidra_from_body_ranges(base / "body_ranges.jsonl", sha)
        return cl, {"seconds": meta["analyze_headless_seconds"], "convention_checked": len(cl)}
    if not (base / "meta.json").exists():
        return None, "no result"
    meta = json.loads((base / "meta.json").read_text(encoding="utf-8"))
    if meta["binary_sha256"] != sha:
        return None, "result is for another binary"
    version = meta["rea_version_env"]
    if arm == "unwind":
        cl, st = C.rea_unwind(base / "unwind.json", sha, version)
        st["seconds"] = meta["unwind"]["seconds"]
        return cl, st
    cl, st = C.rea_functions(base / "functions.jsonl", sha, version)
    st["seconds"] = meta["session"]["session_seconds"]
    st["first_query_seconds"] = meta["session"]["first_query_seconds"]
    st["procedures_listed"] = meta["session"]["procedures_listed"]
    st["errors"] = len(meta["session"]["errors"])
    return cl, st


def aggregate(rows: list[dict]) -> dict:
    """Totals over truth rows of one arm."""
    found = [r for r in rows if r["found"]]
    ext = [r for r in found if r["has_extent"]]
    t_bytes = sum(r["truth_bytes"] for r in ext)
    inter = sum(r["inter"] for r in ext)
    extra = sum(r["extra"] for r in ext)
    return {
        "truth": len(rows), "found": len(found), "exact": sum(1 for r in ext if r["exact"]),
        "exact_ignoring_padding": sum(1 for r in ext if r["exact_ignoring_padding"]),
        "missing_padding": sum(r["missing_padding"] for r in ext),
        "truth_bytes_all": sum(r["truth_bytes"] for r in rows),
        "truth_bytes_found": t_bytes, "inter": inter, "missing": t_bytes - inter, "extra": extra,
        "extra_in_other_function": sum(r["extra_in_other_function"] for r in ext),
        "covered_by_any_claim": sum(r["covered_by_any_claim"] for r in rows),
    }


def agg_row(label, a):
    union = a["truth_bytes_found"] + a["extra"]
    return [label, a["truth"], a["found"], pct(a["found"], a["truth"]), a["exact"], pct(a["exact"], a["truth"]),
            a["exact_ignoring_padding"], pct(a["exact_ignoring_padding"], a["truth"]),
            pct(a["exact_ignoring_padding"], a["found"]), a["missing"], a["missing"] - a["missing_padding"], a["extra"], pct(a["inter"], union),
            pct(a["covered_by_any_claim"], a["truth_bytes_all"])]


AGG_HEADER = ["", "true functions", "starts found", "start recall", "exact extents", "exact / true",
              "exact ignoring padding", "… / true", "… / found", "bytes missing", "of these not padding",
              "bytes extra", "byte agreement", "true bytes inside any claimed body"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--ghidra-old", default="ghidra-12.0.3")
    ap.add_argument("--ghidra-new", default="ghidra-12.2")
    ap.add_argument("--rea", default="rea-6.10.1")
    ap.add_argument("--pass-b", default="passB", help="folder with a second pass of ghidra-new and rea, if present")
    ap.add_argument("--out", default="grade", help="output folder name under --results")
    a = ap.parse_args()
    results = Path(a.results)
    out = results / a.out
    out.mkdir(parents=True, exist_ok=True)
    cfg = {"unwind": a.rea, "rea": a.rea, "ghidra-old": a.ghidra_old, "ghidra-new": a.ghidra_new}
    arms = ["unwind", "ghidra-old", "ghidra-new", "rea", "stored"]
    arm_title = {"unwind": f"REA unwind reader ({a.rea})", "ghidra-old": f"stock {a.ghidra_old}",
                 "ghidra-new": f"stock {a.ghidra_new}", "rea": f"REA via Ghidra ({a.rea})",
                 "stored": "stored lab output (Ghidra 12.0.3, min/max only)"}

    truth_rows: list[dict] = []
    claim_rows: list[dict] = []
    diffs = {"rea_vs_ghidra-new": [], "ghidra-old_vs_ghidra-new": [], "stored_vs_ghidra-old": [],
             "rea_passA_vs_passB": [], "ghidra-new_passA_vs_passB": []}
    checks = {"binaries": 0, "layout_identical": 0, "truth_functions": Counter(), "entry_source": Counter(),
              "symtab_size": Counter(), "symtab_disagreements": [], "truth_notes": [],
              "convention_checked": Counter(), "missing_results": [], "adapter_other_limitations": Counter(),
              "non_default_space": 0, "rea_errors": 0, "one_byte": defaultdict(Counter),
              "join": Counter(), "join_disagreements": [], "objdump": Counter(), "objdump_unparsed": [],
              "calls_vs_pipeline": Counter(), "padding_kinds": Counter(), "seconds": defaultdict(list), "passb": Counter()}
    call_rows: list[dict] = []
    all_claims: dict = {}

    for rel in read_binlist(a.list):
        program, level = split_rel(rel)
        t = load_truth(LAB_ROOT, program, level)
        checks["binaries"] += 1
        checks["layout_identical"] += t.layout_identical
        checks["truth_functions"][level] += len(t.functions)
        checks["truth_notes"] += [f"{program}/{level}: {n}" for n in t.notes]
        for f in t.functions:
            checks["entry_source"][f.entry_source] += 1
            checks["symtab_size"][{True: "agrees", False: "DISAGREES", None: "no symbol at entry"}[f.symtab_size_agrees]] += 1
            if f.symtab_size_agrees is False:
                checks["symtab_disagreements"].append(f"{program}/{level} {f.name} entry {f.entry:#x} ranges {f.ranges}")

        co = call_oracle.build(t, LAB_ROOT / program / level / "debug" / "bin" / program)
        for k in ("instructions", "direct_calls", "indirect_calls", "direct_jumps", "indirect_jumps", "unparsed", "padding_instructions"):
            checks["objdump"][k] += co.stats[k]
        checks["objdump"]["nop_like_not_counted_as_padding"] += co.stats.get("nop_like_not_counted_as_padding", 0)
        for k, v in co.stats.get("padding_kinds", {}).items():
            checks["padding_kinds"][k] += v
        checks["objdump_unparsed"] += co.stats["unparsed_examples"]

        per_arm = {}
        for arm in arms:
            cl, st = load_arm_claims(arm, cfg, results, program, level, t.stripped_sha256)
            if cl is None:
                checks["missing_results"].append(f"{arm} {program}/{level}: {st}")
                continue
            per_arm[arm] = cl
            all_claims[(arm, program, level)] = cl
            if "seconds" in st:
                checks["seconds"][arm].append(st["seconds"])
            if "first_query_seconds" in st:
                checks["seconds"]["rea first query"].append(st["first_query_seconds"])
            checks["convention_checked"][arm] += st.get("convention_checked", 0)
            checks["non_default_space"] += st.get("non_default_space", 0)
            checks["rea_errors"] += st.get("errors", 0)
            for k, v in (st.get("other_limitations") or {}).items():
                checks["adapter_other_limitations"][k] += v
            if arm != "stored":
                d = out / "claims" / arm
                d.mkdir(parents=True, exist_ok=True)
                with open(d / f"{program}__{level}.jsonl", "w", encoding="utf-8") as fh:
                    for c in cl:
                        fh.write(json.dumps(c, sort_keys=True) + "\n")
            tr, cr = (S.score_ranges if arm == "unwind" else S.score_functions)(t, cl, co.padding)
            for r in tr:
                r.update({"arm": arm, "program": program, "level": level})
                if r["truth_bytes"] == 1:
                    checks["one_byte"][arm]["n"] += 1
                    checks["one_byte"][arm]["found"] += r["found"]
                    checks["one_byte"][arm]["exact"] += bool(r.get("exact"))
                    checks["one_byte"][arm]["tool_bytes_is_1"] += r.get("tool_bytes") == 1
            for r in cr:
                r.update({"arm": arm, "program": program, "level": level})
            truth_rows += tr
            claim_rows += cr

        # ── differences between arms, function by function ────────────────
        def add_diff(key, left, right):
            if left in per_arm and right in per_arm:
                for r in S.diff_function_claims(per_arm[left], per_arm[right]):
                    r.update({"program": program, "level": level,
                              "class": t.classify_start(r["address"])})
                    diffs[key].append(r)
        add_diff("rea_vs_ghidra-new", "rea", "ghidra-new")
        add_diff("ghidra-old_vs_ghidra-new", "ghidra-old", "ghidra-new")
        # second pass (repeatability)
        for key, arm, loader in (("rea_passA_vs_passB", "rea", "rea"), ("ghidra-new_passA_vs_passB", "ghidra-new", "ghidra-new")):
            cfg_b = {k: f"{a.pass_b}/{v}" for k, v in cfg.items()}
            cl_b, _st = load_arm_claims(loader, cfg_b, results, program, level, t.stripped_sha256)
            if cl_b is None or arm not in per_arm:
                continue
            checks["passb"][key + ":binaries"] += 1
            same = json.dumps(per_arm[arm], sort_keys=True) == json.dumps(cl_b, sort_keys=True)
            checks["passb"][key + ":claims identical"] += same
            if not same:
                for r in S.diff_function_claims(per_arm[arm], cl_b):
                    if r["status"] != "same_body":
                        r.update({"program": program, "level": level, "class": t.classify_start(r["address"])})
                        diffs[key].append(r)

        # ── cross-check against the existing join (stored 12.0.3 output) ──
        jf = LAB_ROOT / program / level / "stripped" / "join_oracles_ghidra" / "joined_functions.jsonl"
        if "stored" in per_arm and jf.exists():
            mine = {r["dwarf_function_id"]: r for r in truth_rows
                    if r["arm"] == "stored" and r["program"] == program and r["level"] == level}
            for line in jf.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                j = json.loads(line)
                m = mine.get(j["dwarf_function_id"])
                if m is None:
                    checks["join"]["join rows without a range (not truth functions here)"] += 1
                    if j.get("dwarf_total_range_bytes"):
                        checks["join_disagreements"].append(f"{program}/{level} {j['dwarf_function_name']}: join has range bytes, grader has no truth function")
                    continue
                checks["join"]["join rows that are truth functions"] += 1
                if j["dwarf_total_range_bytes"] != m["truth_bytes"]:
                    checks["join"]["TRUE SIZE DIFFERS"] += 1
                    checks["join_disagreements"].append(f"{program}/{level} {m['name']}: size join {j['dwarf_total_range_bytes']} grader {m['truth_bytes']}")
                if j["ghidra_entry_va"] is None:
                    checks["join"]["join: no Ghidra function | grader: " + ("found" if m["found"] else "not found")] += 1
                    continue
                if j["ghidra_entry_va"] == m["entry"]:
                    if not m["found"]:
                        checks["join"]["JOIN MATCHED AT ENTRY, GRADER DID NOT"] += 1
                        continue
                    if j["pc_overlap_bytes"] == m["inter"]:
                        checks["join"]["same Ghidra function, same overlap bytes"] += 1
                    else:
                        checks["join"]["same Ghidra function, OVERLAP DIFFERS"] += 1
                        checks["join_disagreements"].append(f"{program}/{level} {m['name']}: overlap join {j['pc_overlap_bytes']} grader {m['inter']}")
                else:
                    checks["join"]["join matched a Ghidra function that does not start at the true entry | grader: "
                                   + ("found" if m["found"] else "not found")] += 1
                    checks["join_disagreements"].append(
                        f"{program}/{level} {m['name']}: true entry {m['entry']:#x}, join matched Ghidra function at {j['ghidra_entry_va']:#x} "
                        f"(overlap {j['pc_overlap_bytes']} of {j['dwarf_total_range_bytes']})")

        # ── call edges (secondary oracle) against REA's caller/callee lists ──
        if "rea" in per_arm:
            idx = {c["address"]: c for c in per_arm["rea"]}
            entries = {f.entry for f in t.functions}
            exact_by_entry = {r["entry"]: r.get("exact", False) for r in truth_rows
                              if r["arm"] == "rea" and r["program"] == program and r["level"] == level}
            for f in t.functions:
                c = idx.get(f.entry)
                if c is None:
                    continue
                e = co.per_function[f.entry]
                rep_callees = {int(x, 16) for x in c["value"]["callees"] if x and ":" not in x}
                rep_callers = {int(x, 16) for x in c["value"]["callers"] if x and ":" not in x}
                true_callees = e.calls | e.tail_jumps
                true_callers = co.callers.get(f.entry, set())
                call_rows.append({
                    "program": program, "level": level, "name": f.name, "entry": f.entry,
                    "extent_exact": exact_by_entry.get(f.entry, False),
                    "callees_status": c["labels"]["callees_status"], "callers_status": c["labels"]["callers_status"],
                    "coverage_status": c["labels"]["coverage_status"], "coverage_limited": c["labels"]["coverage_limited"],
                    "has_unresolved_calls": c["labels"]["has_unresolved_calls"],
                    "true_indirect_calls": e.indirect_calls,
                    "callees_exact": rep_callees == true_callees,
                    "callees_missing": len(true_callees - rep_callees), "callees_extra": len(rep_callees - true_callees),
                    "callers_exact": (rep_callers & entries) == true_callers,
                    "callers_missing": len(true_callers - rep_callers),
                    "callers_missing_that_the_tool_does_not_list_as_functions": len({x for x in true_callers - rep_callers if x not in idx}),
                    "callers_extra": len((rep_callers & entries) - true_callers),
                    "call_sites_outside_truth_functions": co.outside_callers.get(f.entry, 0),
                })
            # the call oracle itself, against the pipeline's call list for the newer Ghidra (same binary)
            pc = results / cfg["ghidra-new"] / program / level / "ghidra_decompile" / "calls.jsonl"
            g_exact = {r["entry"] for r in truth_rows if r["arm"] == "ghidra-new" and r["program"] == program
                       and r["level"] == level and r.get("exact")}
            if pc.exists():
                by_caller = defaultdict(set)
                for line in pc.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        r = json.loads(line)
                        if r["call_kind"] == "DIRECT" and r["callee_entry_va"] is not None:
                            by_caller[r["caller_entry_va"]].add(r["callee_entry_va"])
                for f in t.functions:
                    if f.entry in g_exact:
                        e = co.per_function[f.entry]
                        agree = by_caller.get(f.entry, set()) == (e.calls | e.tail_jumps)
                        checks["calls_vs_pipeline"][f"{level}: " + ("same callee set" if agree else "different callee set")] += 1

    # ══ write row files ═══════════════════════════════════════════════════
    def write_csv(name, rows, fields):
        with open(out / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})

    write_csv("truth_rows.csv", truth_rows,
              ["arm", "program", "level", "name", "dwarf_function_id", "entry", "truth_bytes", "truth_n_ranges",
               "found", "has_extent", "exact", "exact_ignoring_padding", "missing_padding", "tool_bytes", "tool_n_ranges", "inter", "missing", "extra",
               "extra_in_other_function", "covered_by_any_claim"])
    label_keys = sorted({k for r in claim_rows for k in r["labels"]})
    flat = [{**r, **{"label_" + k: r["labels"].get(k) for k in label_keys}} for r in claim_rows]
    write_csv("claim_rows.csv", flat, ["arm", "program", "level", "address", "class", "name", "bytes", "n_ranges"]
              + ["label_" + k for k in label_keys])
    for key, rows in diffs.items():
        write_csv(f"diff_{key}.csv", [r for r in rows if r["status"] != "same_body" or r.get("flag_differences") or r.get("name_differs")],
                  ["program", "level", "address", "class", "status", "left", "right", "flag_differences",
                   "name_differs", "left_name", "right_name"])
    write_csv("call_rows.csv", call_rows, list(call_rows[0].keys()) if call_rows else [])

    # ══ tables ════════════════════════════════════════════════════════════
    T: list[str] = []
    summary: dict = {}
    by = defaultdict(list)
    for r in truth_rows:
        by[(r["arm"], r["level"])].append(r)
        by[(r["arm"], "all")].append(r)
        by[(r["arm"], "program", r["program"])].append(r)
    graded_arms = [x for x in ["unwind", "ghidra-old", "ghidra-new", "rea"] if by.get((x, "all"))]

    T.append("## T1. Function starts and extents against DWARF truth, per optimisation level\n")
    T.append("A start is found only if the tool names the exact entry address. An extent is exact only if the tool's "
             "bytes equal the true bytes of the function. Byte agreement is |true ∩ tool| / |true ∪ tool| pooled over "
             "found functions. Padding = no-op instructions (nop, nopw, nopl, xchg %ax,%ax) in the debug build's "
             "disassembly; an extent is exact ignoring padding if the tool adds nothing and misses only such bytes.\n")
    for arm in graded_arms:
        T.append(f"**{arm_title[arm]}**\n")
        rows = []
        for lv in LEVELS + ["all"]:
            ag = aggregate(by[(arm, lv)])
            summary[f"T1/{arm}/{lv}"] = ag
            rows.append(agg_row(lv, ag))
        T.append(md_table(AGG_HEADER, rows))

    T.append("## T2. The same, per program (all four levels pooled): starts found / exact extents / exact ignoring padding / true functions\n")
    programs = sorted({r["program"] for r in truth_rows})
    rows = []
    for p in programs:
        row = [p]
        for arm in graded_arms:
            ag = aggregate(by[(arm, "program", p)])
            summary[f"T2/{arm}/{p}"] = ag
            row.append(f"{ag['found']} / {ag['exact']} / {ag['exact_ignoring_padding']} / {ag['truth']}")
        rows.append(row)
    T.append(md_table(["program"] + [arm_title[x] for x in graded_arms], rows))

    T.append("## T3. What the claimed starts are, per tool and level\n")
    T.append("`dwarf_entry` true function entry (DWARF). `dwarf_fragment` first byte of a split-off part of a true "
             "function. `dwarf_interior` inside a true function, elsewhere. `symtab_func` a function symbol of the "
             "debug build outside DWARF (start-up and compiler support code). `plt` inside a .plt section. "
             "`other_exec` other executable address. `non_exec` not in an executable section of the file.\n\n"
             "Precision (user code) = dwarf_entry / (dwarf_entry + dwarf_fragment + dwarf_interior). "
             "Precision (all code) = (dwarf_entry + symtab_func) / (all classes except plt and non_exec).\n")
    cby = defaultdict(Counter)
    for r in claim_rows:
        cby[(r["arm"], r["level"])][r["class"]] += 1
        cby[(r["arm"], "all")][r["class"]] += 1
    for arm in graded_arms:
        T.append(f"**{arm_title[arm]}**\n")
        rows = []
        for lv in LEVELS + ["all"]:
            c = cby[(arm, lv)]
            user = c["dwarf_entry"] + c["dwarf_fragment"] + c["dwarf_interior"]
            allc = user + c["symtab_func"] + c["other_exec"]
            summary[f"T3/{arm}/{lv}"] = dict(c)
            rows.append([lv, sum(c.values())] + [c[k] for k in CLASSES]
                        + [pct(c["dwarf_entry"], user), pct(c["dwarf_entry"] + c["symtab_func"], allc)])
        T.append(md_table(["", "claims"] + CLASSES + ["precision (user code)", "precision (all code)"], rows))

    def diff_table(key, title, left, right):
        rows_ = diffs[key]
        if not rows_:
            T.append(f"## {title}\n\nNo data.\n")
            return
        T.append(f"## {title}\n")
        T.append(f"Left = {left}, right = {right}. One row per function address named by either side.\n")
        d = defaultdict(Counter)
        for r in rows_:
            d[r["level"]][r["status"]] += 1
            d["all"][r["status"]] += 1
            if r["status"] == "same_body" and r.get("flag_differences"):
                d[r["level"]]["same body, flag differs"] += 1
                d["all"]["same body, flag differs"] += 1
            if r["status"] in ("same_body", "different_body") and r.get("name_differs"):
                d[r["level"]]["name differs"] += 1
                d["all"]["name differs"] += 1
        cols = ["same_body", "different_body", "only_left", "only_right", "same body, flag differs", "name differs"]
        T.append(md_table(["level", "addresses"] + cols,
                          [[lv, sum(d[lv][k] for k in cols[:4])] + [d[lv][k] for k in cols] for lv in LEVELS + ["all"]]))
        summary[f"diff/{key}"] = {lv: dict(d[lv]) for lv in d}
        nd = [r for r in rows_ if r["status"] != "same_body"]
        if nd:
            T.append("Every difference:\n")
            T.append(md_table(["program", "level", "address", "what truth says the address is", "status", "left ranges [start, end)", "right ranges [start, end)"],
                              [[r["program"], r["level"], f"{r['address']:#x}", r["class"], r["status"],
                                " ".join(f"{s:#x}–{e:#x}" for s, e in (r["left"] or [])) or "–",
                                " ".join(f"{s:#x}–{e:#x}" for s, e in (r["right"] or [])) or "–"] for r in nd[:80]]))
            if len(nd) > 80:
                T.append(f"… {len(nd) - 80} more in `diff_{key}.csv`.\n")
        nm = [r for r in rows_ if r["status"] in ("same_body", "different_body") and r.get("name_differs")]
        if nm:
            cn = Counter((r["left_name"].split("_")[0] if r["left_name"] else "", r["right_name"].split("_")[0] if r["right_name"] else "") for r in nm)
            T.append("Name differences (first part of the name, left → right): "
                     + "; ".join(f"`{l}` → `{r}`: {n}" for (l, r), n in cn.most_common(12)) + "\n")

    diff_table("rea_vs_ghidra-new", "T4. REA via Ghidra against stock Ghidra of the same version, function by function",
               arm_title["rea"], arm_title["ghidra-new"])
    diff_table("ghidra-old_vs_ghidra-new", "T5. Stock Ghidra, older against newer version, function by function",
               arm_title["ghidra-old"], arm_title["ghidra-new"])

    # ── labels ──────────────────────────────────────────────────────────
    T.append("## T6. REA's own labels against outcome\n")
    T.append("One block per label. Rows are the label's values; columns count REA's function claims by what the "
             "claimed start is according to truth, and, for claims at a true entry, how many extents are exact. "
             "A label with one row never varies on this corpus.\n")
    rea_claims = [r for r in claim_rows if r["arm"] == "rea"]
    exact_at = {(r["program"], r["level"], r["entry"]): bool(r.get("exact")) for r in truth_rows if r["arm"] == "rea"}
    exact_pad_at = {(r["program"], r["level"], r["entry"]): bool(r.get("exact_ignoring_padding")) for r in truth_rows if r["arm"] == "rea"}
    label_summary = {}
    for lab in sorted({k for r in rea_claims for k in r["labels"]}):
        tab = defaultdict(Counter)
        for r in rea_claims:
            v = str(r["labels"].get(lab))
            tab[v][r["class"]] += 1
            if r["class"] == "dwarf_entry":
                tab[v]["exact" if exact_at.get((r["program"], r["level"], r["address"])) else "not_exact"] += 1
                tab[v]["exact_pad" if exact_pad_at.get((r["program"], r["level"], r["address"])) else "not_exact_pad"] += 1
        label_summary[lab] = {v: dict(c) for v, c in tab.items()}
        T.append(f"**`{lab}`**" + ("  — constant" if len(tab) == 1 else "") + "\n")
        T.append(md_table(["value", "claims"] + CLASSES + ["at true entry: exact", "not exact", "exact rate", "at true entry: exact ignoring padding", "not", "rate"],
                          [[v, sum(c[k] for k in CLASSES)] + [c[k] for k in CLASSES]
                           + [c["exact"], c["not_exact"], pct(c["exact"], c["exact"] + c["not_exact"]),
                              c["exact_pad"], c["not_exact_pad"], pct(c["exact_pad"], c["exact_pad"] + c["not_exact_pad"])]
                           for v, c in sorted(tab.items())]))
    summary["labels"] = label_summary

    T.append("## T7. REA's caller and callee lists against direct call edges from objdump\n")
    T.append("Only REA claims at a true function entry. True callees = targets of direct calls plus targets of jumps "
             "that leave the function and land on a function start or PLT stub. True callers = true functions "
             "containing such an instruction. Caller lists are compared inside the set of true functions.\n")

    def call_tab(label, outcome, extra_cols):
        tab = defaultdict(Counter)
        for r in call_rows:
            tab[str(r[label])]["n"] += 1
            tab[str(r[label])]["ok"] += bool(r[outcome])
            for col in extra_cols:
                tab[str(r[label])][col] += r[col]
        summary[f"calls/{label}/{outcome}"] = {v: dict(c) for v, c in tab.items()}
        return md_table([label, "functions", f"{outcome}", "rate"] + extra_cols,
                        [[v, c["n"], c["ok"], pct(c["ok"], c["n"])] + [c[x] for x in extra_cols] for v, c in sorted(tab.items())])
    if call_rows:
        T.append(call_tab("callees_status", "callees_exact", ["callees_missing", "callees_extra"]))
        T.append(call_tab("has_unresolved_calls", "callees_exact", ["true_indirect_calls"]))
        T.append(call_tab("callers_status", "callers_exact", ["callers_missing", "callers_missing_that_the_tool_does_not_list_as_functions", "callers_extra"]))
        T.append(call_tab("extent_exact", "callees_exact", ["callees_missing", "callees_extra"]))
        ind = Counter()
        for r in call_rows:
            ind[(r["true_indirect_calls"] > 0, r["has_unresolved_calls"])] += 1
        T.append("Functions with an indirect call in the debug build's disassembly against REA's `unresolved_calls`:\n")
        T.append(md_table(["true indirect call present", "REA lists an unresolved call", "functions"],
                          [[k[0], k[1], v] for k, v in sorted(ind.items())]))
        summary["calls/indirect_vs_unresolved"] = {str(k): v for k, v in ind.items()}

    (out / "tables.md").write_text("\n".join(T), encoding="utf-8")

    # ══ checks ════════════════════════════════════════════════════════════
    K: list[str] = ["# Grader checks and control totals\n"]
    K.append(f"- Binaries graded: {checks['binaries']}; debug and stripped build have identical loaded sections "
             f"(name, address, size, bytes; note sections excluded): {checks['layout_identical']} of {checks['binaries']}.")
    tf = checks["truth_functions"]
    K.append(f"- True functions (DWARF records with at least one address range): "
             + ", ".join(f"{lv} {tf[lv]}" for lv in LEVELS) + f", total {sum(tf.values())}.")
    K.append(f"- Entry address source: {dict(checks['entry_source'])}.")
    K.append(f"- Independent size check, ELF symbol size against the DWARF range at the entry: {dict(checks['symtab_size'])}.")
    for x in checks["symtab_disagreements"][:20]:
        K.append(f"  - {x}")
    for x in checks["truth_notes"]:
        K.append(f"  - note: {x}")
    K.append(f"- Address-convention checks that passed, per record (a failing record aborts the run): {dict(checks['convention_checked'])}.")
    K.append(f"- REA rows outside the default address space skipped by the adapter: {checks['non_default_space']}; "
             f"REA tool errors during collection: {checks['rea_errors']}.")
    K.append(f"- REA limitation texts the adapter did not recognise: {dict(checks['adapter_other_limitations']) or 'none'}.")
    K.append(f"- Results missing: {checks['missing_results'] or 'none'}.")
    K.append("\n## One-byte functions (the case a wrong end convention breaks)\n")
    K.append(md_table(["arm", "one-byte true functions", "start found", "extent exact", "tool reports exactly 1 byte"],
                      [[arm_title[x], c["n"], c["found"], c["exact"], c["tool_bytes_is_1"]] for x, c in checks["one_byte"].items()]))
    K.append("## This grader against the existing join, on the same stored Ghidra 12.0.3 output\n")
    K.append("The join (`joined_functions.jsonl`, v1.3) pairs each DWARF function with the Ghidra function of largest "
             "overlap; this grader pairs by entry address. Where both pair the same Ghidra function, the overlap in "
             "bytes must be equal.\n")
    K.append(md_table(["case", "functions"], [[k, v] for k, v in sorted(checks["join"].items())]))
    for x in checks["join_disagreements"][:40]:
        K.append(f"- {x}")
    K.append("\n## Call-edge oracle (objdump on the debug build)\n")
    K.append(f"- {dict(checks['objdump'])}; unparsed call/jump lines: {checks['objdump_unparsed'][:5] or 'none'}.")
    K.append(f"- Padding instruction kinds counted: {dict(checks['padding_kinds'].most_common(12))}.")
    K.append("- Against the pipeline's direct-call list from stock Ghidra (newer version), for true functions whose "
             f"Ghidra extent is exact: {dict(sorted(checks['calls_vs_pipeline'].items()))}.")
    K.append("\n## Repeatability (second pass)\n")
    K.append(f"- {dict(checks['passb']) or 'no second pass found'}")
    K.append("\n## Run times, seconds per binary\n")
    rows = []
    for k, v in checks["seconds"].items():
        v = sorted(v)
        rows.append([arm_title.get(k, k), len(v), f"{v[0]:.1f}", f"{v[len(v)//2]:.1f}", f"{v[-1]:.1f}", f"{sum(v):.0f}"])
    K.append(md_table(["arm", "binaries", "min", "median", "max", "sum"], rows))
    (out / "checks.md").write_text("\n".join(K) + "\n", encoding="utf-8")
    summary["checks"] = {k: (dict(v) if isinstance(v, Counter) else v) for k, v in checks.items()
                         if k not in ("one_byte", "seconds")}
    summary["checks"]["one_byte"] = {k: dict(v) for k, v in checks["one_byte"].items()}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(f"graded {checks['binaries']} binaries -> {out}")
    print("missing results:", len(checks["missing_results"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
