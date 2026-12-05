"""
ghidra_pe_trial.py - does the back half of the pipeline carry over to PE?  A trial on a few binaries.

Who calls it: a person.  python ghidra_pe_trial.py [--out DIR] [--cells program/cell ...]
Reads:  <out>/builds/<program>/<cell>/analyst/<program>.exe  (no PDB next to it)
        <out>/builds/<program>/<cell>/truth/oracle_*.json     the PDB oracle
        <repo>/ghidra_scripts/ExportDecompJsonl.java           the existing export script, unchanged
        workers/analyzer_ghidra_decompile, workers/join_oracles_to_ghidra_decompile  (imported, unchanged)
Writes: <out>/ghidra_trial/...                                 raw export, analyzer and join outputs
        <out>/ghidra_trial/trial_report.json                   everything measured, and every adaptation

It starts one container from the pinned image blacktop/ghidra:12.0.3 (never pulls) with only
<out>/ghidra_trial mounted, runs analyzeHeadless exactly as workers/analyzer_ghidra_decompile does,
and removes the container afterwards.

Every place where the existing code had to be bent for PE is listed in the report under
"adaptations"; nothing in the existing workers is edited.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
IMAGE = "blacktop/ghidra:12.0.3"
CONTAINER = "reforge-win-ghidra-trial"
DEFAULT_CELLS = ["t01_virtual/O2_gl1_ref1_icf1_md", "t05_strings/O2_gl1_ref1_icf1_md"]


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, **kw)


def export(trial: Path, items):
    """analyzeHeadless + ExportDecompJsonl.java per binary, in the pinned container."""
    if docker("image", "inspect", IMAGE).returncode != 0:
        raise SystemExit("image %s is not present locally; this script does not pull" % IMAGE)
    docker("rm", "-f", CONTAINER)
    r = docker("run", "-d", "--name", CONTAINER, "-v", "%s:/files" % trial, IMAGE, "sleep", "infinity")
    if r.returncode != 0:
        raise SystemExit("cannot start the container: " + r.stderr)
    info = {}
    try:
        docker("exec", CONTAINER, "mkdir", "-p", "/ghidra/projects")
        props = docker("exec", CONTAINER, "cat", "/ghidra/Ghidra/application.properties").stdout
        info["application_properties"] = {k.strip(): v.strip() for k, v in (ln.split("=", 1) for ln in props.splitlines() if "=" in ln)}
        info["java"] = (docker("exec", CONTAINER, "java", "-version").stderr or "").splitlines()[:1]
        info["image_id"] = docker("image", "inspect", "-f", "{{.Id}}", IMAGE).stdout.strip()
        for it in items:
            out_c = "/files/out/%s.raw.jsonl" % it["tag"]
            t0 = time.time()
            r = docker("exec", CONTAINER, "/ghidra/support/analyzeHeadless", "/ghidra/projects", "trial_" + it["tag"],
                       "-import", "/files/bin/%s/%s" % (it["tag"], it["exe"].name), "-scriptPath", "/files/ghidra/scripts",
                       "-postScript", "ExportDecompJsonl.java", out_c, "-deleteProject", timeout=900)
            it["export_seconds"] = round(time.time() - t0, 1)
            it["export_exit_code"] = r.returncode
            log = r.stdout + "\n--- stderr ---\n" + r.stderr
            (trial / "out" / (it["tag"] + ".headless.log")).write_text(log, encoding="utf-8")
            it["loader_line"] = next((ln.strip() for ln in log.splitlines() if "Using Loader" in ln or "Loader:" in ln), None)
            it["language_line"] = next((ln.strip() for ln in log.splitlines() if "Using Language" in ln), None)
            it["pdb_lines"] = [ln.strip()[:200] for ln in log.splitlines() if "pdb" in ln.lower()][:8]
            it["analyzers_seen"] = sorted({ln.split("INFO")[-1].strip().split("  ")[0][:60] for ln in log.splitlines()
                                           if ln.strip().startswith(("INFO",)) and "Analyzer" in ln})[:0]
    finally:
        docker("rm", "-f", CONTAINER)
    return info


def summarize_join(rows):
    c = collections.Counter(r.ghidra_match_kind for r in rows)
    ratios = [r.pc_overlap_ratio for r in rows if r.ghidra_func_id]
    return {"rows": len(rows), "match_kind": dict(c),
            "overlap_ratio": {"exactly 1.0": sum(1 for x in ratios if x == 1.0), "below 1.0": sum(1 for x in ratios if x < 1.0),
                              "above 1.0": sum(1 for x in ratios if x > 1.0),
                              "min": min(ratios) if ratios else None, "median": statistics.median(ratios) if ratios else None},
            "confidence_tier": dict(collections.Counter(str(r.confidence_tier) for r in rows)),
            "hc_reject_reason": dict(collections.Counter(str(r.hc_reject_reason) for r in rows)),
            "exclusion_reason": dict(collections.Counter(str(getattr(r, "exclusion_reason", None)) for r in rows)),
            "eligible_for_gold": sum(1 for r in rows if getattr(r, "eligible_for_gold", False)),
            "high_confidence": sum(1 for r in rows if r.is_high_confidence)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(REPO / "docker" / "local-files" / "win_arm"))
    ap.add_argument("--cells", nargs="*", default=DEFAULT_CELLS)
    ap.add_argument("--skip-export", action="store_true", help="reuse raw exports already in ghidra_trial/out")
    args = ap.parse_args(argv)
    out_root = Path(args.out).resolve()
    trial = out_root / "ghidra_trial"
    (trial / "out").mkdir(parents=True, exist_ok=True)
    (trial / "ghidra" / "scripts").mkdir(parents=True, exist_ok=True)
    script = REPO / "ghidra_scripts" / "ExportDecompJsonl.java"
    shutil.copyfile(script, trial / "ghidra" / "scripts" / script.name)
    items = []
    for spec in args.cells:
        program, cell = spec.split("/")
        cdir = out_root / "builds" / program / cell
        tag = "%s__%s" % (program, cell)
        dest = trial / "bin" / tag
        dest.mkdir(parents=True, exist_ok=True)
        exe = dest / (program + ".exe")
        shutil.copyfile(cdir / "analyst" / (program + ".exe"), exe)     # the executable alone
        items.append({"tag": tag, "program": program, "cell": cell, "cdir": cdir, "exe": exe, "sha256": sha256_file(exe)})
    report = {"image": IMAGE, "export_script_sha256": sha256_file(script), "adaptations": [], "binaries": []}
    if not args.skip_export:
        report["container"] = export(trial, items)

    # ---- the existing workers, imported unchanged
    import analyzer_ghidra_decompile.runner as arun
    from join_oracles_to_ghidra_decompile.runner import run_join_oracles_ghidra
    from join_oracles_to_ghidra_decompile.core.function_table import build_ghidra_function_table

    for it in items:
        b = {k: it.get(k) for k in ("tag", "program", "cell", "sha256", "export_seconds", "export_exit_code", "loader_line",
                                    "language_line", "pdb_lines")}
        raw = trial / "out" / (it["tag"] + ".raw.jsonl")
        b["raw_export_bytes"] = raw.stat().st_size if raw.is_file() else 0
        if not b["raw_export_bytes"]:
            b["error"] = "no export"
            report["binaries"].append(b)
            continue
        raw_rows = [json.loads(x) for x in raw.read_text(encoding="utf-8").splitlines() if x.strip()]
        summary = next((r for r in raw_rows if r.get("_type") == "summary"), {})
        gfun = [r for r in raw_rows if r.get("_type") == "function"]
        b["ghidra_summary"] = {k: summary.get(k) for k in ("ghidra_version", "program_name", "program_arch", "total_functions",
                                                           "decompile_ok", "decompile_fail", "image_base")}
        b["ghidra_functions"] = {
            "total": len(gfun), "thunk": sum(1 for r in gfun if r.get("is_thunk")),
            "external_block": sum(1 for r in gfun if r.get("is_external_block")),
            "by_section_hint": dict(collections.Counter(str(r.get("section_hint")) for r in gfun)),
            "default_name FUN_": sum(1 for r in gfun if str(r.get("name", "")).startswith("FUN_")),
            "other_names_sample": sorted({str(r.get("name")) for r in gfun if not str(r.get("name", "")).startswith(("FUN_", "thunk_FUN_"))})[:40],
            "with_namespace": sum(1 for r in gfun if r.get("namespace")),
            "namespaces_sample": sorted({str(r.get("namespace")) for r in gfun if r.get("namespace")})[:20]}

        # ---- 1. analyzer worker exactly as it is
        adir = trial / "analyzer_unchanged" / it["tag"]
        rep, funcs, _v, _c, _calls = arun.run_ghidra_decompile(str(it["exe"]), output_dir=adir, raw_jsonl_path=str(raw))
        b["analyzer_unchanged"] = {"verdict": str(getattr(rep, "binary_verdict", getattr(rep, "verdict", None))),
                                   "reasons": list(getattr(rep, "reasons", [])), "functions": len(funcs)}
        # ---- 2. analyzer with its ELF check replaced by a PE check (the only change)
        real_validate = arun.validate_elf

        def validate_pe(path):
            with open(path, "rb") as f:
                head = f.read(2)
            return (head == b"MZ", "EM_X86_64" if head == b"MZ" else None, None if head == b"MZ" else "not MZ")
        arun.validate_elf = validate_pe
        try:
            adir2 = trial / "analyzer_pe" / it["tag"]
            rep, funcs, gvars, gcfg, gcalls = arun.run_ghidra_decompile(str(it["exe"]), output_dir=adir2, raw_jsonl_path=str(raw))
        finally:
            arun.validate_elf = real_validate
        b["analyzer_pe"] = {"verdict": str(getattr(rep, "binary_verdict", getattr(rep, "verdict", None))),
                            "reasons": list(getattr(rep, "reasons", [])), "functions": len(funcs),
                            "function_verdicts": dict(collections.Counter(str(f.verdict) for f in funcs)),
                            "flags": {k: sum(1 for f in funcs if getattr(f, k, False)) for k in
                                      ("is_thunk", "is_external_block", "is_import", "is_plt_or_stub", "is_init_fini_aux",
                                       "is_compiler_aux", "is_library_like")},
                            "warnings": dict(collections.Counter(w for f in funcs for w in (f.warnings or [])).most_common(12)),
                            "image_base_in_report": getattr(rep, "image_base", None)}

        # ---- 3. the existing join
        oracle_dir = it["cdir"] / "truth"
        oracle = json.loads((oracle_dir / "oracle_functions.json").read_text(encoding="utf-8"))
        jroot = trial / "join" / it["tag"]
        jroot.mkdir(parents=True, exist_ok=True)
        receipt_new = json.loads((it["cdir"] / "build_receipt.json").read_text(encoding="utf-8"))
        # the join reads the GCC builder's receipt layout: job + builds[].artifact.sha256/optimization/variant
        receipt = {"job": {"job_id": it["tag"], "name": it["program"]}, "builder": receipt_new["builder"],
                   "builds": [{"optimization": receipt_new["job"]["opt"], "variant": "stripped", "artifact": {"sha256": it["sha256"]}}]}
        (jroot / "build_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")

        def alignment(kind):
            d = jroot / ("alignment_" + kind)
            d.mkdir(exist_ok=True)
            pairs = []
            if kind == "assumed_match":
                # WHAT-IF, not evidence: every oracle ACCEPT function is declared a unique perfect match,
                # only to see which later gates fire once the alignment gate is out of the way.
                pairs = [{"dwarf_function_id": f["function_id"], "verdict": "MATCH", "overlap_ratio": 1.0, "gap_count": 0,
                          "candidates": [{"placeholder": True}], "reasons": []}
                         for f in oracle["functions"] if f["verdict"] == "ACCEPT"]
            (d / "alignment_pairs.json").write_text(json.dumps({"binary_sha256": it["sha256"], "pairs": pairs, "non_targets": []}), encoding="utf-8")
            (d / "alignment_report.json").write_text(json.dumps({"binary_sha256": it["sha256"], "note": "synthesised by ghidra_pe_trial.py: " + kind}), encoding="utf-8")
            return d
        b["join"] = {}
        for kind in ("none", "assumed_match"):
            try:
                jrep, rows, _ = run_join_oracles_ghidra(oracle_dir=oracle_dir, alignment_dir=alignment(kind), ghidra_dir=adir2,
                                                        receipt_path=jroot / "build_receipt.json", binary_sha256=it["sha256"],
                                                        output_dir=jroot / ("out_" + kind))
            except Exception as ex:  # noqa: BLE001 - the failure is the finding
                b["join"][kind] = {"error": "%s: %s" % (type(ex).__name__, ex)}
                continue
            s = summarize_join(rows)
            s["invariant_violations"] = len(jrep.invariant_violations or [])
            s["invariant_violation_sample"] = [str(v)[:200] for v in (jrep.invariant_violations or [])[:5]]
            b["join"][kind] = s
            if kind == "none":
                # what sits behind the numbers: per oracle function, project code only
                proj = {f["function_id"]: f for f in oracle["functions"] if f["pdb"]["compiland_is_project_object"]}
                pr = [r for r in rows if r.dwarf_function_id in proj]
                s["project_only"] = summarize_join(pr)
                s["project_rows_not_ratio_1"] = [
                    {"oracle": r.dwarf_function_name, "range": proj[r.dwarf_function_id]["ranges"], "match": r.ghidra_match_kind,
                     "ratio": round(r.pc_overlap_ratio, 4), "ghidra": r.ghidra_name,
                     "funclet_of": proj[r.dwarf_function_id]["pdb"]["funclet_of"],
                     "records_at_address": proj[r.dwarf_function_id]["pdb"]["n_function_records_at_address"]}
                    for r in pr if r.pc_overlap_ratio != 1.0][:30]
                many = collections.Counter(r.ghidra_func_id for r in rows if r.ghidra_func_id)
                s["ghidra_functions_joined_by_several_oracle_rows"] = sum(1 for v in many.values() if v > 1)
                s["oracle_rows_sharing_a_ghidra_function"] = sum(v for v in many.values() if v > 1)
                s["oracle_rows_at_folded_addresses"] = sum(1 for f in oracle["functions"] if f["pdb"]["n_function_records_at_address"] > 1)
                # Ghidra functions no oracle row joined to, and what the oracle has at their entry
                image_base = summary.get("image_base") or 0
                gt, _idx = build_ghidra_function_table([f.model_dump(mode="json") for f in funcs], [], [], image_base=image_base)
                joined = set(many)
                starts = {f["pdb"]["rva"] for f in oracle["functions"] if f["ranges"]}
                thunks = {t["rva"] for t in oracle["thunks"]}
                un = collections.Counter()
                for fid, g in gt.items():
                    if fid in joined:
                        continue
                    where = ("oracle thunk record" if g.entry_va in thunks else "oracle function start" if g.entry_va in starts
                             else "external block" if g.is_external_block else "nothing in the oracle at its entry")
                    un["%s%s" % (where, " (Ghidra thunk)" if g.is_thunk else "")] += 1
                s["ghidra_functions_not_joined"] = dict(un)
                s["oracle_distinct_starts"] = len(starts)
                s["ghidra_entries_that_are_oracle_starts"] = sum(1 for g in gt.values() if g.entry_va in starts)
                s["oracle_starts_without_ghidra_function"] = sorted(
                    {f["name"] for f in oracle["functions"] if f["ranges"] and f["pdb"]["rva"] in (starts - {g.entry_va for g in gt.values()})})[:25]
                s["oracle_starts_without_ghidra_function_count"] = len(starts - {g.entry_va for g in gt.values()})
        report["binaries"].append(b)
    report["adaptations"] = [
        "analyzer: validate_elf rejects a PE (NOT_ELF) before the export is read; replaced in memory by an MZ check that reports machine EM_X86_64",
        "join: build receipt re-shaped to the GCC builder's layout (job, builds[].artifact.sha256, optimization, variant)",
        "join: alignment_pairs.json / alignment_report.json synthesised, because there is no source-alignment stage for C++ here "
        "(empty = honest; 'assumed_match' = what-if to see the later gates)",
        "join: no change needed for the image base: the report's image_base (0x140000000) is not 0x400000, so the join subtracts it "
        "and lands on RVAs, the address space the PDB oracle writes",
        "oracle side: ranges are RVAs as hex strings with exclusive ends; schema_version '0.3+pdb.0' passes the join's string comparison with '0.2'",
    ]
    (trial / "trial_report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
