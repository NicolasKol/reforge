"""
summarize_toolset.py - tables of the toolset extension (PILOT_TOOLSET.md) from the per-build files.

    python summarize_toolset.py [--pairs]     (--pairs first (re)computes the cross-toolset and 15.3->16.0-RC1 pairings)
Reads the same per-build files as summarize_pilot.py, plus truth/pairs/*.json and
tools/breakpad_test_msvc14.44/result.json.  Writes reports/pilot_openttd/toolset_tables.md and .json.
"""
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bench.lab.openttd import summarize_pilot as S  # noqa: E402  (J, table, all_function_sizes, GAME, LAB, OUT)

LAB, OUT, J, table = S.LAB, S.OUT, S.J, S.table
CFGS = ["P", "noltcg", "noicf", "Od"]
TS = "-msvc14.44"


def have(rel, cfg):
    r = J(LAB / "truth" / rel / cfg / "build_receipt.json")
    return bool(r) and r.get("status") == "SUCCESS"


def graded(rel, cfg):
    return (LAB / "truth" / rel / cfg / "claims" / "grades.json").is_file()


def resemblance(rel, cfg):
    z = J(LAB / "claims" / ("%s_%s" % (rel, cfg)) / "resemblance.json")
    if not z:
        return None
    z["unwind_share_pct"] = round(100 * z["functions_with_unwind_data"] / z["functions_located"], 1)
    sz = S.all_function_sizes(LAB / "claims" / ("%s_%s" % (rel, cfg)) / "claims.jsonl")
    z["all_lt16_pct"] = round(100 * sum(1 for s in sz if s < 16) / len(sz), 1) if sz else None
    z["slots_per_distinct_function"] = round(z["vtable_slots"] / z["vtable_distinct_functions"], 1) if z["vtable_distinct_functions"] else None
    h = z["vslot_stubs_held_back"]
    z["shared_constant_return"] = "%d fn / %d slots" % (h.get("shared constant return", {}).get("functions", 0), h.get("shared constant return", {}).get("slots", 0))
    k3 = "identical code shared by more than 3 unrelated classes"
    z["identical_code_gt3"] = "%d fn / %d slots" % (h.get(k3, {}).get("functions", 0), h.get(k3, {}).get("slots", 0))
    z["debug_entries"] = ", ".join(z["debug_entries"])
    return z


KEYS = [("functions located", "functions_located"), ("share with unwind data %", "unwind_share_pct"), ("chained fragments %", "chained_pct"),
        ("unwind-fn size <16 %", "size_lt16_pct"), ("<64 %", "size_lt64_pct"), ("<256 %", "size_lt256_pct"), ("median", "size_median"),
        ("mean", "size_mean"), ("max", "size_max"), ("all located fns <16 bytes %", "all_lt16_pct"), ("RTTI type descriptors", "rtti_type_descriptors"),
        ("classes with vtable", "rtti_classes_with_vtable"), ("vtable slots", "vtable_slots"), ("distinct fns in slots", "vtable_distinct_functions"),
        ("slots per distinct fn", "slots_per_distinct_function"), ("shared constant return", "shared_constant_return"),
        ("identical code >3 unrelated", "identical_code_gt3"), ("entries with handler %", "with_handler_pct"), ("start align 16 %", "start_align16_pct"),
        ("0xCC in code %", "code_cc_pct"), ("code bytes in exc. dir %", "code_bytes_described_pct"), ("linker", "linker_version"),
        ("debug entries", "debug_entries")]
GK = ["RIGHT_UNIQUE", "RIGHT_FOLDED", "RIGHT_THUNK", "OWNER_IS_DERIVED_CLASS", "OWNER_IS_BASE_CLASS", "WRONG_SLOT", "WRONG_OWNER",
      "WRONG_NOT_A_FUNCTION_START", "UNGRADABLE_CLASS_NOT_IN_ORACLE"]


def pairs_table(files):
    rows = []
    for label, f in files:
        p = J(LAB / "truth" / "pairs" / f)
        if not p:
            continue
        g, rc, dd = p["pair_grades"], p["recall"], p["release_difference_name_unique_pairs"]
        n = dd.get("name-unique pairs", 0) or 1
        rows.append([label, p["names_old"], p["names_new"], g.get("RIGHT_PAIR", 0), g.get("RIGHT_PAIR_FOLDED_ONLY", 0), g.get("WRONG_PAIR", 0),
                     g.get("UNGRADABLE", 0), g.get("name only in old build (no pair)", 0), g.get("name only in new build (no pair)", 0),
                     "%s / %s" % (rc.get("all functions", {}).get("paired (any grade)", 0), rc.get("all functions", {}).get("with a true counterpart", 0)),
                     "%s / %s" % (rc.get("behind a vftable slot", {}).get("paired (any grade)", 0), rc.get("behind a vftable slot", {}).get("with a true counterpart", 0)),
                     "%d / %.1f %% / %.1f %% / %.1f %%" % (dd.get("name-unique pairs", 0), 100 * dd.get("same RVA", 0) / n,
                                                         100 * dd.get("same length", 0) / n, 100 * dd.get("identical bytes", 0) / n)])
    return table(["pair", "names old", "names new", "right", "right, folded only", "wrong", "ungradable", "only old", "only new",
                  "paired / true counterpart (all)", "paired / true counterpart (behind a slot)",
                  "name-unique pairs / same RVA / same length / identical bytes"], rows)


def main(argv):
    if "--pairs" in argv:
        from bench.lab.openttd import pairs_pilot
        for rel in ("15.2", "15.3"):
            for c in CFGS:
                if graded(rel, c) and graded(rel, c + TS):
                    pairs_pilot.run(rel, rel, c, c + TS)
        for c in ("P", "P" + TS):
            if graded("15.3", c) and graded("16.0-RC1", c):
                pairs_pilot.run("15.3", "16.0-RC1", c)
        if graded("15.2", "P" + TS) and graded("15.3", "P" + TS):
            pairs_pilot.run("15.2", "15.3", "P" + TS)
    md, js = [], {}
    new = [(r, c) for r in ("15.2", "15.3", "16.0-RC1") for c in [x + TS for x in CFGS] + ["P", "Piltcg", "Piltcg" + TS] if have(r, c) and (TS in c or r == "16.0-RC1" or c.startswith("Piltcg"))]
    # builds and memory
    rows, mrows = [], []
    for r, c in new:
        rc = J(LAB / "truth" / r / c / "build_receipt.json")
        a, sm, t = rc.get("artifacts", {}), rc.get("smoke_run", {}), rc.get("toolchain", {})
        rows.append([r, c, t.get("cl_banner", "")[-24:], t.get("link_banner", "")[-16:], rc.get("build", {}).get("seconds"),
                     a.get("exe", {}).get("size_bytes"), (a.get("exe", {}).get("sha256") or "")[:12], sm.get("exit_code"), sm.get("exit_save_written")])
        m = rc.get("memory", {})
        cmem, lmem = m.get("compile_openttd_lib", {}), m.get("remaining_compile_and_link", {})
        mrows.append([r, c, m.get("configure_incl_vcpkg", {}).get("peak_working_set_mb_sum"), cmem.get("peak_working_set_mb_sum"),
                      cmem.get("peak_working_set_mb_by_image", {}).get("cl.exe"), lmem.get("peak_working_set_mb_by_image", {}).get("link.exe"),
                      m.get("gate_before_link", {}).get("memory", {}).get("phys_free_mb"), m.get("gate_before_link", {}).get("waited_s"),
                      min(x for x in (cmem.get("min_phys_free_mb"), lmem.get("min_phys_free_mb")) if x is not None) if (cmem or lmem) else None,
                      round(rc.get("objects_dropped_bytes", 0) / 1e9, 2)])
    md += ["## Builds", "", table(["release", "config", "compiler", "linker", "build s", "exe bytes", "exe sha256", "smoke exit", "exit save"], rows), "",
           "### Memory per build stage (MB; machine-wide sums by image name, sampled every 2 s)", "",
           table(["release", "config", "configure incl. vcpkg ports", "compile, peak sum", "compile, cl.exe peak sum", "link.exe peak",
                  "free before link", "waited before link s", "min free during build", "objects dropped GB"], mrows), ""]
    bp = J(LAB / "tools" / "breakpad_test_msvc14.44" / "result.json")
    if bp:
        md += ["### Breakpad 2023-06-01#2 (OpenTTD 15.x's baseline) with MSVC 14.44", "",
               "exit code %s; `stdext` error seen: %s; %s" % (bp["exit_code"], bp["stdext_error_seen"], bp["breakpad_version_line"]), ""]
    # oracle + checks
    rows = []
    for r, c in new:
        o = J(LAB / "truth" / r / c / "truth" / "oracle_report.json")
        x = J(LAB / "truth" / r / c / "truth" / "crosscheck.json")
        if not o or not x:
            continue
        d = x.get("D_second_pdb_reader", {})
        oc = o["origin_counts_function_records"]
        rows.append([r, c, o["verdict"], o["function_counts"]["total"], o["controls"]["distinct_function_start_addresses"], oc.get("openttd", 0),
                     oc.get("stdlib", 0), oc.get("compiler_generated", 0), oc.get("unknown", 0), x["A_exception_table"]["entry_groups"],
                     sum(v for k, v in x["A_exception_table"]["group_vs_pdb"].items() if "equal a PDB function record" not in k and "thunk" not in k),
                     sum(x["explained_by_rule"].values()), x["open_total"], "; ".join("%s %d" % kv for kv in x["open_by_what"].items()) or "-",
                     "%s / %s" % (d.get("equal_on_rva_length_name"), d.get("function_records_oracle"))])
    md += ["## Oracle and cross-checks", "", table(["release", "config", "verdict", "records", "starts", "openttd", "stdlib", "compiler-gen", "unknown",
                                                    "exc. groups", "groups differing", "explained by rules", "open", "open by kind",
                                                    "D: equal / records"], rows), ""]
    # resemblance per config: game, 14.51, 14.44 (15.3)
    for c in CFGS:
        a, b = resemblance("15.3", c), resemblance("15.3", c + TS)
        if not (a and b):
            continue
        md += ["## Resemblance, %s (15.3): game, 14.51, 14.44" % c, "",
               table(["statistic", "game", "14.51", "14.44"], [[lab, S.GAME.get(k, ""), a.get(k, ""), b.get(k, "")] for lab, k in KEYS]), ""]
        js["resemblance_%s" % c] = {"14.51": a, "14.44": b}
    extra = [(lbl, resemblance(r, c)) for lbl, r, c in (("15.3 Piltcg 14.51", "15.3", "Piltcg"), ("15.3 Piltcg 14.44", "15.3", "Piltcg" + TS), ("16.0-RC1 P 14.51", "16.0-RC1", "P"),
                                                         ("16.0-RC1 P 14.44", "16.0-RC1", "P" + TS))]
    extra = [(l, z) for l, z in extra if z]
    if extra:
        md += ["## Resemblance: incremental LTCG and 16.0-RC1", "",
               table(["statistic", "game", "15.3 P 14.51", "15.3 P 14.44"] + [l for l, _ in extra],
                     [[lab, S.GAME.get(k, ""), (resemblance("15.3", "P") or {}).get(k, ""), (resemblance("15.3", "P" + TS) or {}).get(k, "")] + [z.get(k, "") for _, z in extra] for lab, k in KEYS]), ""]
    # baseline deltas
    rows, srows = [], []
    for r in ("15.2", "15.3", "16.0-RC1"):
        for c in CFGS + ["Piltcg"]:
            for cc in (c, c + TS):
                g = J(LAB / "truth" / r / cc / "claims" / "grades.json")
                if not g:
                    continue
                rows.append([r, cc, g["name_claims"]] + [g["name_grades"].get(k, 0) for k in GK])
                sg = collections.Counter()
                for k, v in g["start_grades"].items():
                    route, grade = k.split(" -> ")
                    if ":" not in route:
                        sg[(route, grade)] += v
                cov = g["start_coverage"]
                nf = sum(v for k, v in cov.items() if k.endswith("not found"))
                srows.append([r, cc, sum(sg.values()), sg[("pdata", "RIGHT_FUNCTION_START")], sg[("gap", "RIGHT_FUNCTION_START")],
                              sg[("gap", "RIGHT_THUNK_START")], sg[("gap", "WRONG_INSIDE_A_FUNCTION")] + sg[("pdata", "WRONG_INSIDE_A_FUNCTION")],
                              sg[("gap", "UNGRADABLE_NOTHING_IN_ORACLE")], nf])
    md += ["## Baseline: virtual-slot names, 14.51 and 14.44", "",
           table(["release", "config", "claims", "right unique", "right folded", "right thunk", "owner derived", "owner base", "wrong slot",
                  "wrong owner", "not a start", "ungradable"], rows), "",
           "## Baseline: function starts, 14.51 and 14.44", "",
           table(["release", "config", "claims", "pdata right", "gap right", "gap at thunk", "inside a function", "nothing in oracle", "oracle starts not found"], srows), ""]
    # toolset comparison: identical bytes and pairing across the toolset change
    files = [("%s %s: 14.51 -> 14.44" % (r, c), "%s_%s__%s_%s.json" % (r, c, r, c + TS)) for r in ("15.2", "15.3") for c in CFGS]
    md += ["## Same source, two toolsets: how many functions survive, and pairing by vslot names across the toolset change", "", pairs_table(files), ""]
    md += ["## Cross-release pairing", "", pairs_table([("15.2 -> 15.3, P, 14.51", "15.2_15.3_P.json"), ("15.2 -> 15.3, P, 14.44", "15.2_15.3_P%s.json" % TS),
                                                      ("15.3 -> 16.0-RC1, P, 14.51", "15.3_16.0-RC1_P.json"),
                                                      ("15.3 -> 16.0-RC1, P, 14.44", "15.3_16.0-RC1_P%s.json" % TS)]), ""]
    for f in ("15.3_16.0-RC1_P.json", "15.3_16.0-RC1_P%s.json" % TS):
        p = J(LAB / "truth" / "pairs" / f)
        if p:
            md += ["### Recall split, %s" % f, "", table(["scope", "with a true counterpart", "paired", "no pair"],
                   [[k, v.get("with a true counterpart", 0), v.get("paired (any grade)", 0), v.get("no pair", 0)] for k, v in sorted(p["recall"].items())]), ""]
    (OUT / "toolset_tables.md").write_text("\n".join(md), encoding="utf-8")
    (OUT / "toolset_tables.json").write_text(json.dumps({"markdown": md, **js}, indent=1, default=str), encoding="utf-8")
    print("wrote", OUT / "toolset_tables.md")


if __name__ == "__main__":
    main(sys.argv[1:])
