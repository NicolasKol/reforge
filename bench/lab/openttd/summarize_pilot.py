"""
summarize_pilot.py - every table of PILOT_BUILD.md from the per-build files (nothing recomputed by hand).

    python summarize_pilot.py
Reads:  <lab>/truth/<rel>/<cfg>/{build_receipt.json, truth/oracle_report.json, truth/crosscheck.json,
        truth/control_totals.json, claims/grades.json, claims/grades_by_origin.json}
        <lab>/claims/<rel>_<cfg>/{resemblance.json, claims.jsonl}, <lab>/truth/pairs/*.json
Writes: <REFORGE_REPORTS>/pilot_openttd/tables.md and tables.json
The reference column (GAME) is empty: no other program's statistics are kept in the repository.
"""
import collections
import json
import os
import statistics
import sys
from pathlib import Path
from targets.lab import lab, reports

LAB = lab("openttd")
OUT = reports("pilot_openttd")
CONFIGS = ["P", "noltcg", "noicf", "Od"]
RELEASES = ["15.2", "15.3"]
GAME = {}      # no reference program's statistics are kept in the repository


def J(p):
    return json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).is_file() else None


def table(h, rows):
    out = ["| " + " | ".join(h) + " |", "|" + "|".join("---" for _ in h) + "|"]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


def all_function_sizes(claims_path):
    sizes = []
    for line in Path(claims_path).read_text(encoding="utf-8").splitlines():
        c = json.loads(line)
        if c["kind"] == "function_start" and c["attrs"].get("extent_end") is not None:
            sizes.append(c["attrs"]["extent_end"] - c["address"])
    return sizes


def main(argv=None):
    OUT.mkdir(parents=True, exist_ok=True)
    md, js = [], {"builds": {}, "game": GAME}
    builds = [(r, c) for r in RELEASES for c in CONFIGS if (LAB / "truth" / r / c / "build_receipt.json").is_file()]
    # ---------------- builds
    rows = []
    for r, c in builds:
        rc = J(LAB / "truth" / r / c / "build_receipt.json")
        a = rc.get("artifacts", {})
        sm = rc.get("smoke_run", {})
        rows.append([r, c, rc["status"], rc.get("build", {}).get("seconds"), a.get("exe", {}).get("size_bytes"), a.get("pdb", {}).get("size_bytes"),
                     (a.get("exe", {}).get("sha256") or "")[:12], sm.get("exit_code"), sm.get("exit_save_written"), sm.get("graphics_set_in_config")])
        js["builds"]["%s/%s" % (r, c)] = {"receipt_status": rc["status"], "exe_sha256": a.get("exe", {}).get("sha256")}
    md += ["## Builds", "", table(["release", "config", "status", "build s", "exe bytes", "pdb bytes", "exe sha256", "smoke exit", "exit save", "graphics"], rows), ""]
    import re
    frows = []
    for r, c in builds:
        rc = J(LAB / "truth" / r / c / "build_receipt.json")
        fp = rc.get("flags_passed", {})
        sets = fp.get("compile_flag_sets", [])
        main_set = next((s for s in sets if any("openttd_lib" in (s.get("example_source") or "") or "src" in (s.get("example_source") or "") for _ in [0])), sets[0] if sets else None)
        opt = [f for f in (main_set or {}).get("flags", []) if re.match(r"^[/-](O[bdx12]?|GL|MD|MT|Z7|Zi|EH|GR|GS|guard|std:|Gy|Oi|sdl)", f)]
        lk = next((x for x in fp.get("link_commands", []) if "openttd.rsp" in x), "")
        lf = sorted({t for t in lk.split() if t.startswith("/") and t.upper().split(":")[0] in ("/OPT", "/LTCG", "/DEBUG", "/INCREMENTAL", "/MAP", "/PDBALTPATH", "/GUARD", "/SUBSYSTEM", "/MAPINFO")})
        frows.append([r, c, (main_set or {}).get("count"), " ".join(opt), " ".join(lf)])
    md += ["### Flags as passed (from ninja's command log; the largest compile flag set, i.e. the OpenTTD units, and the openttd.exe link)", "",
           table(["release", "config", "units with this set", "compiler (selected switches)", "linker (selected switches)"], frows), ""]
    deps = J(LAB / "truth" / builds[0][0] / builds[0][1] / "build_receipt.json")["dependencies"]["packages"] if builds else []
    md += ["### Dependencies (vcpkg, triplet x64-windows-static-md; identical for all builds)", "",
           table(["package", "version", "port version", "abi"], [[p["Package"], p["Version"], p.get("Port-Version") or "", (p.get("Abi") or "")[:16]] for p in deps]), ""]
    # ---------------- oracle
    rows = []
    for r, c in builds:
        o = J(LAB / "truth" / r / c / "truth" / "oracle_report.json")
        if not o:
            continue
        ct = o["controls"]
        oc = o["origin_counts_function_records"]
        rows.append([r, c, o["verdict"], o["function_counts"]["total"], ct["distinct_function_start_addresses"], ct["folded_groups"],
                     ct["function_records_in_folded_groups"], ct["funclet_records_by_name_convention"], ct["thunk_records"],
                     oc.get("openttd", 0), oc.get("vendored_3rdparty", 0), oc.get("vcpkg_dependency", 0), oc.get("stdlib", 0),
                     oc.get("crt_runtime", 0), oc.get("compiler_generated", 0), oc.get("unknown", 0),
                     round(o["raw_dump"]["bytes"] / 1e6), o["timing"].get("parse_seconds"), o["timing"].get("peak_rss_mb")])
    md += ["## Oracle", "", table(["release", "config", "verdict", "records", "distinct starts", "folded groups", "records in folded groups",
                                   "funclets", "thunks", "openttd", "vendored", "vcpkg", "stdlib", "crt", "compiler-gen", "unknown",
                                   "raw dump MB", "parse s", "peak MB"], rows), ""]
    rows = []
    for r, c in builds:
        o = J(LAB / "truth" / r / c / "truth" / "oracle_report.json")
        if not o:
            continue
        ct = o["controls"]
        sc = ct["source_checksums"]
        rows.append([r, c, ct["pdb_matches_exe_rsds"], ct["both_enumerations_return_the_same_ids"], ct["section_headers_in_pdb_equal_exe"],
                     sc.get("source files of the release checkout named by line records"), sc.get("  checksum equals sha256 of the file in the checkout"),
                     sc.get("  checksum DIFFERS from the file in the checkout", 0), ct["function_records_without_range"]])
    md += ["### Oracle controls", "", table(["release", "config", "GUID+age = exe", "walk = global enumeration", "section headers equal",
                                             "checkout files named by lines", "sha256 equal", "sha256 differs", "records without range"], rows), ""]
    # ---------------- cross-checks
    rows, rows2, rows3 = [], [], []
    expl_all = collections.Counter()
    for r, c in builds:
        x = J(LAB / "truth" / r / c / "truth" / "crosscheck.json")
        t = J(LAB / "truth" / r / c / "truth" / "control_totals.json")
        if not x:
            continue
        a, b, cc = x["A_exception_table"], x["B_map_file"], x["C_class_layout"]
        g = a["group_vs_pdb"]
        rows.append([r, c, a["exception_entries"], a["chained_entries"], a["entry_groups"],
                     g.get("single entry: begin and end equal a PDB function record", 0),
                     g.get("primary entry with chained entries: begin and end equal a PDB function record", 0),
                     sum(v for k, v in g.items() if "equal a PDB function record" not in k and "thunk" not in k),
                     a["pdb_vs_group"].get("no exception entry: leaf function (bytes hold no call and no stack adjustment)", 0),
                     a["ranges_an_inclusive_end_reading_would_make_overlap"], a["end_convention"].get("gap: OVERLAP, the range ends after the next range starts", 0)])
        bc = b["counts"]
        rows2.append([r, c, bc.get("public in both, same address", 0), bc.get("public in both, DIFFERENT address", 0),
                      bc.get("PDB static function with a map static function symbol at its address", 0),
                      "%s of %s" % (bc.get("   of these with a function-flagged map symbol at the same address", 0), bc.get("distinct PDB function start addresses", 0)),
                      bc.get("map function symbol where the oracle has nothing", 0),
                      cc["counts"].get("project class compared", 0), cc["counts"].get("library class compared", 0),
                      cc["counts"].get("vftables compared", 0), cc["counts"].get("slots compared", 0),
                      x["C_class_layout_raw_spelling"]["unexplained"], x["unexplained_by_check"]["C"]])
        rows3.append([r, c, x["unexplained_by_check"]["A"], x["unexplained_by_check"]["B"], x["unexplained_by_check"]["C"],
                      sum(x["explained_by_rule"].values()), x["open_total"],
                      "; ".join("%s %d" % (k, v) for k, v in x["open_by_what"].items()) or "-",
                      (t or {}).get("equalities", {}).get("oracle starts without a function-flagged map address"),
                      (t or {}).get("equalities", {}).get("exception primary groups not at an oracle start")])
        expl_all.update(x["explained_by_rule"])
    md += ["## Cross-checks", "", "### A. exception directory against PDB ranges", "",
           table(["release", "config", "entries", "chained", "groups", "single = record", "chained group = record", "group differs",
                  "PDB ranges w/o entry, leaf", "adjacent ranges (inclusive end would overlap)", "overlaps"], rows), "",
           "### B. map file, C. compiler class layout", "",
           table(["release", "config", "publics same addr", "publics diff addr", "statics at PDB static fn", "PDB starts with map fn symbol",
                  "map fn symbol, oracle nothing", "C project classes", "C library classes", "C vftables", "C slots",
                  "C unexplained, raw spelling", "C unexplained, one spelling"], rows2), "",
           "### Disagreements: spike rules, pilot rules, open", "",
           table(["release", "config", "A unexpl.", "B unexpl.", "C unexpl.", "explained by pilot rules", "open", "open by kind",
                  "totals: oracle starts w/o map fn", "totals: exc. groups not at start"], rows3), "",
           "Pilot rules, summed over all builds:", ""] + ["- %s: %d" % kv for kv in sorted(expl_all.items())] + [""]
    drows = []
    for r, c in builds:
        x = J(LAB / "truth" / r / c / "truth" / "crosscheck.json")
        d = (x or {}).get("D_second_pdb_reader")
        if d and "skipped" not in d:
            drows.append([r, c, d["function_records_oracle"], d["procedure_records_second_reader"], d["equal_on_rva_length_name"],
                          d["only_in_oracle"], d["only_in_second_reader"], "%s / %s" % (d["thunks_equal_on_rva_length_name"], d["thunk_records_oracle"])])
    md += ["### D. second PDB reader (llvm-pdbutil 23.1.6, no DIA) against the oracle", "",
           table(["release", "config", "oracle records", "LLVM procedure records", "equal on rva, length, name", "only oracle", "only LLVM",
                  "thunks equal / oracle"], drows), ""]
    mu = J(LAB / "truth" / "15.3" / "P" / "truth" / "mutation_check.json")
    if mu:
        md += ["### Seeded faults (15.3/P): do the checks with the pilot's rules still see a wrong oracle?", "",
               table(["fault", "ranges", "A unexplained (spike)", "B unexplained (spike)", "open after pilot rules"],
                     [[k, v["function ranges"], v["check A unexplained (spike rules)"], v["check B unexplained (spike rules)"], v["open after pilot rules"]]
                      for k, v in mu.items()]), ""]
    # ---------------- resemblance
    keys = [("functions located", "functions_located"), ("with unwind data", "functions_with_unwind_data"), ("share with unwind data %", "unwind_share_pct"),
            ("chained fragments %", "chained_pct"), ("unwind-fn size <16 %", "size_lt16_pct"), ("<32 %", "size_lt32_pct"), ("<64 %", "size_lt64_pct"),
            ("<256 %", "size_lt256_pct"), ("median", "size_median"), ("mean", "size_mean"), ("max", "size_max"),
            ("all located fns <16 bytes %", "all_lt16_pct"), ("RTTI type descriptors", "rtti_type_descriptors"),
            ("classes with vtable", "rtti_classes_with_vtable"), ("vtable slots", "vtable_slots"), ("distinct fns in slots", "vtable_distinct_functions"),
            ("slots per distinct fn", "slots_per_distinct_function"), ("shared constant return", "shared_constant_return"),
            ("identical code >3 unrelated", "identical_code_gt3"), ("entries with handler %", "with_handler_pct"),
            ("start align 16 %", "start_align16_pct"), ("0xCC in code %", "code_cc_pct"), ("code bytes in exc. dir %", "code_bytes_described_pct"),
            ("linker", "linker_version"), ("debug entries", "debug_entries")]
    res = {}
    for r, c in builds:
        z = J(LAB / "claims" / ("%s_%s" % (r, c)) / "resemblance.json")
        if not z:
            continue
        z["unwind_share_pct"] = round(100 * z["functions_with_unwind_data"] / z["functions_located"], 1)
        sz = all_function_sizes(LAB / "claims" / ("%s_%s" % (r, c)) / "claims.jsonl")
        z["all_lt16_pct"] = round(100 * sum(1 for s in sz if s < 16) / len(sz), 1) if sz else None
        z["slots_per_distinct_function"] = round(z["vtable_slots"] / z["vtable_distinct_functions"], 1) if z["vtable_distinct_functions"] else None
        h = z["vslot_stubs_held_back"]
        z["shared_constant_return"] = "%d fn / %d slots" % (h.get("shared constant return", {}).get("functions", 0), h.get("shared constant return", {}).get("slots", 0))
        k3 = "identical code shared by more than 3 unrelated classes"
        z["identical_code_gt3"] = "%d fn / %d slots" % (h.get(k3, {}).get("functions", 0), h.get(k3, {}).get("slots", 0))
        z["debug_entries"] = ", ".join(z["debug_entries"])
        res["%s/%s" % (r, c)] = z
    js["resemblance"] = res
    cols = list(res)
    md += ["## Resemblance (from the analyst copies only)", "",
           table(["statistic", "game"] + cols, [[lab, GAME.get(k, "")] + [res[b].get(k, "") for b in cols] for lab, k in keys]), ""]
    fill_rows = []
    for b in cols:
        f = res[b]["functions_by_number_of_slots_filled"]
        bins = collections.Counter()
        for k, v in f.items():
            k = int(k)
            bins["1" if k == 1 else "2" if k == 2 else "3-4" if k <= 4 else "5-16" if k <= 16 else "17-128" if k <= 128 else ">128"] += v
        fill_rows.append([b] + [bins.get(x, 0) for x in ("1", "2", "3-4", "5-16", "17-128", ">128")] + [max(int(k) for k in f)])
    md += ["### How many distinct functions fill how many vtable slots", "",
           table(["build", "1 slot", "2", "3-4", "5-16", "17-128", ">128", "most slots one fn fills"], fill_rows), ""]
    # ---------------- baseline
    gk = ["RIGHT_UNIQUE", "RIGHT_FOLDED", "RIGHT_THUNK", "OWNER_IS_DERIVED_CLASS", "OWNER_IS_BASE_CLASS", "WRONG_SLOT", "WRONG_OWNER",
          "WRONG_NOT_A_FUNCTION_START", "UNGRADABLE_CLASS_NOT_IN_ORACLE", "UNGRADABLE_NO_FUNCTION_RECORD"]
    rows, rows_o, rows_s, rows_so, rows_cov = [], [], [], [], []
    for r, c in builds:
        g = J(LAB / "truth" / r / c / "claims" / "grades.json")
        bo = J(LAB / "truth" / r / c / "claims" / "grades_by_origin.json")
        if not g:
            continue
        rows.append([r, c, g["name_claims"]] + [g["name_grades"].get(k, 0) for k in gk])
        for o, d in sorted(bo["name_grades"].items()):
            rows_o.append([r, c, o, d.get("claims", 0)] + [d.get(k, 0) for k in gk])
        sg = collections.Counter()
        for k, v in g["start_grades"].items():
            route, grade = k.split(" -> ")
            if ":" in route:
                continue
            sg[(route, grade)] += v
        claims_n = sum(sg.values())
        rows_s.append([r, c, claims_n, sg[("pdata", "RIGHT_FUNCTION_START")], sg[("gap", "RIGHT_FUNCTION_START")],
                       sg[("gap", "RIGHT_THUNK_START")], sg[("gap", "WRONG_INSIDE_A_FUNCTION")] + sg[("pdata", "WRONG_INSIDE_A_FUNCTION")],
                       sg[("gap", "UNGRADABLE_NOTHING_IN_ORACLE")] + sg[("pdata", "UNGRADABLE_NOTHING_IN_ORACLE")],
                       g["start_extent_pdata"].get("claimed end equals the oracle's end", 0), g["start_extent_pdata"].get("claimed end is before the oracle's end", 0)])
        for o, d in sorted(bo["start_coverage"].items()):
            rows_so.append([r, c, o, d.get("distinct starts", 0), d.get("found: exception directory", 0), d.get("found: gap walk", 0), d.get("not found", 0)])
        cv = g["name_coverage"]
        rows_cov.append([r, c, cv.get("project: function records behind a vftable slot", 0), cv.get("project:   named after their own class", 0),
                         cv.get("project:   their address is named, after another class only", 0), cv.get("project:   no name at their address", 0),
                         cv.get("project: distinct addresses behind a vftable slot", 0), cv.get("project:   address has a name", 0)])
    short = ["claims", "right unique", "right folded", "right thunk", "owner derived", "owner base", "wrong slot", "wrong owner", "not a start",
             "ungradable: class", "ungradable: record"]
    md += ["## Baseline: virtual-slot names (cd-toolbox name_vslots), graded with the spike's rules", "",
           table(["release", "config"] + short, rows), "", "### Per origin class (origin of the PDB records at the named address)", "",
           table(["release", "config", "origin"] + short, rows_o), "",
           "### Coverage of project-object virtual functions", "",
           table(["release", "config", "records behind a slot", "named after own class", "address named after another class only", "no name",
                  "distinct addresses", "address named"], rows_cov), "",
           "## Baseline: function starts (exception directory + gap walk)", "",
           table(["release", "config", "start claims", "pdata right", "gap right", "gap at thunk", "inside a function", "nothing in oracle",
                  "pdata end = oracle end", "pdata end before"], rows_s), "", "### Coverage of oracle start addresses, per origin", "",
           table(["release", "config", "origin", "distinct starts", "found: exception dir", "found: gap walk", "not found"], rows_so), ""]
    # ---------------- pairs
    rows = []
    for c in CONFIGS:
        p = J(LAB / "truth" / "pairs" / ("15.2_15.3_%s.json" % c))
        if not p:
            continue
        g = p["pair_grades"]
        rc = p["recall"]
        rows.append([c, p["names_old"], p["names_new"], g.get("RIGHT_PAIR", 0), g.get("RIGHT_PAIR_FOLDED_ONLY", 0), g.get("WRONG_PAIR", 0), g.get("UNGRADABLE", 0),
                     g.get("name only in old build (no pair)", 0), g.get("name only in new build (no pair)", 0),
                     "%s / %s" % (rc.get("all functions", {}).get("paired (any grade)", 0), rc.get("all functions", {}).get("with a true counterpart", 0)),
                     "%s / %s" % (rc.get("behind a vftable slot", {}).get("paired (any grade)", 0), rc.get("behind a vftable slot", {}).get("with a true counterpart", 0))])
    drows = []
    for c in CONFIGS:
        p = J(LAB / "truth" / "pairs" / ("15.2_15.3_%s.json" % c))
        dd = (p or {}).get("release_difference_name_unique_pairs")
        if dd:
            n = dd["name-unique pairs"]
            drows.append([c, n, "%d (%.1f %%)" % (dd["same RVA"], 100 * dd["same RVA"] / n), "%d (%.1f %%)" % (dd["same length"], 100 * dd["same length"] / n),
                          "%d (%.1f %%)" % (dd["identical bytes"], 100 * dd["identical bytes"] / n)])
    md += ["## How different the two releases are (functions whose decorated name is unique in both)", "",
           table(["config", "name-unique pairs", "same RVA", "same length", "identical bytes"], drows), ""]
    md += ["## Cross-release pairing 15.2 -> 15.3 by vslot names", "",
           table(["config", "names 15.2", "names 15.3", "right pairs", "right, folded only", "wrong pairs", "ungradable", "only in 15.2", "only in 15.3",
                  "paired / with true counterpart (all)", "paired / with true counterpart (behind a slot)"], rows), ""]
    js["markdown"] = md
    (OUT / "tables.md").write_text("\n".join(md), encoding="utf-8")
    (OUT / "tables.json").write_text(json.dumps(js, indent=1, default=str), encoding="utf-8")
    print("wrote", OUT / "tables.md")


if __name__ == "__main__":
    main(sys.argv[1:])
