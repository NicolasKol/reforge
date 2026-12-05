"""
oracle.py - PDB oracle of the Windows arm (spike): raw DIA records -> function-level truth.

Who calls it: run_slice.py (stage "oracle") per build cell, or a person:
    python oracle_pdb/oracle.py <cell dir> --programs-dir <programs>
Reads:  <cell>/truth/pdb_raw.jsonl (written by pdbdump), <cell>/build_receipt.json,
        <cell>/<program>.exe (only for: image base, RSDS record, section table, vtable slot bytes)
Writes: <cell>/truth/oracle_functions.json   functions, thunks, public-only code symbols
        <cell>/truth/oracle_vtables.json     vftable symbols with the function(s) behind every slot
        <cell>/truth/oracle_classes.json     user-defined types: fields, bases, virtual functions
        <cell>/truth/oracle_report.json      binary verdict and control totals
        <cell>/truth/pdb_tables.json         section contributions, section headers, compilands

Address convention, stated once: every address is an RVA (offset from the image base); every range
is [low, high) with high = rva + length, i.e. the END IS EXCLUSIVE.  crosscheck.py tests that claim
against the bytes of the image and against the exception directory before anything is graded.

Nothing here is a judgement: every field is copied or counted from PDB records, and a verdict is a
function of recorded reasons.  Where a field name is shared with oracle_dwarf's schema 0.3 but the
meaning differs, WIN_ARM_SPIKE.md says so.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from oracle_pdb import pe_min  # noqa: E402

PACKAGE_NAME = "oracle_pdb"
ORACLE_VERSION = "v0.0.2-spike"   # v0.0.2: fold groups stored once (fold_groups); vtable slot lists shared per target
SCHEMA_VERSION = "0.3+pdb.1"      # pdb.1: pdb.folded_with (per record) -> pdb.folded_group_rva + top-level fold_groups
PROFILE_ID = "windows-x86_64-msvc-pdb"
MIN_DOMINANT_FILE_RATIO = 0.7      # same threshold as oracle_dwarf's profile

SYMTAG = {1: "Exe", 2: "Compiland", 3: "CompilandDetails", 4: "CompilandEnv", 5: "Function", 6: "Block", 7: "Data",
          8: "Annotation", 9: "Label", 10: "PublicSymbol", 11: "UDT", 12: "Enum", 13: "FunctionType", 17: "Typedef",
          18: "BaseClass", 21: "FuncDebugStart", 22: "FuncDebugEnd", 23: "UsingNamespace", 25: "VTable", 27: "Thunk",
          31: "CallSite", 32: "InlineSite", 37: "Caller", 38: "Callee", 39: "Export", 40: "HeapAllocationSite",
          41: "CoffGroup", 42: "Inlinee"}
FUNCTION_FLAGS = ("virtual", "intro", "pure", "isStatic", "compilerGenerated", "noInline", "noReturn", "notReached",
                  "inlSpec", "wasInlined", "isNaked", "hasEH", "hasSEH", "hasEHa", "hasAlloca", "hasSetJump",
                  "hasInlAsm", "hasSecurityChecks", "optimizedCodeDebugInfo", "isOptimizedForSpeed", "isPGO",
                  "hasControlFlowCheck", "framePointerPresent", "customCallingConvention")
# Names the compiler gives to separately placed pieces of a function (exception funclets).  A naming
# convention, recorded as such: `outer'::`1'::catch$0, ...::fin$0, ...::dtor$0
FUNCLET_NAME = re.compile(r"^`(?P<outer>.+)'::`\d+'::(?P<kind>catch|fin|dtor|filt)\$\d+$")
VFTABLE_NAME = re.compile(r"^const (?P<cls>.+)::`vftable'(?:\{for `(?P<base>.+)'\})?$")
TYPEDESC_NAME = re.compile(r"^(?:class|struct|union|enum) (?P<cls>.+) `RTTI Type Descriptor'$")


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hx(v):
    return "0x%x" % v


# --------------------------------------------------------------------------- raw records
def parse_raw(path):
    raw = {"compilands": {}, "functions": [], "thunks": [], "global_function_ids": [], "publics": [],
           "global_thunk_ids": [], "global_data": [], "exports": [], "udts": {}, "udt_children": collections.defaultdict(list),
           "contribs": [], "segments": [], "srcfiles": {}, "linefiles": {}, "tables": {}, "streams": {}, "pdb": None, "end": None,
           "tag_hist": collections.Counter(), "nested_function_records": 0, "labels": [], "framedata": 0,
           "callee_edges": 0, "functions_with_callees": 0}
    stack = []          # records on the path from the compiland to the current symbol
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            k = r["k"]
            if k == "sym":
                d, tag = r["depth"], r["symTag"]
                raw["tag_hist"][tag] += 1
                del stack[d:]
                encl = next((s for s in reversed(stack) if s["symTag"] == 5), None)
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
                    r["_compiland"] = stack[0]["symIndexId"]
                    r["_inline"], r["_callees"], r["_labels"] = [], [], []
                    raw["functions"].append(r)
                elif tag == 32 and encl is not None:
                    rows = r.get("lines", [])
                    encl["_inline"].append({"name": r.get("name"), "depth": d - encl["depth"], "n_line_rows": len(rows),
                                            "bytes": sum(x[1] for x in rows), "type_id": r.get("typeId")})
                elif tag == 38 and encl is not None:
                    encl["_callees"].append({"name": r.get("name"), "rva": r.get("relativeVirtualAddress")})
                elif tag == 9 and encl is not None:
                    encl["_labels"].append({"name": r.get("name"), "rva": r.get("relativeVirtualAddress")})
                elif tag == 27:
                    raw["thunks"].append(r)
                stack.append({"symTag": tag, "symIndexId": r["symIndexId"], "depth": d,
                              "_inline": r.get("_inline"), "_callees": r.get("_callees"), "_labels": r.get("_labels")})
            elif k == "global":
                tag = r["symTag"]
                if tag == 5:
                    raw["global_function_ids"].append(r["symIndexId"])
                elif tag == 10:
                    raw["publics"].append(r)
                elif tag == 27:
                    raw["global_thunk_ids"].append(r["symIndexId"])
                elif tag == 7:
                    raw["global_data"].append(r)
                elif tag == 39:
                    raw["exports"].append(r)
            elif k == "udt":
                raw["udts"][r["symIndexId"]] = r
            elif k == "udt_child":
                raw["udt_children"][r["udt"]].append(r)
            elif k == "contrib":
                raw["contribs"].append(r)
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


# --------------------------------------------------------------------------- functions
def line_evidence(rows, srcfiles):
    """Same quantities as oracle_dwarf's line span, from PDB line records [rva, len, line, lineEnd, fileId]."""
    pairs = [(srcfiles.get(x[4], {}).get("fileName", "<file %d>" % x[4]), x[2]) for x in rows]
    out = {"n_line_rows": len(pairs), "dominant_file": None, "dominant_file_ratio": 0.0, "line_min": None,
           "line_max": None, "line_rows": [], "file_row_counts": {}}
    if not pairs:
        return out
    files = collections.Counter(p for p, _ in pairs)
    dom, n = sorted(files.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    lines = [ln for p, ln in pairs if p == dom]
    out.update(dominant_file=dom, dominant_file_ratio=round(n / len(pairs), 4), line_min=min(lines), line_max=max(lines),
               file_row_counts=dict(sorted(files.items())),
               line_rows=[{"file": p, "line": ln, "count": c} for (p, ln), c in sorted(collections.Counter(pairs).items())])
    return out


def build_functions(raw, project_dirs, compiland_user):
    udt_name = {i: u.get("name") for i, u in raw["udts"].items()}
    pub_by_rva = collections.defaultdict(list)
    for p in raw["publics"]:
        if "relativeVirtualAddress" in p:
            pub_by_rva[p["relativeVirtualAddress"]].append(p)
    out, stats = [], collections.Counter()
    used_pub = set()
    seen_ids = collections.Counter()
    for r in raw["functions"]:
        flags = set(r.get("t", []))
        rva, length = r.get("relativeVirtualAddress"), r.get("length", 0)
        ev = line_evidence(r.get("lines", []), raw["linefiles"])
        reasons = []
        if rva is None or not length:
            reasons.append("MISSING_RANGE")
        if ev["n_line_rows"] == 0:
            reasons.append("NO_LINE_ROWS_IN_RANGE")
        verdict = "REJECT" if reasons else "ACCEPT"
        if verdict != "REJECT":
            dom = (ev["dominant_file"] or "").lower()
            if ev["dominant_file_ratio"] < MIN_DOMINANT_FILE_RATIO:
                reasons.append("MULTI_FILE_RANGE")
            if not any(dom.startswith(d) for d in project_dirs):
                reasons.append("NON_PROJECT_SOURCE_DOMINANT")
            if not r.get("name"):
                reasons.append("NAME_MISSING")
            if reasons:
                verdict = "WARN"
        # decorated name: the public symbol at the same address whose undecorated form is identical
        und = r.get("undecoratedName")
        matches = [p for p in pub_by_rva.get(rva, []) if p.get("undecoratedName") == und] if rva is not None else []
        linkage, linkage_note = None, None
        if len(matches) == 1:
            linkage = matches[0]["name"]
            used_pub.add(matches[0]["symIndexId"])
            stats["linkage_name: one public with identical undecorated name"] += 1
        elif len(matches) > 1:
            linkage_note = "SEVERAL_PUBLICS_MATCH"
            stats["linkage_name: several publics match"] += 1
            for p in matches:
                used_pub.add(p["symIndexId"])
        elif "isStatic" in flags:
            linkage_note = "STATIC_HAS_NO_PUBLIC"
            stats["linkage_name: none, function is static"] += 1
        else:
            linkage_note = "NO_PUBLIC_WITH_SAME_UNDECORATION"
            stats["linkage_name: none, function is not static"] += 1
        comp = raw["compilands"].get(r["_compiland"], {})
        cls = udt_name.get(r.get("classParentId")) if r.get("classParentId") is not None else None
        if r.get("classParentId") is not None and cls is None:
            stats["class parent id without a UDT record"] += 1
        m = FUNCLET_NAME.match(r.get("name") or "")
        ftype = r.get("type") or {}
        key = linkage or "%s@%s" % (und or r.get("name"), os.path.basename(comp.get("name") or "?"))
        fid = "pdb:%08x:%s" % (rva or 0, key)
        seen_ids[fid] += 1
        if seen_ids[fid] > 1:
            fid += "#%d" % seen_ids[fid]
            stats["function_id needed an ordinal"] += 1
        out.append({
            "function_id": fid,
            "die_offset": None, "cu_offset": None,            # no PDB counterpart
            "name": r.get("name"),
            "linkage_name": linkage,
            "decl_file": None, "decl_line": None, "decl_column": None, "comp_dir": None,
            "cu_id": comp.get("name") or "",
            "decl_missing_reason": "PDB_FUNCTION_RECORD_HAS_NO_DECLARATION_COORDINATE",
            "ranges": [{"low": hx(rva), "high": hx(rva + length)}] if rva is not None and length else [],
            "dominant_file": ev["dominant_file"], "dominant_file_ratio": ev["dominant_file_ratio"],
            "line_min": ev["line_min"], "line_max": ev["line_max"], "n_line_rows": ev["n_line_rows"],
            "line_rows": ev["line_rows"] if verdict != "REJECT" else [],
            "file_row_counts": ev["file_row_counts"] if verdict != "REJECT" else {},
            "verdict": verdict, "reasons": reasons,
            "source_extract": None, "source_ready": "NO",
            "pdb": {
                "sym_index_id": r["symIndexId"], "rva": rva, "length": length,
                "undecorated_name": und, "linkage_name_note": linkage_note,
                "class_name": cls,
                "compiland": comp.get("name"), "library": comp.get("library"),
                "compiland_is_project_object": compiland_user.get(r["_compiland"], False),
                "flags": sorted(f for f in flags if f in FUNCTION_FLAGS),
                "flags_other": sorted(f for f in flags if f not in FUNCTION_FLAGS),
                "this_adjust": ftype.get("thisAdjust"),
                "virtual_base_offset_raw": r.get("virtualBaseOffset"),
                "vtable_slot_if_intro": (r["virtualBaseOffset"] // 8) if "intro" in flags and "virtualBaseOffset" in r else None,
                "first_line": next((x[2] for x in r.get("lines", []) if x[0] == rva), None),
                "funclet_of": m.group("outer") if m else None, "funclet_kind": m.group("kind") if m else None,
                "inline_sites": r["_inline"], "n_callees": len(r["_callees"]),
                "labels": r["_labels"],
                "callees": sorted({c["name"] for c in r["_callees"] if c.get("name")}),
                "folded_group_rva": None, "n_function_records_at_address": 1,
                "inlined_elsewhere_flag": "wasInlined" in flags,
                "inline_sites_elsewhere_by_name": 0,
            },
        })
    # identical-code folding: several function records at one address
    by_rva = collections.defaultdict(list)
    for f in out:
        if f["ranges"]:
            by_rva[f["pdb"]["rva"]].append(f)
    # Up to v0.0.1 every record listed all its fold partners (pdb.folded_with): quadratic in the group size
    # (Godot 4.7.2 P_editor: 3.28e9 entries, groups up to 26,266 records).  A record now names its group by
    # the group's address; the members are listed once per group by fold_groups(), and folded_with() gives
    # the former per-record list back.
    for rva, group in by_rva.items():
        if len(group) > 1:
            for f in group:
                f["pdb"]["folded_group_rva"] = rva
                f["pdb"]["n_function_records_at_address"] = len(group)
    # inlining seen from the other side: inline sites that carry this function's name (a name-level join)
    site_names = collections.Counter()
    for f in out:
        for s in f["pdb"]["inline_sites"]:
            if s["name"] != f["name"]:
                site_names[s["name"]] += 1
    for f in out:
        f["pdb"]["inline_sites_elsewhere_by_name"] = site_names.get(f["name"], 0)
    return out, stats, used_pub, by_rva, pub_by_rva


def fold_groups(by_rva):
    """One entry per address with several function records: its RVA and the sorted function_ids there.
    Linear in the number of records (each id appears once)."""
    return [{"rva": rva, "function_ids": sorted(f["function_id"] for f in group)}
            for rva, group in sorted(by_rva.items()) if len(group) > 1]


def folded_with(function, members_by_rva):
    """The per-record list schema 0.3+pdb.0 stored as pdb.folded_with: the other function_ids at the record's
    address, sorted.  members_by_rva = {g["rva"]: g["function_ids"] for g in <oracle_functions.json>["fold_groups"]}."""
    g = function["pdb"]["folded_group_rva"]
    if g is None:
        return []
    me, skipped, out = function["function_id"], False, []
    for i in members_by_rva[g]:
        if i == me and not skipped:
            skipped = True          # drop the record itself once (function_ids are unique; an equal id would stay)
        else:
            out.append(i)
    return out


# --------------------------------------------------------------------------- vtables
def build_vtables(raw, pe, by_rva, pub_by_rva, thunk_by_rva):
    relocs = pe.dir64_relocs()
    tables, stats = [], collections.Counter()
    # v0.0.2: the three name lists of a slot are built once per target address and shared by every slot that
    # points there (they are never modified).  Built per slot, a folded address with N records behind M slots
    # held N*M entries: 1.13e9 on Godot 4.7.2 P_editor.  The written files are the same bytes.
    at_target = {}
    for p in raw["publics"]:
        name = p.get("name", "")
        if name.startswith("??_8"):
            stats["vbtable symbols (not expanded)"] += 1
        if not name.startswith("??_7"):
            continue
        m = VFTABLE_NAME.match(p.get("undecoratedName") or "")
        if not m or "relativeVirtualAddress" not in p:
            stats["vftable symbols whose undecorated name was not understood"] += 1
            continue
        rva, length = p["relativeVirtualAddress"], p.get("length", 0)
        if length % 8:
            stats["vftable symbols whose length is not a multiple of 8"] += 1
        slots = []
        for i in range(length // 8):
            target = pe.u64(rva + 8 * i) - pe.image_base
            if target not in at_target:
                fns = by_rva.get(target, [])
                at_target[target] = ([f["function_id"] for f in fns], [f["name"] for f in fns],
                                     [q["name"] for q in pub_by_rva.get(target, [])])
            fn_ids, fn_names, pubs = at_target[target]
            if fn_ids:
                kind = "function"
            elif target in thunk_by_rva:
                kind = "thunk"
            elif pubs:
                kind = "public_code_symbol"
            else:
                kind = "unknown"
            stats["slot targets: " + kind] += 1
            if (rva + 8 * i) not in relocs:
                stats["slots without a base relocation"] += 1
            slots.append({"index": i, "target_rva": target, "kind": kind,
                          "function_ids": fn_ids,
                          "function_names": fn_names,
                          "thunk": thunk_by_rva.get(target, {}).get("name"),
                          "public_names": pubs})
        loc = pe.u64(rva - 8) - pe.image_base
        loc_names = [q["name"] for q in pub_by_rva.get(loc, [])]
        stats["locator pointer before the table names a ??_R4 symbol" if any(n.startswith("??_R4") for n in loc_names)
              else "locator pointer before the table names no ??_R4 symbol"] += 1
        tables.append({"symbol": name, "class_name": m.group("cls"), "for_base": m.group("base"), "rva": rva,
                       "length": length, "n_slots": length // 8, "locator_symbols": loc_names, "slots": slots})
        stats["vftable symbols"] += 1
        stats["slots"] += length // 8
    tables.sort(key=lambda t: t["rva"])
    return tables, stats


# --------------------------------------------------------------------------- classes
def build_classes(raw):
    classes, stats = [], collections.Counter()
    seen = {}
    for uid, u in raw["udts"].items():
        kids = raw["udt_children"].get(uid, [])
        fields, bases, vfuncs, n_funcs, shape = [], [], [], 0, None
        for c in kids:
            tag, t = c["symTag"], set(c.get("t", []))
            if tag == 7:
                fields.append({"name": c.get("name"), "offset": c.get("offset"), "data_kind": c.get("dataKind"),
                               "location_type": c.get("locationType"), "type": c.get("type_str"),
                               "bit_position": c.get("bitPosition") if c.get("locationType") == 6 else None})
            elif tag == 18:
                bases.append({"name": c.get("name"), "offset": c.get("offset"), "virtual": "virtualBaseClass" in t,
                              "indirect_virtual": "indirectVirtualBaseClass" in t,
                              "vbptr_offset": c.get("virtualBasePointerOffset"), "vb_disp_index": c.get("virtualBaseDispIndex")})
            elif tag == 5:
                n_funcs += 1
                if "virtual" in t:
                    vfuncs.append({"name": c.get("name"), "intro": "intro" in t, "pure": "pure" in t,
                                   "compiler_generated": "compilerGenerated" in t,
                                   "virtual_base_offset_raw": c.get("virtualBaseOffset"),
                                   "has_address": "relativeVirtualAddress" in c})
            elif tag == 25:
                shape = c.get("type_str")
        rec = {"name": u.get("name"), "udt_kind": u.get("udtKind"), "length": u.get("length"),
               "defn_file": u.get("defn_file"), "defn_line": u.get("defn_line"),
               "fields": fields, "bases": bases, "virtual_functions": vfuncs, "n_member_functions": n_funcs,
               "vtable_shape": shape}
        # the same type often has one record with and one without a definition coordinate
        blob = json.dumps({k: v for k, v in rec.items() if k not in ("defn_file", "defn_line")}, sort_keys=True)
        prev = seen.get((rec["name"], blob))
        if prev is not None:
            stats["UDT records equal to an earlier one except for the definition coordinate"] += 1
            if prev["defn_file"] is None and rec["defn_file"] is not None:
                prev.update(defn_file=rec["defn_file"], defn_line=rec["defn_line"])
            continue
        seen[(rec["name"], blob)] = rec
        classes.append(rec)
    names = collections.Counter(c["name"] for c in classes)
    stats["UDT records"] = len(raw["udts"])
    stats["distinct UDT contents kept"] = len(classes)
    stats["names with several different contents"] = sum(1 for n in names.values() if n > 1)
    stats["names with several different contents, excluding <unnamed-...>"] = sum(
        1 for k, n in names.items() if n > 1 and not (k or "").startswith("<unnamed"))
    return classes, stats


# --------------------------------------------------------------------------- driver
def process_cell(cdir, programs_dir):
    cdir = Path(cdir)
    receipt = json.loads((cdir / "build_receipt.json").read_text(encoding="utf-8"))
    program = receipt["job"]["program"]
    exe = cdir / (program + ".exe")
    truth = cdir / "truth"
    raw = parse_raw(truth / "pdb_raw.jsonl")
    pe = pe_min.PE(exe)
    project_dirs = [str(Path(programs_dir).resolve() / program).lower() + os.sep]
    obj_dir = str((cdir / "obj").resolve()).lower() + os.sep
    compiland_user = {i: (c["name"] or "").lower().startswith(obj_dir) for i, c in raw["compilands"].items()}
    functions, fstats, used_pub, by_rva, pub_by_rva = build_functions(raw, project_dirs, compiland_user)

    thunks = [{"name": t.get("name"), "rva": t.get("relativeVirtualAddress"), "length": t.get("length"),
               "thunk_ordinal": t.get("thunkOrdinal"), "target_rva": t.get("targetRelativeVirtualAddress"),
               "undecorated_name": t.get("undecoratedName")} for t in raw["thunks"]]
    thunk_by_rva = {t["rva"]: t for t in thunks if t["rva"] is not None}
    public_only = []
    pstats = collections.Counter()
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
                                "function_ids": [f["function_id"] for f in by_rva[rva]]})
        elif rva in thunk_by_rva:
            pstats["  at a thunk record"] += 1
        else:
            pstats["  no function or thunk record at that address"] += 1
            public_only.append({"name": p["name"], "undecorated_name": p.get("undecoratedName"), "rva": rva,
                                "length": p.get("length"), "relation": "no_function_record", "function_ids": []})
    vtables, vstats = build_vtables(raw, pe, by_rva, pub_by_rva, thunk_by_rva)
    classes, cstats = build_classes(raw)
    typedesc = {}
    for p in raw["publics"]:
        if p.get("name", "").startswith("??_R0"):
            m = TYPEDESC_NAME.match(p.get("undecoratedName") or "")
            # ??_R0 + <type name without the leading '.'> + @8
            typedesc["." + p["name"][5:-2]] = {"class_name": m.group("cls") if m else None, "rva": p.get("relativeVirtualAddress"),
                                               "symbol": p["name"]}

    # ---- control totals
    walk_ids = sorted(f["pdb"]["sym_index_id"] for f in functions)
    rsds = pe.rsds()
    pdb_guid = (raw["pdb"].get("guid") or "").upper()
    src_hash = {f["path_rel"].lower(): f["sha256"] for f in receipt["source"]["files"]}
    src_check = collections.Counter()
    src_check["line-record file ids"] = len(raw["linefiles"])
    src_check["line-record file ids that are also ids of the SourceFiles table"] = len(set(raw["linefiles"]) & set(raw["srcfiles"]))
    for s in raw["linefiles"].values():
        fn = (s.get("fileName") or "").lower()
        if any(fn.startswith(d) for d in project_dirs):
            want = src_hash.get(os.path.basename(fn))
            src_check["project source files named by line records"] += 1
            src_check["  checksum type %s" % s.get("checksumType")] += 1
            src_check["  checksum equals the receipt's sha256" if want and s.get("checksum") == want
                      else "  checksum differs from the receipt's sha256"] += 1
    sec_stream = raw["streams"].get("SECTIONHEADERS", {}).get("items_hex", [])
    sec_pdb = []
    for h in sec_stream:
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
                             "flags": sorted(d.get("t", [])), "env": c["env"]})
    proj_fn = [f for f in functions if f["pdb"]["compiland_is_project_object"]]
    report = {
        "package_name": PACKAGE_NAME, "oracle_version": ORACLE_VERSION, "schema_version": SCHEMA_VERSION, "profile_id": PROFILE_ID,
        "binary_path": str(exe), "binary_sha256": sha256_file(exe),
        "pdb_path": str(truth / (program + ".pdb")), "pdb_sha256": receipt["artifacts"]["pdb"]["sha256"],
        "job": receipt["job"],
        "verdict": "ACCEPT" if functions and rsds and rsds[0]["guid"] == pdb_guid and rsds[0]["age"] == raw["pdb"].get("age") else "REJECT",
        "reasons": [] if functions and rsds and rsds[0]["guid"] == pdb_guid else ["PDB_DOES_NOT_MATCH_EXECUTABLE" if functions else "NO_FUNCTION_RECORDS"],
        "function_counts": {"total": len(functions), "accept": verdicts["ACCEPT"], "warn": verdicts["WARN"], "reject": verdicts["REJECT"]},
        "controls": {
            "pdb_guid": pdb_guid, "pdb_age": raw["pdb"].get("age"), "exe_rsds": rsds,
            "pdb_matches_exe_rsds": bool(rsds) and rsds[0]["guid"] == pdb_guid and rsds[0]["age"] == raw["pdb"].get("age"),
            "image_base": hx(pe.image_base), "entry_rva": hx(pe.entry_rva),
            "function_records_by_compiland_walk": len(functions),
            "function_records_by_global_enumeration": len(raw["global_function_ids"]),
            "both_enumerations_return_the_same_ids": walk_ids == sorted(raw["global_function_ids"]),
            "function_records_nested_in_a_function": raw["nested_function_records"],
            "function_records_from_project_objects": len(proj_fn),
            "distinct_function_start_addresses": len(by_rva),
            "function_records_without_range": sum(1 for f in functions if not f["ranges"]),
            "folded_groups": len(groups), "function_records_in_folded_groups": sum(len(g) for g in groups),
            "folded_groups_project": sum(1 for g in groups if any(f["pdb"]["compiland_is_project_object"] for f in g)),
            "funclet_records_by_name_convention": sum(1 for f in functions if f["pdb"]["funclet_of"]),
            "thunk_records": len(thunks), "thunk_records_by_global_enumeration": len(raw["global_thunk_ids"]),
            "function_stats": dict(sorted(fstats.items())),
            "public_symbol_stats": dict(pstats),
            "function_flags": dict(sorted(flags_count.items())),
            "reasons": dict(sorted(reasons.items())),
            "symbol_tags_seen_under_compilands": {SYMTAG.get(k, "tag%d" % k): v for k, v in sorted(raw["tag_hist"].items())},
            "locals_and_parameters_not_written": raw["end"].get("locals_and_parameters_not_written"),
            "callee_edges": raw["callee_edges"], "functions_with_callee_records": raw["functions_with_callees"],
            "pdb_tables": raw["tables"], "pdb_debug_streams": {k: v["count"] for k, v in raw["streams"].items()},
            "frame_data_rows": raw["framedata"],
            "source_checksums": dict(src_check),
            "section_headers_in_pdb_equal_exe": sec_pdb == sec_exe, "sections": len(sec_exe),
            "vtables": dict(sorted(vstats.items())), "classes": dict(sorted(cstats.items())),
            "type_descriptor_symbols": len(typedesc),
            "compilands": len(raw["compilands"]), "project_compilands": sum(compiland_user.values()),
        },
    }
    head = {"package_name": PACKAGE_NAME, "oracle_version": ORACLE_VERSION, "schema_version": SCHEMA_VERSION,
            "profile_id": PROFILE_ID, "binary_path": str(exe), "binary_sha256": report["binary_sha256"],
            "address_space": "rva", "image_base": hx(pe.image_base),
            "range_end_convention": "exclusive: high = rva + length of the PDB function record"}
    (truth / "oracle_functions.json").write_text(json.dumps({**head, "functions": functions, "fold_groups": fold_groups(by_rva),
                                                             "thunks": thunks, "public_only_code_symbols": public_only}, indent=1),
                                                 encoding="utf-8")
    (truth / "oracle_vtables.json").write_text(json.dumps({**head, "vtables": vtables, "type_descriptors": typedesc}, indent=1), encoding="utf-8")
    (truth / "oracle_classes.json").write_text(json.dumps({**head, "classes": classes}, indent=1), encoding="utf-8")
    (truth / "oracle_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (truth / "oracle_publics.json").write_text(json.dumps(
        [{"name": p.get("name"), "rva": p.get("relativeVirtualAddress"), "length": p.get("length"),
          "function": "function" in p.get("t", []), "code": "code" in p.get("t", []),
          "undecorated_name": p.get("undecoratedName")} for p in raw["publics"]], indent=0), encoding="utf-8")
    contribs = [{"rva": c.get("relativeVirtualAddress"), "length": c.get("length"), "section": c.get("addressSection"),
                 "compiland": c.get("compiland"), "flags": c.get("t", [])} for c in raw["contribs"]]
    (truth / "pdb_tables.json").write_text(json.dumps({"section_contributions": contribs, "sections_in_pdb": sec_pdb,
                                                       "compilands": comp_details, "segments": raw["segments"],
                                                       "exports": raw["exports"]}, indent=1), encoding="utf-8")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cell_dir")
    ap.add_argument("--programs-dir", default=str(HERE.parents[1] / "targets" / "source" / "cpp"))
    args = ap.parse_args(argv)
    rep = process_cell(args.cell_dir, args.programs_dir)
    print(json.dumps({"verdict": rep["verdict"], "function_counts": rep["function_counts"], "controls": rep["controls"]}, indent=1))
    return 0 if rep["verdict"] == "ACCEPT" else 1


if __name__ == "__main__":
    sys.exit(main())
