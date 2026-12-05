"""
oracle_pdb_lines.py - stage 2a on MSVC/PDB: the PDB oracle with the line-row multiset written out.

    python oracle_pdb_lines.py --release 15.3 --config P [--raw <pdb_raw.jsonl>] [--no-line-rows-kind]

New version of the frozen pilot oracle (oracle_pilot.py v0.1.1-pilot, schema 0.3+pdb.1+pilot.0), never an edit
of it: the frozen modules are imported and called unchanged (oracle_pilot.parse_raw_lean, Origins,
first_line_file; spike oracle.build_functions, which already computes line_rows, file_row_counts,
dominant_file, dominant_file_ratio, line_min, line_max, n_line_rows from each function's PDB line records).
oracle_pilot.process empties line_rows before writing (size); this version keeps them.

What this version adds (all ADDITIONAL fields; no field of schema 0.3+pdb.1 is renamed or removed):
  * path normalisation of every line-record file name (common.norm_path) before line evidence is computed;
  * line_rows_inlinee: the inline-site line records inside the function, innermost site only per address
    (an address covered by a nested site counts at the deepest site), as (file, line, count);
  * line_rows_innermost: the DWARF-equivalent view - what .debug_line would give: line_rows_inlinee plus
    every primary record not fully covered by inline-site records.  MSVC's primary line table attributes
    inlined instructions to the CALL SITE line of the caller (measured: ALIGN_MSVC.md section 2); DWARF
    attributes them to the inlinee.  line_rows stays the primary table (the schema-0.3+pdb.1 meaning);
  * reason SYSTEM_HEADER_DOMINANT, by oracle_dwarf's rule (dominant file under the excluded prefixes);
    the spike's NON_PROJECT_SOURCE_DOMINANT is kept unchanged next to it;
  * no_line_rows_kind (for NO_LINE_ROWS_IN_RANGE records): what kind of compiler-generated function it is,
    from the record's name only (deleting destructor, dynamic initialiser, funclet, ...);
  * origin, origin_evidence, first_line_file (the pilot's origin classes), pdb.n_inline_sites, pdb.inline_bytes.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import json
import re
import sys
import time
from pathlib import Path

from oracle_ts_cpp.common import LAB, SCRATCH, excluded_prefixes, norm_path, out_dir, sha256_file, truth_dir

HERE = Path(__file__).resolve().parent
from oracle_pdb.project import oracle_pilot  # noqa: E402  (frozen, imported unchanged)

spike_oracle = oracle_pilot.spike_oracle

ORACLE_VERSION = "v0.3.0-align"     # v0.3.0: project adapter (OpenTTD, Godot); one streaming parse; streaming writer
SCHEMA_VERSION = "0.3+pdb.1+pilot.0+lines.1"     # unchanged: same fields (OpenTTD output byte-identical to v0.2.0
                                                 # apart from oracle_version, checked in ALIGN_MSVC.md section 13)
PROFILE_ID = spike_oracle.PROFILE_ID

NO_ROWS_KINDS = [   # (kind, regex on the record name) - first match wins
    ("funclet", re.compile(r"::`\d+'::(catch|fin|dtor|filt)\$\d+$")),
    ("deleting_destructor", re.compile(r"`(scalar|vector) deleting destructor'")),
    ("dynamic_initializer", re.compile(r"`dynamic initializer for ")),
    ("dynamic_atexit_destructor", re.compile(r"`dynamic atexit destructor for ")),
    ("lambda_static_invoker", re.compile(r"::<lambda_invoker_")),
    ("compiler_builtin_helper", re.compile(r"__builtin_array_init_helper|__call_empty_init_list_helper")),
    ("vector_ctor_dtor_iterator", re.compile(r"`(eh )?vector (constructor|destructor|copy constructor|vbase constructor) iterator'")),
    ("vcall_or_adjustor_thunk", re.compile(r"`vcall'|`adjustor\{|`vtordisp")),
    ("local_static_guard_or_tls", re.compile(r"`local static|`thread safe static|__tls|`TLS")),
    ("string_or_literal", re.compile(r"^`string'|^\?\?_C")),
]


def no_rows_kind(name: str | None, flags) -> str:
    """Name convention first; then the PDB's compilerGenerated flag (implicitly defined special members:
    copy/move constructors and assignments, destructors of std::tuple/pair/array/map ...)."""
    n = name or ""
    for k, rx in NO_ROWS_KINDS:
        if rx.search(n):
            return k
    if "compilerGenerated" in flags:
        return "implicit_special_member"
    return "other"


def collect_inline_rows(path: Path):
    """Second streaming pass over the raw dump (parse_raw_lean keeps only counts of inline sites):
    for each function symIndexId, its inline-site line records with their nesting depth."""
    out = collections.defaultdict(list)
    stack = []      # (symTag, symIndexId, depth)
    with open(path, encoding="utf-8") as f:
        for line in f:
            if '"k":"sym"' not in line[:40] and '"k": "sym"' not in line[:40]:
                continue
            r = json.loads(line)
            d, tag = r["depth"], r["symTag"]
            del stack[d:]
            if tag == 32:
                encl = next((s for s in reversed(stack) if s[0] == 5), None)
                if encl is not None:
                    rows = r.get("lines", [])
                    if rows:
                        out[encl[1]].append((d - encl[2], rows))
            stack.append((tag, r["symIndexId"], d))
    return out


def _covered(intervals_sorted, starts, lo, hi):
    """True if [lo, hi) is fully covered by the union of sorted, merged intervals."""
    i = bisect.bisect_right(starts, lo) - 1
    return i >= 0 and intervals_sorted[i][0] <= lo and intervals_sorted[i][1] >= hi


def _merge(iv):
    iv = sorted(iv)
    out = []
    for a, b in iv:
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def inline_views(primary_rows, sites, fname):
    """primary_rows / site rows: [rva, len, line, lineEnd, fileId].  Returns (inlinee multiset, innermost multiset)."""
    by_depth = collections.defaultdict(list)
    for depth, rows in sites:
        by_depth[depth].extend(rows)
    depths = sorted(by_depth)
    # coverage by sites deeper than d
    deeper_cov = {}
    acc = []
    for d in reversed(depths):
        merged = _merge([(r[0], r[0] + r[1]) for r in acc])
        deeper_cov[d] = (merged, [m[0] for m in merged])
        acc = acc + by_depth[d]
    all_cov = _merge([(r[0], r[0] + r[1]) for r in acc])
    all_starts = [m[0] for m in all_cov]
    inl = collections.Counter()
    for d in depths:
        cov, st = deeper_cov[d]
        for r in by_depth[d]:
            if r[1] > 0 and _covered(cov, st, r[0], r[0] + r[1]):
                continue
            inl[(fname(r[4]), r[2])] += 1
    inner = collections.Counter(inl)
    for r in primary_rows:
        if r[1] > 0 and _covered(all_cov, all_starts, r[0], r[0] + r[1]):
            continue
        inner[(fname(r[4]), r[2])] += 1
    return inl, inner


# ------------------------------------------------------------------------------------------- v0.3.0
FN_KEEP = oracle_pilot.FN_KEEP
PUB_KEEP = oracle_pilot.PUB_KEEP


def parse_raw_lines(path):
    """One streaming pass over the raw dump with exactly the parts build_functions, the origin rule and the
    inline views read (oracle_pilot.parse_raw_lean also keeps UDT members, section contributions, thunks,
    exports ... for the other oracle files; at Godot's size that is several GB).  The function records are the
    same dicts parse_raw_lean builds (same keys, same _inline/_callees/_labels); inline-site line records are
    kept per function as (depth, rows) for inline_views, as collect_inline_rows' second pass did."""
    raw = {"compilands": {}, "functions": [], "publics": [], "udts": {}, "linefiles": {}, "pdb": None, "end": None,
           "lines_read": 0, "bytes_read": 0}
    inline_rows = collections.defaultdict(list)
    stack = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            raw["lines_read"] += 1
            raw["bytes_read"] += len(line)
            r = json.loads(line)
            k = r["k"]
            if k == "sym":
                d, tag = r["depth"], r["symTag"]
                del stack[d:]
                encl = next((x for x in reversed(stack) if x["symTag"] == 5), None)
                keep = None
                if tag == 2:
                    raw["compilands"][r["symIndexId"]] = {"name": r.get("name"), "library": r.get("libraryName")}
                elif tag == 5:
                    keep = {kk: r[kk] for kk in FN_KEEP if kk in r}
                    if "type" in r:
                        keep["type"] = {"thisAdjust": r["type"].get("thisAdjust")} if "thisAdjust" in r["type"] else {}
                    keep["_compiland"] = stack[0]["symIndexId"]
                    keep["_inline"], keep["_callees"], keep["_labels"] = [], [], []
                    raw["functions"].append(keep)
                elif tag == 32 and encl is not None:
                    rows = r.get("lines", [])
                    encl["_inline"].append({"name": r.get("name"), "depth": d - encl["depth"], "n_line_rows": len(rows),
                                            "bytes": sum(x[1] for x in rows), "type_id": r.get("typeId")})
                    if rows:
                        inline_rows[encl["symIndexId"]].append((d - encl["depth"], [tuple(x) for x in rows]))
                elif tag == 38 and encl is not None:
                    encl["_callees"].append({"name": r.get("name"), "rva": r.get("relativeVirtualAddress")})
                elif tag == 9 and encl is not None:
                    encl["_labels"].append({"name": r.get("name"), "rva": r.get("relativeVirtualAddress")})
                stack.append({"symTag": tag, "symIndexId": r["symIndexId"], "depth": d,
                              "_inline": keep["_inline"] if keep else None, "_callees": keep["_callees"] if keep else None,
                              "_labels": keep["_labels"] if keep else None})
            elif k == "global":
                if r["symTag"] == 10:
                    raw["publics"].append({kk: r[kk] for kk in PUB_KEEP if kk in r})
            elif k == "udt":
                raw["udts"][r["symIndexId"]] = {"name": r.get("name")}
            elif k == "linefile":
                raw["linefiles"][r["id"]] = {"fileName": r.get("fileName")}
            elif k == "pdb":
                raw["pdb"] = r
            elif k == "end":
                raw["end"] = r
    if raw["end"] is None:
        raise ValueError("%s: no end record - the dump is incomplete" % path)
    return raw, inline_rows


def write_sorted_json(path, doc, stream_key):
    """Byte-identical to json.dumps(doc, sort_keys=True, separators=(",", ":")), with doc[stream_key] (a list)
    written element by element instead of as one string (Godot: several GB)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write("{")
        for i, key in enumerate(sorted(doc)):
            if i:
                f.write(",")
            f.write(json.dumps(key) + ":")
            if key == stream_key:
                f.write("[")
                for j, item in enumerate(doc[key]):
                    if j:
                        f.write(",")
                    f.write(json.dumps(item, sort_keys=True, separators=(",", ":")))
                f.write("]")
            else:
                f.write(json.dumps(doc[key], sort_keys=True, separators=(",", ":")))
        f.write("}")


def rows_list(c):
    return [{"file": p, "line": ln, "count": n} for (p, ln), n in sorted(c.items())]


def process(release, config, rawp: Path, project="openttd", odir=None):
    from oracle_ts_cpp.project import get
    P = get(project)
    tdir = P.truth_dir(release, config)
    odir = Path(odir) if odir else out_dir(release, config) / "oracle_pdb_lines"
    odir.mkdir(parents=True, exist_ok=True)
    receipt = P.receipt(release, config)
    exe, pdb = tdir / P.exe_name, tdir / P.pdb_name
    timing = {}
    t0 = time.perf_counter()
    raw, inline_rows = parse_raw_lines(rawp)
    timing["parse_seconds"] = round(time.perf_counter() - t0, 1)
    timing["peak_ws_mb_after_parse"] = oracle_pilot.peak_rss_mb()
    raw_spellings = collections.defaultdict(set)
    for lf in raw["linefiles"].values():                 # normalisation contract (common.py / project.py), before evidence
        if lf.get("fileName") is not None:
            raw_spellings[P.path_norm(lf["fileName"])].add(lf["fileName"])
            lf["fileName"] = P.path_norm(lf["fileName"])
    pe = oracle_pilot.pe_min.PE(exe)
    src_dir = P.src_dir(release, config)
    bdir = P.build_dir(release, config)
    project_dirs = P.project_dirs(release, config)
    tree = norm_path(str(bdir)) + "\\"
    compiland_user = {i: P.compiland_name(c["name"], c.get("library"), tree).startswith(tree) for i, c in raw["compilands"].items()}
    t0 = time.perf_counter()
    functions, fstats, used_pub, by_rva, pub_by_rva = spike_oracle.build_functions(raw, project_dirs, compiland_user)
    timing["build_functions_seconds"] = round(time.perf_counter() - t0, 1)
    raw["publics"] = raw["udts"] = None
    tc = receipt["toolchain"]
    vcpkg_dir = P.vcpkg_dir(release, config)
    excl = P.excluded(release, config)
    orig = P.origins(src_dir, bdir, vcpkg_dir, Path(tc["vs_root"]) / "VC" / "Tools" / "MSVC" / tc["msvc_toolset_version"],
                     r"C:\Program Files (x86)\Windows Kits\10")
    rec_by_id = {r["symIndexId"]: r for r in raw["functions"]}
    lf = raw["linefiles"]

    def fname(fid):
        return lf.get(fid, {}).get("fileName", "<file %d>" % fid)

    counts = collections.Counter()
    for f in functions:
        r = rec_by_id[f["pdb"]["sym_index_id"]]
        comp = raw["compilands"].get(r["_compiland"], {})
        ff = oracle_pilot.first_line_file(r.get("lines", []), f["pdb"]["rva"], lf)
        f["origin"], f["origin_evidence"] = orig.of(f, comp.get("name"), comp.get("library"), ff, f["n_line_rows"])
        f["first_line_file"] = ff
        sites = inline_rows.get(r["symIndexId"], [])
        inl, inner = inline_views(r.get("lines", []), sites, fname)
        keep = f["verdict"] != "REJECT"
        f["line_rows_inlinee"] = rows_list(inl) if keep else []
        f["n_line_rows_inlinee"] = sum(inl.values())
        f["line_rows_innermost"] = rows_list(inner) if keep else []
        f["n_line_rows_innermost"] = sum(inner.values())
        if keep and f["dominant_file"] and any(f["dominant_file"].startswith(p) for p in excl):
            f["reasons"].append("SYSTEM_HEADER_DOMINANT")
            counts["SYSTEM_HEADER_DOMINANT added"] += 1
        f["no_line_rows_kind"] = no_rows_kind(f["name"], f["pdb"]["flags"]) if "NO_LINE_ROWS_IN_RANGE" in f["reasons"] else None
        f["pdb"]["n_inline_sites"] = len(f["pdb"]["inline_sites"])
        f["pdb"]["inline_bytes"] = sum(s["bytes"] for s in f["pdb"]["inline_sites"])
        f["pdb"]["inline_sites"] = []        # names kept only as counts, as in oracle_pilot
    del rec_by_id, inline_rows
    raw["functions"] = None

    exe_sha = sha256_file(exe)
    pdb_sha = sha256_file(pdb)
    rsds = pe.rsds()
    pdb_guid = (raw["pdb"].get("guid") or "").upper()
    ok = bool(functions) and bool(rsds) and rsds[0]["guid"] == pdb_guid and rsds[0]["age"] == raw["pdb"].get("age")
    verdicts = collections.Counter(f["verdict"] for f in functions)
    reasons = collections.Counter(r for f in functions for r in f["reasons"])
    by_reason_verdict = collections.Counter((f["verdict"], r) for f in functions for r in f["reasons"])
    kinds = collections.Counter(f["no_line_rows_kind"] for f in functions if f["no_line_rows_kind"])
    kinds_by_origin = collections.Counter("%s / %s" % (f["no_line_rows_kind"], f["origin"]) for f in functions if f["no_line_rows_kind"])
    head = {"package_name": "oracle_pdb", "oracle_version": ORACLE_VERSION, "schema_version": SCHEMA_VERSION,
            "profile_id": PROFILE_ID, "binary_path": str(exe), "binary_sha256": exe_sha,
            "address_space": "rva", "image_base": hex(pe.image_base),
            "range_end_convention": "exclusive: high = rva + length of the PDB function record",
            "path_normalisation": "common.norm_path: '/'->'\\\\', lower-case"}
    report = {**{k: head[k] for k in ("package_name", "oracle_version", "schema_version", "profile_id", "binary_path", "binary_sha256")},
              "build_id": pdb_guid + "-" + str(raw["pdb"].get("age")),
              "pdb_path": str(pdb), "pdb_sha256": pdb_sha,
              "pdb_sha256_equals_build_receipt": pdb_sha == receipt["artifacts"]["pdb"]["sha256"],
              "binary_sha256_equals_build_receipt": exe_sha == receipt["artifacts"]["exe"]["sha256"],
              "frozen_base": {"oracle_pilot": oracle_pilot.ORACLE_VERSION, "spike_oracle": spike_oracle.ORACLE_VERSION,
                              "oracle_pilot_sha256": sha256_file(HERE / "project" / "oracle_pilot.py"),
                              "spike_oracle_sha256": sha256_file(HERE / "oracle.py")},
              "raw_dump": {"path": str(rawp), "sha256": sha256_file(rawp), "lines": raw["lines_read"]},
              "verdict": "ACCEPT" if ok else "REJECT",
              "reasons": [] if ok else ["PDB_DOES_NOT_MATCH_EXECUTABLE" if functions else "NO_FUNCTION_RECORDS"],
              "function_counts": {"total": len(functions), "accept": verdicts["ACCEPT"], "warn": verdicts["WARN"], "reject": verdicts["REJECT"]},
              "reason_counts": dict(sorted(reasons.items())),
              "reason_counts_by_verdict": {"%s %s" % k: v for k, v in sorted(by_reason_verdict.items())},
              "no_line_rows_kind_counts": dict(kinds.most_common()),
              "no_line_rows_kind_by_origin": dict(sorted(kinds_by_origin.items())),
              "origin_counts": dict(collections.Counter(f["origin"] for f in functions)),
              "excluded_path_prefixes": list(excl),
              "file_spellings_differing_only_in_case": {k: sorted(v) for k, v in raw_spellings.items() if len(v) > 1},
              "function_stats": dict(sorted(fstats.items())), "timing": timing, "project": project,
              "verdict_rules": {
                  "as_in_spike_oracle_v0.0.2": "REJECT: MISSING_RANGE, NO_LINE_ROWS_IN_RANGE; WARN: MULTI_FILE_RANGE (<0.7), "
                                               "NON_PROJECT_SOURCE_DOMINANT, NAME_MISSING",
                  "added_here": "WARN SYSTEM_HEADER_DOMINANT (oracle_dwarf rule, excluded prefixes)",
                  "no_pdb_counterpart": {"DECLARATION_ONLY": "a PDB function record always has code; declarations are not records",
                                         "RANGES_FRAGMENTED": "a PDB function record is one contiguous range [rva, rva+length); "
                                                              "separated code (funclets, cold parts) is a record of its own"}}}
    write_sorted_json(odir / "oracle_functions.json", {**head, "functions": functions, "fold_groups": spike_oracle.fold_groups(by_rva)},
                      "functions")
    timing["peak_ws_mb"] = oracle_pilot.peak_rss_mb()
    (odir / "oracle_report.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--raw", default=None)
    ap.add_argument("--project", default="openttd")
    ap.add_argument("--out", default=None, help="output folder (default: <truth>/<align version>/oracle_pdb_lines)")
    a = ap.parse_args(argv)
    rawp = Path(a.raw) if a.raw else SCRATCH / "raw" / ("pdb_raw_%s_%s.jsonl" % (a.release, a.config))
    rep = process(a.release, a.config, rawp, a.project, a.out)
    print(json.dumps({k: rep[k] for k in ("verdict", "function_counts", "reason_counts", "no_line_rows_kind_counts", "timing")}, indent=1))


if __name__ == "__main__":
    main()
