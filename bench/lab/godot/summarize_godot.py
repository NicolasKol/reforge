"""
summarize_godot.py - tables for reports/pilot_godot/PILOT_GODOT.md from the recorded files.

    python summarize_godot.py            -> reports/pilot_godot/tables.md and tables.json

Reads (per Godot build): build_receipt.json, link_gate.jsonl, truth/oracle_report.json, control_totals.json,
crosscheck.json, mutation_check.json, claims/grades.json, grades_by_origin.json; claims/<b>/resemblance.json
(analyst side); OpenTTD 15.3 P's resemblance.json and oracle_report.json for the comparison column.
The reference column (GAME) is empty: no other program's statistics are kept in the repository; every
number is read from a file here.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from targets.lab import lab_root, reports

HERE = Path(__file__).resolve().parent
from bench.lab.godot import truth_archive  # noqa: E402
LAB =lab_root() / "godot"
OTTD = lab_root() / "openttd"
OUT = reports("pilot_godot")

GAME = {}      # no reference program's statistics are kept in the repository


def j(p):
    p = Path(p)
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    for anc in p.parents:                      # a packed truth folder: read the member from its archive
        if anc == LAB / "truth":
            break
        if truth_archive.is_packed(anc):
            b = truth_archive.read_bytes(anc, p.relative_to(anc).as_posix())
            return json.loads(b.decode("utf-8")) if b is not None else None
    return None


def builds():
    out = []
    for rd in sorted((LAB / "truth").iterdir(), key=lambda p: p.name):
        if rd.is_dir() and rd.name[:1].isdigit():
            for cd in sorted(rd.iterdir()):
                if (cd / "build_receipt.json").is_file():
                    out.append((rd.name, cd.name))
    return out


def fmt(v):
    if v is None:
        return "–"
    if isinstance(v, float):
        return "%.1f" % v
    if isinstance(v, int):
        return "{:,}".format(v)
    if isinstance(v, list):
        return ", ".join(map(str, v))
    return str(v)


def row(name, vals):
    return "| %s | %s |" % (name, " | ".join(fmt(v) for v in vals))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data, md = {}, []
    bl = builds()
    # ---- receipts
    md += ["## Builds [M]", "", "| Build | status | toolset | exe MB | PDB MB | map MB | build s | link s | link peak WS MB | "
           "min free MB (build) | guard suspends | smoke |", "|" + "---|" * 12]
    for rel, cfg in bl:
        t = LAB / "truth" / rel / cfg
        r = j(t / "build_receipt.json")
        a = r.get("artifacts", {})
        links = (r.get("flags_passed") or {}).get("links") or []
        main_link = max(links, key=lambda l: l.get("seconds") or 0) if links else {}
        mem = r.get("memory") or {}
        sm = r.get("smoke_run") or {}
        data.setdefault(cfg + "@" + rel, {})["receipt"] = r
        md.append("| %s %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            rel, cfg, r.get("status"), (r.get("toolchain") or {}).get("msvc_toolset_version"),
            fmt(round(a.get("exe", {}).get("size_bytes", 0) / 2**20, 1)), fmt(round(a.get("pdb", {}).get("size_bytes", 0) / 2**20, 1)),
            fmt(round(a.get("map", {}).get("size_bytes", 0) / 2**20, 1)), fmt((r.get("build") or {}).get("seconds")),
            fmt(main_link.get("seconds")), fmt(main_link.get("link_peak_working_set_mb")),
            fmt((mem.get("guard") or {}).get("min_phys_free_mb_seen")), fmt((mem.get("guard") or {}).get("suspend_events")),
            "exit %s, %s" % (sm.get("exit_code"), (sm.get("script_output") or ["no output"])[0])))
    # ---- oracle
    md += ["", "## Oracle [M]", "", "| Build | verdict | function records | distinct starts | folded groups | records in folded groups | "
           "thunks | godot | vendored_3rdparty | stdlib | crt_runtime | compiler_generated | unknown | peak RSS MB |", "|" + "---|" * 14]
    for rel, cfg in bl:
        o = j(LAB / "truth" / rel / cfg / "truth" / "oracle_report.json")
        if not o:
            continue
        c, oc = o["controls"], o["origin_counts_function_records"]
        md.append(row("%s %s" % (rel, cfg), [o["verdict"], o["function_counts"]["total"], c["distinct_function_start_addresses"],
                                              c["folded_groups"], c["function_records_in_folded_groups"], c["thunk_records"],
                                              oc.get("godot"), oc.get("vendored_3rdparty"), oc.get("stdlib"), oc.get("crt_runtime"),
                                              oc.get("compiler_generated"), oc.get("unknown", 0), o["timing"].get("peak_rss_mb")]))
        data[cfg + "@" + rel]["oracle"] = {k: o[k] for k in ("verdict", "function_counts", "origin_counts_function_records",
                                                             "origin_counts_distinct_start_addresses", "timing")}
        data[cfg + "@" + rel]["oracle_controls"] = c
    # ---- cross-checks
    md += ["", "## Cross-checks [M]", ""]
    for rel, cfg in bl:
        t = LAB / "truth" / rel / cfg / "truth"
        x, ct, mu = j(t / "crosscheck.json"), j(t / "control_totals.json"), j(t / "mutation_check.json")
        if not x:
            continue
        a, b, c, d = x["A_exception_table"], x["B_map_file"], x["C_class_layout"], x["D_second_pdb_reader"]
        md += ["### %s %s" % (rel, cfg), "",
               "- A exception table: entries %s (chained %s), entry groups %s; unexplained by the spike's rules %d" % (
                   fmt(a["exception_entries"]), fmt(a["chained_entries"]), fmt(a["entry_groups"]), len(a["unexplained"])),
               "  - group vs PDB: %s" % json.dumps(a.get("group_vs_pdb")), "  - PDB vs group: %s" % json.dumps(a.get("pdb_vs_group")),
               "- B map file: %s; unexplained %d" % (json.dumps(b["counts"]), len(b["unexplained"])),
               "- C class layout: unexplained %d (raw spelling: %d); counts %s" % (
                   len(c["unexplained"]), x["C_class_layout_raw_spelling"]["unexplained"], json.dumps(c["counts"])),
               "- D second PDB reader: %s" % json.dumps({k: v for k, v in d.items() if not k.startswith(("examples", "tool", "llvm"))}),
               "- explained by the pilot's rules: %s" % json.dumps(x["explained_by_rule"]),
               "- **open: %d** %s" % (x["open_total"], json.dumps(x["open_by_what"])),
               "- control totals: %s" % (json.dumps(ct) if ct else "–"),
               "- seeded faults (open after the pilot's rules): %s" % (
                   json.dumps({k: v["open after pilot rules"] for k, v in mu.items()}) if mu else "–"), ""]
        data[cfg + "@" + rel]["crosscheck"] = {"A_unexplained": len(a["unexplained"]), "B_unexplained": len(b["unexplained"]),
                                               "C_unexplained": len(c["unexplained"]), "explained": x["explained_by_rule"],
                                               "open_total": x["open_total"], "open_by_what": x["open_by_what"],
                                               "D": {k: v for k, v in d.items() if not k.startswith("examples")},
                                               "control_totals": ct, "mutation": mu}
    # ---- resemblance
    keys = ["functions_located", "functions_with_unwind_data", "code_section_entries", "chained_pct", "with_handler_pct",
            "size_lt16_pct", "size_lt64_pct", "size_lt256_pct", "size_median", "size_mean", "rtti_type_descriptors",
            "rtti_classes_with_vtable", "vtable_slots", "vtable_distinct_functions", "start_align16_pct", "code_bytes_described_pct",
            "linker_version", "debug_entries", "source_path_strings_distinct", "distinct_handlers"]
    cols = [("reference", GAME), ("OpenTTD 15.3 P", j(OTTD / "claims" / "15.3_P" / "resemblance.json") or {})]
    for rel, cfg in bl:
        r = j(LAB / "claims" / ("%s_%s" % (rel, cfg)) / "resemblance.json")
        if r:
            cols.append(("%s %s" % (rel, cfg), r))
            data[cfg + "@" + rel]["resemblance"] = r
    md += ["## Resemblance (analyst copies; the matcher's front end) [M]", "",
           "| Statistic | " + " | ".join(c[0] for c in cols) + " |", "|---|" + "---|" * len(cols)]
    for k in keys:
        vals = [c[1].get(k) for c in cols]
        if k in ("vtable_slots", "vtable_distinct_functions") and cols[1][1]:
            pass
        md.append(row(k, vals))
    md.append(row("slots per distinct vtable function", [round(c[1]["vtable_slots"] / c[1]["vtable_distinct_functions"], 1)
                                                          if c[1].get("vtable_slots") and c[1].get("vtable_distinct_functions") else None for c in cols]))
    # ---- baseline grades
    md += ["", "## Baseline grades (claims_vslot through grade_pilot.baseline) [M]", ""]
    for rel, cfg in bl:
        g = j(LAB / "truth" / rel / cfg / "claims" / "grades.json")
        if g:
            md.append("- %s %s: %s name claims: %s" % (rel, cfg, g.get("name_claims"), json.dumps(g.get("name_grades"))))
            data[cfg + "@" + rel]["baseline_grades"] = {k: g.get(k) for k in ("name_claims", "name_grades", "start_claims", "start_grades")}
    (OUT / "tables.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (OUT / "tables.json").write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    print("wrote", OUT / "tables.md")


if __name__ == "__main__":
    sys.exit(main())
