"""
build_ts_outputs.py - per-TU records (preprocess_ts.py) -> oracle_ts output files, as written or with deviations.

    python build_ts_outputs.py --release 15.3 --config P --variant as_written
    python build_ts_outputs.py --release 15.3 --config P --variant <name>    (see VARIANTS)

Writes <truth>/<ALIGN_VERSION>/<variant>/oracle_ts/
    oracle_ts_report.json.gz       TU-level parse reports (same fields as oracle_ts) + additional counts, gzip
                                   (every parse error is listed: ~10^7 entries); oracle_ts_report_summary.json
                                   is the same without the error lists
    oracle_ts_functions.json.gz    same document as oracle_ts_functions.json, gzip; one function per line
                                   inside the "functions" array so it can be read as a stream
    extraction_recipes.json.gz     same document as extraction_recipes.json, gzip
and once per build <truth>/<ALIGN_VERSION>/origin_maps.jsonl.gz: the persisted origin map of every TU
(the .i files are deleted; this is what the join reads in their place).

Rules as written (oracle_ts v0.1.1, code):
  TU gate      parse errors -> WARN TU_PARSE_ERROR unless the root has no children (-> REJECT); no errors -> ACCEPT.
               (PIPELINE_METHODOLOGY.md and LOCK.md say REJECT on any parse error; the code, which made the
               published C numbers, says WARN.  Both counts are reported; the code's rule is applied.)
  functions    root.children of type function_definition only; name by C declarator rules.
  verdict      REJECT INVALID_SPAN / MISSING_FUNCTION_NAME; WARN DUPLICATE_FUNCTION_NAME, DEEP_NESTING,
               ANONYMOUS_AGGREGATE_PRESENT, NONSTANDARD_EXTENSION_PATTERN (GCC markers).
Additional per-function fields (never replacing one): kind, n_parse_errors_in_span, in_error_subtree.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import sys
from pathlib import Path

from oracle_ts_cpp.common import SCRATCH, out_dir, sha256_file

import oracle_ts  # noqa: E402

VARIANTS = {
    # name: (extract, names, lambdas)
    "as_written": ("root", "c", False),
    "D_names": ("root", "cpp", False),
    "D_all_defs": ("all", "cpp", False),
    "D_all_defs_lambdas": ("all", "cpp", True),
}
PROFILE_ID = "source-cpp-treesitter"          # oracle_ts's is source-c-treesitter


def iter_tus(work_root: Path):
    for p in sorted((work_root / "tu").glob("*.json.gz")):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            yield json.load(f)


def select(rec, extract, names, lambdas):
    out = []
    for fn in rec["functions"]:
        if fn["kind"] == "lambda_expression" and not lambdas:
            continue
        if extract == "root" and not fn["is_root_child"]:
            continue
        name = fn["name_c"] if names == "c" else fn["name_cpp"]
        out.append((fn, name))
    return out


def tu_gate(rec):
    if rec.get("status") != "OK":
        return "REJECT", ["TU_PARSE_ERROR"]
    if rec["parse_status"] == "ERROR":
        return ("REJECT" if rec["root_child_count"] == 0 else "WARN"), ["TU_PARSE_ERROR"]
    return "ACCEPT", []


def judge(fn, name, dup):
    if fn["start_byte"] >= fn["end_byte"]:
        return "REJECT", ["INVALID_SPAN"]
    if name is None:
        return "REJECT", ["MISSING_FUNCTION_NAME"]
    r = []
    if name in dup:
        r.append("DUPLICATE_FUNCTION_NAME")
    if fn["deep_nesting"]:
        r.append("DEEP_NESTING")
    if fn["anon_aggregate"]:
        r.append("ANONYMOUS_AGGREGATE_PRESENT")
    if fn["nonstandard_ext"]:
        r.append("NONSTANDARD_EXTENSION_PATTERN")
    return ("WARN" if r else "ACCEPT"), r


def span(t):
    return {"start_byte": t[0], "end_byte": t[1], "start_line": t[2], "end_line": t[3]}


def build(release, config, variant, write_origin=False, work_root=None, base=None):
    """work_root / base default to the OpenTTD layout of v0.1/v0.2; align-msvc-v0.3.0 (Godot) passes both."""
    extract, names, lambdas = VARIANTS[variant]
    work_root = Path(work_root) if work_root else SCRATCH / ("%s_%s" % (release, config))
    base_given = base is not None          # v0.3.0 layout: origin maps also carry each TU's /P working directory
    base = Path(base) if base else out_dir(release, config)
    odir = base / variant / "oracle_ts"
    odir.mkdir(parents=True, exist_ok=True)
    head = {"package_name": oracle_ts.PACKAGE_NAME, "oracle_version": oracle_ts.ORACLE_VERSION,
            "schema_version": oracle_ts.SCHEMA_VERSION, "profile_id": PROFILE_ID}
    fpath, rpath = odir / "oracle_ts_functions.json.gz", odir / "extraction_recipes.json.gz"
    ff = gzip.open(fpath, "wt", encoding="utf-8", compresslevel=6)
    rf = gzip.open(rpath, "wt", encoding="utf-8", compresslevel=6)
    ff.write(json.dumps(head, sort_keys=True)[:-1] + ', "functions": [\n')
    rf.write(json.dumps(head, sort_keys=True)[:-1] + ', "recipes": [\n')
    of = gzip.open(base / "origin_maps.jsonl.gz", "wt", encoding="utf-8", compresslevel=6) if write_origin else None
    counts = collections.Counter()
    tu_reports = []
    extra = collections.Counter()
    first = True
    per_tu_err = []
    for rec in iter_tus(work_root):
        v, reasons = tu_gate(rec)
        tu_reports.append({"tu_path": rec.get("tu_path", rec["stem"] + ".i"), "tu_hash": rec.get("tu_hash", ""),
                           "parser": rec.get("parser", ""), "parse_status": rec.get("parse_status", "ERROR"),
                           "parse_errors": [{"line": e[0], "column": e[1], "message": e[2]} for e in rec.get("parse_errors", [])],
                           "verdict": v, "reasons": reasons,
                           # additional
                           "n_parse_errors": len(rec.get("parse_errors", [])), "source": rec.get("source"),
                           "object": rec.get("object"), "i_bytes": rec.get("i_bytes"),
                           "verdict_if_reject_on_any_error": "REJECT" if rec.get("parse_status") != "OK" else "ACCEPT"})
        extra["TUs"] += 1
        extra["TUs with parse errors"] += rec.get("parse_status") != "OK"
        if of is not None and rec.get("status") == "OK":
            om = {"tu_path": rec["tu_path"], "tu_hash": rec["tu_hash"], **rec["origin"]}
            if rec.get("cwd") and base_given:
                om["cwd"] = rec["cwd"]       # v0.3.0: relative #line paths (Godot) resolve against it
            of.write(json.dumps(om, separators=(",", ":")) + "\n")
        if v == "REJECT":
            continue
        sel = select(rec, extract, names, lambdas)
        nc = collections.Counter(n for _, n in sel if n is not None)
        dup = {n for n, c in nc.items() if c > 1}
        for fn, name in sel:
            fv, fr = judge(fn, name, dup)
            counts["total"] += 1
            counts[fv.lower()] += 1
            extra["functions with >=1 parse error in span"] += fn["n_parse_errors_in_span"] > 0
            extra["functions inside an ERROR subtree"] += fn["in_error_subtree"]
            for r in fr:
                extra["reason " + r] += 1
            e = {"name": name, "ts_func_id": fn["ts_func_id"], "span_id": fn["span_id"], "context_hash": fn["context_hash"],
                 "node_hash_raw": fn["node_hash_raw"], "start_line": fn["start_line"], "end_line": fn["end_line"],
                 "start_byte": fn["start_byte"], "end_byte": fn["end_byte"],
                 "signature_span": span(fn["signature_span"]), "body_span": span(fn["body_span"]),
                 "preamble_span": {"start_byte": 0, "end_byte": fn["start_byte"], "start_line": 0, "end_line": fn["start_line"]},
                 "verdict": fv, "reasons": fr, "structural_nodes": fn["structural_nodes"],
                 "kind": fn["kind"], "n_parse_errors_in_span": fn["n_parse_errors_in_span"], "in_error_subtree": fn["in_error_subtree"]}
            sep = "" if first else ",\n"
            ff.write(sep + json.dumps(e, sort_keys=True, separators=(",", ":")))
            rf.write(sep + json.dumps({"function_name": name, "ts_func_id": fn["ts_func_id"], "tu_path": rec["tu_path"],
                                       "function_only": {"start_byte": fn["start_byte"], "end_byte": fn["end_byte"],
                                                         "start_line": fn["start_line"], "end_line": fn["end_line"]},
                                       "function_with_file_preamble": {"start_byte": 0, "end_byte": fn["end_byte"],
                                                                       "start_line": 0, "end_line": fn["end_line"]}},
                                      sort_keys=True, separators=(",", ":")))
            first = False
        per_tu_err.append((rec["tu_path"], len(rec.get("parse_errors", [])), len(sel),
                           sum(1 for fn, _ in sel if fn["n_parse_errors_in_span"] > 0)))
    ff.write("\n]}\n")
    rf.write("\n]}\n")
    ff.close()
    rf.close()
    if of is not None:
        of.close()
    report = {**head, "variant": variant, "variant_rule": {"extract": extract, "names": names, "lambdas": lambdas},
              "tu_reports": tu_reports, "function_counts": {k: counts[k] for k in ("total", "accept", "warn", "reject")},
              "additional_counts": dict(sorted(extra.items())),
              "tu_verdicts_as_coded": dict(collections.Counter(t["verdict"] for t in tu_reports)),
              "tu_verdicts_if_reject_on_any_error": dict(collections.Counter(t["verdict_if_reject_on_any_error"] for t in tu_reports)),
              "per_tu_errors": [{"tu_path": a, "n_parse_errors": b, "n_functions": c, "n_functions_with_error_in_span": d}
                                for a, b, c, d in per_tu_err]}
    # the error lists make the report ~10^7 entries: gzip it, and write a summary without them next to it
    with gzip.open(odir / "oracle_ts_report.json.gz", "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(report, f, sort_keys=True, separators=(",", ":"))
    summary = {k: v for k, v in report.items() if k != "tu_reports"}
    summary["tu_reports_without_error_lists"] = [{k: v for k, v in t.items() if k != "parse_errors"} for t in tu_reports]
    (odir / "oracle_ts_report_summary.json").write_text(json.dumps(summary, sort_keys=True, indent=1), encoding="utf-8")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--variant", required=True, choices=sorted(VARIANTS))
    ap.add_argument("--write-origin", action="store_true")
    ap.add_argument("--work-root", default=None, help="folder with tu/*.json.gz (default: the OpenTTD scratch layout)")
    ap.add_argument("--out-base", default=None, help="align version folder (default: <truth>/align-msvc-v0.1.0)")
    a = ap.parse_args(argv)
    rep = build(a.release, a.config, a.variant, a.write_origin, a.work_root, a.out_base)
    print(json.dumps({k: rep[k] for k in ("variant", "function_counts", "additional_counts", "tu_verdicts_as_coded",
                                          "tu_verdicts_if_reject_on_any_error")}, indent=1))


if __name__ == "__main__":
    main()
