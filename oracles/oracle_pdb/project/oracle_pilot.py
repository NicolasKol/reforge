"""
oracle_pilot.py - the spike's PDB oracle, driven at the scale of a real program (OpenTTD).

Who calls it: run_pilot.py (stage "oracle"), or a person:
    python oracle_pilot.py --release 15.3 --config P
Reads:  <lab>/truth/<rel>/<cfg>/openttd.pdb, openttd.exe, build_receipt.json
        <lab>/truth/<rel>/<cfg>/truth/pdb_raw.jsonl   (written here by a pdbdump executable)
Writes: <lab>/truth/<rel>/<cfg>/truth/oracle_functions.json, oracle_vtables.json, oracle_classes.json,
        oracle_publics.json, oracle_report.json, pdb_tables.json, origin_summary.json

What is the spike's and what is new:
  * build_functions, build_vtables, build_classes, line_evidence: the spike's oracle.py, imported unchanged.
  * parse_raw_lean (new): the spike's parse_raw keeps every property of every record in memory; at
    OpenTTD's size that does not fit, so this parser streams the dump and keeps only the properties the
    oracle reads.  Which properties those are was established by reading oracle.py; a property the
    oracle reads and this parser drops would show up as a KeyError or a changed control total.
  * origin classes (new): every function record gets one of
        openttd            compiled in this build tree, defined in a file under the release's src/ (not 3rdparty)
        vendored_3rdparty  compiled in this build tree, defined under src/3rdparty/
        vcpkg_dependency   from a library under the vcpkg installed tree (breakpad, liblzma, libpng, ...)
        stdlib             defined in a header of the MSVC toolset or the Windows SDK, whatever object holds it
        crt_runtime        from a library of the toolset or SDK (vcruntime, msvcrt, ucrt, ...), or the linker
        compiler_generated no source line of its own: deleting destructors, funclets, dynamic initialisers ...
    The rule (origin_of) uses only recorded evidence: the compiland's object and library path, the file
    of the line record at the function's first byte, line-record presence, and the name convention of
    funclets.  The evidence used is written next to the class.
  * line_rows are not written into oracle_functions.json (they would make it several GB); the
    per-file row counts, dominant file and first-line file are.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
from oracle_pdb import oracle as spike_oracle  # noqa: E402  (unchanged)
from oracle_pdb import pe_min  # noqa: E402

LAB = lab("openttd")
ORACLE_VERSION = "v0.1.1-pilot"     # v0.1.1: spike oracle v0.0.2 (fold groups stored once); nothing else changed

FN_KEEP = ("symIndexId", "relativeVirtualAddress", "length", "t", "lines", "undecoratedName", "name", "classParentId",
           "virtualBaseOffset", "symTag", "depth")
PUB_KEEP = ("symIndexId", "relativeVirtualAddress", "length", "t", "undecoratedName", "name")
THUNK_KEEP = ("name", "relativeVirtualAddress", "length", "thunkOrdinal", "targetRelativeVirtualAddress", "undecoratedName")
UDT_KEEP = ("symIndexId", "name", "udtKind", "length", "defn_file", "defn_line")
UDTC_KEEP = ("udt", "symTag", "t", "name", "offset", "dataKind", "locationType", "type_str", "bitPosition",
             "virtualBasePointerOffset", "virtualBaseDispIndex", "virtualBaseOffset", "relativeVirtualAddress")
CONTRIB_KEEP = ("relativeVirtualAddress", "length", "addressSection", "compiland", "t")


def peak_rss_mb():
    """Peak working set of this process (Windows), for the scale report."""
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                    ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = wintypes.HANDLE
    gpmi = ctypes.WinDLL("psapi").GetProcessMemoryInfo
    gpmi.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    gpmi(k.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return round(pmc.PeakWorkingSetSize / 1e6)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pick(r, keys):
    return {k: r[k] for k in keys if k in r}


# --------------------------------------------------------------------------- lean raw parse
def parse_raw_lean(path):
    """Same structure as spike_oracle.parse_raw, fewer properties per record (see module docstring)."""
    raw = {"compilands": {}, "functions": [], "thunks": [], "global_function_ids": [], "publics": [],
           "global_thunk_ids": [], "global_data_count": 0, "exports": [], "udts": {}, "udt_children": collections.defaultdict(list),
           "contribs": [], "segments": [], "srcfiles": {}, "linefiles": {}, "tables": {}, "streams": {}, "pdb": None, "end": None,
           "tag_hist": collections.Counter(), "nested_function_records": 0, "labels": [], "framedata": 0,
           "callee_edges": 0, "functions_with_callees": 0, "lines_read": 0, "bytes_read": 0}
    stack = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            raw["lines_read"] += 1
            raw["bytes_read"] += len(line)
            r = json.loads(line)
            k = r["k"]
            if k == "sym":
                d, tag = r["depth"], r["symTag"]
                raw["tag_hist"][tag] += 1
                del stack[d:]
                encl = next((s for s in reversed(stack) if s["symTag"] == 5), None)
                keep = None
                if tag == 2:
                    raw["compilands"][r["symIndexId"]] = {"name": r.get("name"), "library": r.get("libraryName"),
                                                          "details": None, "env": {}}
                elif tag == 3:
                    raw["compilands"][stack[0]["symIndexId"]]["details"] = r
                elif tag == 4:
                    raw["compilands"][stack[0]["symIndexId"]]["env"][r.get("name")] = r.get("value")
                elif tag == 5:
                    if encl is not None:
                        raw["nested_function_records"] += 1
                    keep = pick(r, FN_KEEP)
                    if "type" in r:
                        keep["type"] = {"thisAdjust": r["type"].get("thisAdjust")} if "thisAdjust" in r["type"] else {}
                    keep["_compiland"] = stack[0]["symIndexId"]
                    keep["_inline"], keep["_callees"], keep["_labels"] = [], [], []
                    raw["functions"].append(keep)
                elif tag == 32 and encl is not None:
                    rows = r.get("lines", [])
                    encl["_inline"].append({"name": r.get("name"), "depth": d - encl["depth"], "n_line_rows": len(rows),
                                            "bytes": sum(x[1] for x in rows), "type_id": r.get("typeId")})
                elif tag == 38 and encl is not None:
                    encl["_callees"].append({"name": r.get("name"), "rva": r.get("relativeVirtualAddress")})
                elif tag == 9 and encl is not None:
                    encl["_labels"].append({"name": r.get("name"), "rva": r.get("relativeVirtualAddress")})
                elif tag == 27:
                    raw["thunks"].append(pick(r, THUNK_KEEP))
                stack.append({"symTag": tag, "symIndexId": r["symIndexId"], "depth": d,
                              "_inline": keep["_inline"] if keep else None, "_callees": keep["_callees"] if keep else None,
                              "_labels": keep["_labels"] if keep else None})
            elif k == "global":
                tag = r["symTag"]
                if tag == 5:
                    raw["global_function_ids"].append(r["symIndexId"])
                elif tag == 10:
                    raw["publics"].append(pick(r, PUB_KEEP))
                elif tag == 27:
                    raw["global_thunk_ids"].append(r["symIndexId"])
                elif tag == 7:
                    raw["global_data_count"] += 1
                elif tag == 39:
                    raw["exports"].append(r)
            elif k == "udt":
                raw["udts"][r["symIndexId"]] = pick(r, UDT_KEEP)
            elif k == "udt_child":
                raw["udt_children"][r["udt"]].append(pick(r, UDTC_KEEP))
            elif k == "contrib":
                raw["contribs"].append(pick(r, CONTRIB_KEEP))
            elif k == "segment":
                raw["segments"].append(r)
            elif k == "srcfile":
                raw["srcfiles"][r["id"]] = r
            elif k == "linefile":
                raw["linefiles"][r["id"]] = r
            elif k == "table":
                raw["tables"][r["name"]] = r["count"]
            elif k == "stream":
                raw["streams"][r["name"]] = r
            elif k == "framedata":
                raw["framedata"] += 1
            elif k == "pdb":
                raw["pdb"] = r
            elif k == "end":
                raw["end"] = r
    for fn in raw["functions"]:
        if fn["_callees"]:
            raw["functions_with_callees"] += 1
            raw["callee_edges"] += len(fn["_callees"])
    if raw["end"] is None:
        raise ValueError("%s: no end record - the dump is incomplete" % path)
    return raw


# --------------------------------------------------------------------------- origin classes
def norm(p):
    return (p or "").replace("/", "\\").lower()


class Origins:
    def __init__(self, src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root):
        self.src = norm(str(src_dir)) + "\\src\\"
        self.third = self.src + "3rdparty\\"
        self.build = norm(str(build_dir)) + "\\"
        self.vcpkg = norm(str(vcpkg_installed)) + "\\"
        self.toolset = norm(str(toolset_dir)) + "\\"
        self.sdk = norm(str(sdk_root)) + "\\"

    def of(self, f, comp_name, comp_lib, first_file, n_rows):
        """Returns (origin, evidence)."""
        cn, lib, ff = norm(comp_name), norm(comp_lib), norm(first_file)
        name = f.get("name") or ""
        if comp_name == "* Linker *":
            return "crt_runtime", "compiland is the linker"
        if n_rows == 0 or f["pdb"]["funclet_of"]:
            return "compiler_generated", ("funclet by name convention" if f["pdb"]["funclet_of"] else "no line record in range")
        if ff.startswith(self.toolset) or ff.startswith(self.sdk) or "\\vc\\tools\\msvc\\" in ff or "\\windows kits\\" in ff:
            return "stdlib", "first line in a toolset or SDK header/source"
        if lib.startswith(self.vcpkg) or cn.startswith(self.vcpkg) or "\\vcpkg\\buildtrees\\" in ff or "\\vcpkg\\buildtrees\\" in cn:
            return "vcpkg_dependency", "library or object under the vcpkg tree"
        if lib.startswith(self.toolset) or lib.startswith(self.sdk) or "\\vc\\tools\\msvc\\" in lib or "\\windows kits\\" in lib \
                or cn.startswith("d:\\a\\_work") or "\\vctools\\" in cn or "minkernel\\crts" in ff or "\\crt\\" in ff and not ff.startswith(self.src):
            return "crt_runtime", "library of the toolset or SDK, or runtime source path"
        if cn.startswith(self.build):
            if ff.startswith(self.third):
                return "vendored_3rdparty", "project object, first line under src/3rdparty"
            if ff.startswith(self.src) or ff.startswith(self.build):
                return "openttd", "project object, first line under src/ or the build tree (generated)"
            return "unknown", "project object, first line outside src/, toolset and SDK: " + ff[:120]
        return "unknown", "compiland %s, library %s, first file %s" % (cn[:80], lib[:80], ff[:80])


def first_line_file(rows, rva, linefiles):
    for x in rows:
        if x[0] == rva:
            return linefiles.get(x[4], {}).get("fileName")
    if rows:
        x = min(rows, key=lambda r: r[0])
        return linefiles.get(x[4], {}).get("fileName")
    return None


# --------------------------------------------------------------------------- driver
def run_dump(pdbdump, pdb, dest, dll):
    t0 = time.perf_counter()
    r = subprocess.run([str(pdbdump), str(pdb), str(dest), str(dll)], capture_output=True, text=True, errors="replace")
    return {"exit_code": r.returncode, "stderr": r.stderr.strip()[:2000], "seconds": round(time.perf_counter() - t0, 1),
            "bytes": dest.stat().st_size if dest.is_file() else 0}


def process(release, config, pdbdump, dll, redump=False):
    tdir = LAB / "truth" / release / config
    out = tdir / "truth"
    out.mkdir(exist_ok=True)
    receipt = json.loads((tdir / "build_receipt.json").read_text(encoding="utf-8"))
    exe, pdb = tdir / "openttd.exe", tdir / "openttd.pdb"
    rawp = out / "pdb_raw.jsonl"
    timing = {}
    if redump or not rawp.is_file():
        timing["dump"] = run_dump(pdbdump, pdb, rawp, dll)
        if timing["dump"]["exit_code"] != 0:
            raise SystemExit("pdbdump failed: %s" % timing["dump"])
    t0 = time.perf_counter()
    raw = parse_raw_lean(rawp)
    timing["parse_seconds"] = round(time.perf_counter() - t0, 1)
    timing["peak_rss_mb_after_parse"] = peak_rss_mb()
    pe = pe_min.PE(exe)
    src_dir = LAB / "src" / ("openttd-" + release)
    bdir = LAB / "builds" / release / config
    project_dirs = [norm(str(src_dir)) + "\\src\\", norm(str(bdir)) + "\\"]
    compiland_user = {i: norm(c["name"]).startswith(norm(str(bdir)) + "\\") for i, c in raw["compilands"].items()}
    t0 = time.perf_counter()
    functions, fstats, used_pub, by_rva, pub_by_rva = spike_oracle.build_functions(raw, project_dirs, compiland_user)
    timing["build_functions_seconds"] = round(time.perf_counter() - t0, 1)

    # origin classes and slimming
    tc = receipt["toolchain"]
    # the dependency tree this build used (16.0-RC1 and the 14.44 builds have their own; was hard-coded to the 15.x/14.51 tree)
    vcpkg_dir = Path(receipt.get("dependencies", {}).get("installed_dir") or LAB / "tools" / "vcpkg_installed")
    orig = Origins(src_dir, bdir, vcpkg_dir, Path(tc["vs_root"]) / "VC" / "Tools" / "MSVC" / tc["msvc_toolset_version"],
                   r"C:\Program Files (x86)\Windows Kits\10")
    rec_by_id = {r["symIndexId"]: r for r in raw["functions"]}
    origin_counts, origin_evidence = collections.Counter(), collections.Counter()
    unknown_examples = []
    for f in functions:
        r = rec_by_id[f["pdb"]["sym_index_id"]]
        comp = raw["compilands"].get(r["_compiland"], {})
        ff = first_line_file(r.get("lines", []), f["pdb"]["rva"], raw["linefiles"])
        o, ev = orig.of(f, comp.get("name"), comp.get("library"), ff, f["n_line_rows"])
        f["origin"], f["origin_evidence"] = o, ev
        f["first_line_file"] = ff
        origin_counts[o] += 1
        origin_evidence["%s <- %s" % (o, ev if not ev.startswith("project object, first line outside") else "project object, first line outside src/ toolset SDK")] += 1
        if o == "unknown" and len(unknown_examples) < 30:
            unknown_examples.append({"name": f["name"], "rva": f["pdb"]["rva"], "evidence": ev})
        f["line_rows"] = []
        f["pdb"]["n_inline_sites"] = len(f["pdb"]["inline_sites"])
        f["pdb"]["inline_bytes"] = sum(s["bytes"] for s in f["pdb"]["inline_sites"])
        f["pdb"]["inline_sites"] = []        # names kept only as counts; see module docstring
        # fold partners: pdb.folded_group_rva (set by the spike oracle since v0.0.2; up to v0.1.0 this loop
        # derived it from the spike's quadratic per-record folded_with list and then emptied that list).
        # The members of each group are written once, as "fold_groups" of oracle_functions.json.
    del rec_by_id

    thunks = [{"name": t.get("name"), "rva": t.get("relativeVirtualAddress"), "length": t.get("length"),
               "thunk_ordinal": t.get("thunkOrdinal"), "target_rva": t.get("targetRelativeVirtualAddress"),
               "undecorated_name": t.get("undecoratedName")} for t in raw["thunks"]]
    thunk_by_rva = {t["rva"]: t for t in thunks if t["rva"] is not None}
    public_only, pstats = [], collections.Counter()
    for p in raw["publics"]:
        t = set(p.get("t", []))
        pstats["public symbols"] += 1
        if "function" not in t and "code" not in t:
            continue
        pstats["public symbols flagged function or code"] += 1
        rva = p.get("relativeVirtualAddress")
        if p["symIndexId"] in used_pub:
            pstats["  matched to a function record as its decorated name"] += 1
        elif rva in by_rva:
            pstats["  at the start of a function record under another name (alias)"] += 1
            public_only.append({"name": p["name"], "undecorated_name": p.get("undecoratedName"), "rva": rva,
                                "length": p.get("length"), "relation": "alias_of_function_record",
                                # capped: at a folded address every alias would list the whole group
                                "function_ids": [f["function_id"] for f in by_rva[rva][:8]],
                                "n_function_records": len(by_rva[rva])})
        elif rva in thunk_by_rva:
            pstats["  at a thunk record"] += 1
        else:
            pstats["  no function or thunk record at that address"] += 1
            public_only.append({"name": p["name"], "undecorated_name": p.get("undecoratedName"), "rva": rva,
                                "length": p.get("length"), "relation": "no_function_record", "function_ids": []})
    t0 = time.perf_counter()
    vtables, vstats = spike_oracle.build_vtables(raw, pe, by_rva, pub_by_rva, thunk_by_rva)
    for t_ in vtables:                       # same reason: a slot at a folded address lists the whole group
        for s_ in t_["slots"]:
            s_["n_function_records"] = len(s_["function_ids"])
            s_["function_ids"] = s_["function_ids"][:8]
            s_["function_names"] = s_["function_names"][:8]
            s_["lists_truncated_to"] = 8
    classes, cstats = spike_oracle.build_classes(raw)
    timing["vtables_classes_seconds"] = round(time.perf_counter() - t0, 1)
    typedesc = {}
    for p in raw["publics"]:
        if p.get("name", "").startswith("??_R0"):
            m = spike_oracle.TYPEDESC_NAME.match(p.get("undecoratedName") or "")
            typedesc["." + p["name"][5:-2]] = {"class_name": m.group("cls") if m else None, "rva": p.get("relativeVirtualAddress"),
                                               "symbol": p["name"]}

    # ---- control totals
    walk_ids = sorted(f["pdb"]["sym_index_id"] for f in functions)
    rsds = pe.rsds()
    pdb_guid = (raw["pdb"].get("guid") or "").upper()
    src_check = collections.Counter()
    src_check["line-record file ids"] = len(raw["linefiles"])
    src_check["line-record file ids that are also ids of the SourceFiles table"] = len(set(raw["linefiles"]) & set(raw["srcfiles"]))
    src_prefix = norm(str(src_dir)) + "\\"
    mismatched = []
    for s in raw["linefiles"].values():
        fn = s.get("fileName") or ""
        if norm(fn).startswith(src_prefix):
            src_check["source files of the release checkout named by line records"] += 1
            src_check["  checksum type %s" % s.get("checksumType")] += 1
            p = Path(fn)
            if not p.is_file():
                src_check["  file not on disk"] += 1
                continue
            same = s.get("checksumType") == 3 and s.get("checksum") == sha256_file(p)
            src_check["  checksum equals sha256 of the file in the checkout" if same else "  checksum DIFFERS from the file in the checkout"] += 1
            if not same and len(mismatched) < 20:
                mismatched.append(fn)
    sec_pdb = []
    for h in raw["streams"].get("SECTIONHEADERS", {}).get("items_hex", []):
        b = bytes.fromhex(h)
        name, vsize, va, rawsize, rawptr = struct.unpack_from("<8sIIII", b, 0)
        sec_pdb.append((name.rstrip(b"\0").decode("latin1"), va, vsize, rawsize, rawptr))
    sec_exe = [(s["name"], s["rva"], s["vsize"], s["rawsize"], s["raw"]) for s in pe.sections]
    flags_count = collections.Counter(fl for f in functions for fl in f["pdb"]["flags"])
    verdicts = collections.Counter(f["verdict"] for f in functions)
    reasons = collections.Counter(r for f in functions for r in f["reasons"])
    groups = [g for g in by_rva.values() if len(g) > 1]
    comp_details = []
    for i, c in raw["compilands"].items():
        d = c["details"] or {}
        comp_details.append({"name": c["name"], "library": c["library"], "is_project_object": compiland_user[i],
                             "compiler": d.get("compilerName"), "language": d.get("language"),
                             "front_end": "%s.%s.%s.%s" % (d.get("frontEndMajor"), d.get("frontEndMinor"), d.get("frontEndBuild"), d.get("frontEndQFE")) if d else None,
                             "back_end": "%s.%s.%s.%s" % (d.get("backEndMajor"), d.get("backEndMinor"), d.get("backEndBuild"), d.get("backEndQFE")) if d else None,
                             "flags": sorted(d.get("t", [])), "command_line": c["env"].get("cmd")})
    distinct_by_origin = collections.Counter()
    for rva, g in by_rva.items():
        os_ = {f["origin"] for f in g}
        distinct_by_origin[next(iter(os_)) if len(os_) == 1 else "mixed (folded across origins)"] += 1
    exe_sha = sha256_file(exe)
    ok = bool(functions) and bool(rsds) and rsds[0]["guid"] == pdb_guid and rsds[0]["age"] == raw["pdb"].get("age")
    report = {
        "package_name": "oracle_pdb", "oracle_version": ORACLE_VERSION, "spike_oracle_version": spike_oracle.ORACLE_VERSION,
        "schema_version": spike_oracle.SCHEMA_VERSION + "+pilot.0", "profile_id": spike_oracle.PROFILE_ID,
        "binary_path": str(exe), "binary_sha256": exe_sha, "pdb_path": str(pdb), "pdb_sha256": receipt["artifacts"]["pdb"]["sha256"],
        "job": receipt["job"], "verdict": "ACCEPT" if ok else "REJECT",
        "reasons": [] if ok else ["PDB_DOES_NOT_MATCH_EXECUTABLE" if functions else "NO_FUNCTION_RECORDS"],
        "function_counts": {"total": len(functions), "accept": verdicts["ACCEPT"], "warn": verdicts["WARN"], "reject": verdicts["REJECT"]},
        "origin_counts_function_records": dict(origin_counts), "origin_counts_distinct_start_addresses": dict(distinct_by_origin),
        "origin_rule_evidence": dict(sorted(origin_evidence.items())), "origin_unknown_examples": unknown_examples,
        "timing": timing, "raw_dump": {"lines": raw["lines_read"], "bytes": raw["bytes_read"]},
        "controls": {
            "pdb_guid": pdb_guid, "pdb_age": raw["pdb"].get("age"), "exe_rsds": rsds, "pdb_matches_exe_rsds": ok,
            "image_base": hex(pe.image_base), "entry_rva": hex(pe.entry_rva),
            "function_records_by_compiland_walk": len(functions),
            "function_records_by_global_enumeration": len(raw["global_function_ids"]),
            "both_enumerations_return_the_same_ids": walk_ids == sorted(raw["global_function_ids"]),
            "function_records_nested_in_a_function": raw["nested_function_records"],
            "function_records_from_project_objects": sum(1 for f in functions if f["pdb"]["compiland_is_project_object"]),
            "distinct_function_start_addresses": len(by_rva),
            "function_records_without_range": sum(1 for f in functions if not f["ranges"]),
            "folded_groups": len(groups), "function_records_in_folded_groups": sum(len(g) for g in groups),
            "folded_groups_project": sum(1 for g in groups if any(f["pdb"]["compiland_is_project_object"] for f in g)),
            "funclet_records_by_name_convention": sum(1 for f in functions if f["pdb"]["funclet_of"]),
            "thunk_records": len(thunks), "thunk_records_by_global_enumeration": len(raw["global_thunk_ids"]),
            "function_stats": dict(sorted(fstats.items())), "public_symbol_stats": dict(pstats),
            "function_flags": dict(sorted(flags_count.items())), "reasons": dict(sorted(reasons.items())),
            "symbol_tags_seen_under_compilands": {spike_oracle.SYMTAG.get(k, "tag%d" % k): v for k, v in sorted(raw["tag_hist"].items())},
            "locals_and_parameters_not_written": raw["end"].get("locals_and_parameters_not_written"),
            "callee_edges": raw["callee_edges"], "functions_with_callee_records": raw["functions_with_callees"],
            "pdb_tables": raw["tables"], "pdb_debug_streams": {k: v["count"] for k, v in raw["streams"].items()},
            "frame_data_rows": raw["framedata"], "source_checksums": dict(src_check), "source_checksum_mismatch_examples": mismatched,
            "section_headers_in_pdb_equal_exe": sec_pdb == sec_exe, "sections": len(sec_exe),
            "vtables": dict(sorted(vstats.items())), "classes": dict(sorted(cstats.items())),
            "type_descriptor_symbols": len(typedesc), "compilands": len(raw["compilands"]),
            "project_compilands": sum(compiland_user.values()),
        },
    }
    timing["peak_rss_mb"] = peak_rss_mb()
    head = {"package_name": "oracle_pdb", "oracle_version": ORACLE_VERSION, "schema_version": report["schema_version"],
            "profile_id": spike_oracle.PROFILE_ID, "binary_path": str(exe), "binary_sha256": exe_sha,
            "address_space": "rva", "image_base": hex(pe.image_base),
            "range_end_convention": "exclusive: high = rva + length of the PDB function record"}
    (out / "oracle_functions.json").write_text(json.dumps({**head, "functions": functions,
                                                           "fold_groups": spike_oracle.fold_groups(by_rva), "thunks": thunks,
                                                           "public_only_code_symbols": public_only}), encoding="utf-8")
    (out / "oracle_vtables.json").write_text(json.dumps({**head, "vtables": vtables, "type_descriptors": typedesc}), encoding="utf-8")
    (out / "oracle_classes.json").write_text(json.dumps({**head, "classes": classes}), encoding="utf-8")
    (out / "oracle_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (out / "oracle_publics.json").write_text(json.dumps(
        [{"name": p.get("name"), "rva": p.get("relativeVirtualAddress"), "length": p.get("length"),
          "function": "function" in p.get("t", []), "code": "code" in p.get("t", []),
          "undecorated_name": p.get("undecoratedName")} for p in raw["publics"]]), encoding="utf-8")
    contribs = [{"rva": c.get("relativeVirtualAddress"), "length": c.get("length"), "section": c.get("addressSection"),
                 "compiland": c.get("compiland"), "flags": c.get("t", [])} for c in raw["contribs"]]
    (out / "pdb_tables.json").write_text(json.dumps({"section_contributions": contribs, "sections_in_pdb": sec_pdb,
                                                     "compilands": comp_details, "segments": raw["segments"],
                                                     "exports": raw["exports"]}), encoding="utf-8")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--pdbdump", default=str(LAB / "tools" / "spike_pdbdump" / "tools" / "pdbdump.exe"))
    ap.add_argument("--dll", default=r"C:\Program Files\Microsoft Visual Studio\18\Insiders\DIA SDK\bin\amd64\msdia140.dll")
    ap.add_argument("--redump", action="store_true")
    args = ap.parse_args(argv)
    rep = process(args.release, args.config, args.pdbdump, args.dll, args.redump)
    if os.environ.get("REFORGE_DROP_RAW_DUMP") == "1":
        # the raw DIA dump is regenerable in about a minute; dropping it saves ~1 GB per build
        (LAB / "truth" / args.release / args.config / "truth" / "pdb_raw.jsonl").unlink(missing_ok=True)
    print(json.dumps({k: rep[k] for k in ("verdict", "function_counts", "origin_counts_function_records", "timing", "raw_dump")}, indent=1))
    return 0 if rep["verdict"] == "ACCEPT" else 1


if __name__ == "__main__":
    sys.exit(main())
