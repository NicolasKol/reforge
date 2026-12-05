"""
baseline.py - the front end of the matcher on a PDB-less executable: function bounds, RTTI classes and
virtual-slot names, written as neutral claims.

Who calls it: extract.py (run_tool), the lab harnesses (process_cell per build cell), or a person:
    python -m funcmatch_msvc.front.baseline <cell dir>
Reads:  <cell>/analyst/<program>.exe  (the executable alone; never the PDB, the map or the oracle)
Writes: <cell>/claims/claims.jsonl      one claim per line
        <cell>/claims/claims_meta.json  tool provenance, the tool's own log lines and statistics

The PE reading is in pe_image.py and pe_funcs.py next to this file (copied verbatim from the author's
cd-toolbox addrlib, see their headers).  run_tool calls those functions in this order:
    pe_image.Image, pe_image.extract_rtti                   RTTI classes, vtables, method pointers
    pe_funcs.exception_rows, chain_parents, decode_chunk,   function bounds from the exception
    walk_gap, read_exports, read_imports, head,             directory and the code it does not list
    classify_body
    pe_funcs.name_vslots                                    the virtual-slot naming rule itself
Only the glue between those calls is written here (marked GLUE).

A claim is data, not a result:
    {"binary_sha256", "kind", "address" (RVA), "value", "route", "attrs"}
kind "function_name": value is the tool's name, e.g. "lab::Sprite::vslot_2@0x10"
kind "function_start": value is null; attrs.extent_end is where the tool says the piece ends
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CD_TOOLBOX = None      # the front end is part of this package; the name is kept for callers of the frozen interface
PORTED_FROM = {"repository": "cd-toolbox addrlib (ported into funcmatch_msvc.front)",
               "git_head": "701b6be121ff568b8eebb3e696c2e849be628bfe",
               "cdaddr_sha256": "4ba001016b4f031327e69dbd8ca5925d0831b9c0cc2ada213b8135b0d3acf016",
               "cdfunc_sha256": "bf297b24286b1dee49e3123adcf792b75395aab34ba57112bc2ffb1840ada877"}


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_tool(toolbox=None):
    """The two front-end modules, under the names run_tool uses for them."""
    from funcmatch_msvc.front import pe_image as cdaddr
    from funcmatch_msvc.front import pe_funcs as cdfunc
    return cdaddr, cdfunc


def tool_identity(toolbox=None):
    """Where the front end came from (the files it was copied from) and the copies in use."""
    return dict(PORTED_FROM, pe_image_sha256=sha256_file(HERE / "pe_image.py"), pe_funcs_sha256=sha256_file(HERE / "pe_funcs.py"))


def run_tool(exe, toolbox):
    import numpy as np
    cdaddr, cdfunc = load_tool(toolbox)
    logs = []
    log = logs.append
    img = cdaddr.Image(str(exe))
    md = cdfunc.new_md()
    base = img.base
    # ---- GLUE: build_doc's section-role helpers
    roles = [(s["rva"], s["rva"] + max(s["vsize"], s["rawsize"]), s["role"], s["flags"]) for s in img.sections]

    def kind_of(rva):
        for lo, hi, role, _ in roles:
            if lo <= rva < hi:
                return role.rstrip("0123456789") if role else None
        return None

    def is_protector(rva):
        return kind_of(rva) == "protector"
    code_secs = [s for s in img.sections if s["role"] and s["role"].rstrip("0123456789") == "code"]
    exec_lo = min(s["rva"] for s in img.sections if s["flags"] & cdaddr.EXEC)
    exec_hi = max(s["rva"] + s["rawsize"] for s in img.sections if s["flags"] & cdaddr.EXEC)
    # ---- step 1: function bounds from the exception directory
    rows = cdfunc.exception_rows(img).tolist()
    parent, unresolved = cdfunc.chain_parents(rows, img.read)
    refs, calls, jmps, tables = [], [], [], []
    short = 0
    for i, (b, e, u) in enumerate(rows):
        pos, first, tab = cdfunc.decode_chunk(md, img, b, e, refs, calls, jmps, tables, exec_lo, exec_hi)
        if pos != e:
            short += 1
    primaries = [rows[i] for i in range(len(rows)) if parent[i] == i]
    # ---- GLUE: drop what was decoded from jump-table bytes
    row_b = np.array([r[0] for r in rows], dtype=np.int64)
    row_e = np.array([r[1] for r in rows], dtype=np.int64)
    data_ranges = []
    import struct
    for t in sorted(set(tables)):
        i = int(np.searchsorted(row_b, t, side="right")) - 1
        if i >= 0 and row_b[i] < t < row_e[i]:
            v = img.read(t, 4)
            if v and exec_lo <= struct.unpack("<I", v)[0] < exec_hi:
                data_ranges.append((t, int(row_e[i])))

    def drop_data(lst):
        if not data_ranges or not lst:
            return lst
        a = np.array(lst, dtype=np.int64)
        lo = np.array([d[0] for d in data_ranges])
        hi = np.array([d[1] for d in data_ranges])
        j = np.searchsorted(lo, a[:, 0], side="right") - 1
        bad = (j >= 0) & (a[:, 0] < hi[np.clip(j, 0, None)])
        return [tuple(x) for x in a[~bad].tolist()]
    refs, calls, jmps = drop_data(refs), drop_data(calls), drop_data(jmps)
    # ---- step 2: entry points known from references, then the code the exception directory does not list
    known = set(t for _, t in calls) | set(t for _, t in jmps) | set(t for _, t, k in refs if k == 0)
    lo_hi = [(base + s["rva"], base + s["rva"] + s["rawsize"]) for s in code_secs]
    for s in img.sections:
        if s["flags"] & cdaddr.EXEC or s["rawsize"] < 8:
            continue
        q = np.frombuffer(img.raw(s), dtype="<u8", count=s["rawsize"] // 8)
        for lo, hi in lo_hi:
            known.update((q[(q >= lo) & (q < hi)] - base).astype(np.int64).tolist())
    exports = cdfunc.read_exports(img)
    known.update(r for _, r in exports)
    gap_funcs, junk = [], 0
    for s in code_secs:
        lo, hi = s["rva"], s["rva"] + s["rawsize"]
        inside = [(b, e) for b, e, u in rows if lo <= b < hi]
        ksorted = sorted(k for k in known if lo <= k < hi)
        edges = [lo] + [x for b, e in inside for x in (b, e)] + [hi]
        for gs, ge in zip(edges[0::2], edges[1::2]):
            if ge > gs:
                fs, j = cdfunc.walk_gap(md, img, gs, ge, ksorted, is_protector, refs, calls, jmps)
                gap_funcs.extend(fs)
                junk += j
    # ---- GLUE: step 3, only what the virtual-slot route needs (lea targets, minus unreferenced pieces)
    chunks = sorted([(b, e, rows[parent[i]][0]) for i, (b, e, u) in enumerate(rows)] + [(s, e, s) for s, e, _, _ in gap_funcs])
    cb = np.array([c[0] for c in chunks], dtype=np.int64)
    ce = np.array([c[1] for c in chunks], dtype=np.int64)
    co = np.array([c[2] for c in chunks], dtype=np.int64)
    R = np.array(refs, dtype=np.int64).reshape(-1, 3)
    if len(R) and len(cb):
        i = np.searchsorted(cb, R[:, 0], side="right") - 1
        ok = (i >= 0) & (R[:, 0] < ce[np.clip(i, 0, None)])
        R_own = np.where(ok, co[np.clip(i, 0, None)], -1)
        cleanup = np.array(sorted(s for s, _, k, _ in gap_funcs if s not in known), dtype=np.int64)
        R = R[~np.isin(R_own, cleanup)]
    # ---- step 4: route vslot
    imports = cdfunc.read_imports(img)
    bodies = {}

    def body_of(rva):
        if rva not in bodies:
            ins = cdfunc.head(md, img, rva)
            kind, target = cdfunc.classify_body(ins, base, is_protector)
            if kind == "import":
                m = cdfunc.RIP.search(ins[0][1])
                d = int(m.group(2), 0)
                slot = rva + 6 + (d if m.group(1) == "+" else -d)
                if "purecall" in imports.get(slot, ""):
                    kind = "purecall"
            bodies[rva] = (kind, target)
        return bodies[rva]
    rtti = cdaddr.extract_rtti(img, log, with_methods=True)
    rodata_leas = set(R[(R[:, 2] == 0), 1].tolist()) if len(R) else set()
    vnames, stubs, vstats = cdfunc.name_vslots(rtti["classes"], body_of, rodata_leas)
    return {"img": img, "rows": rows, "parent": parent, "primaries": primaries, "gap_funcs": gap_funcs, "known": known,
            "rtti": rtti, "vnames": vnames, "stubs": stubs, "vstats": vstats, "logs": logs,
            "stats": {"exception_rows": len(rows), "primaries": len(primaries), "unresolved_unwind_chains": unresolved,
                      "ranges_not_decoded_to_their_end": short, "jump_tables": len(data_ranges),
                      "gap_functions": len(gap_funcs), "gap_functions_by_kind": dict(collections.Counter(k for _, _, k, _ in gap_funcs)),
                      "gap_functions_referenced": sum(1 for s, _, _, _ in gap_funcs if s in known),
                      "junk_bytes_skipped": junk, "imports": len(imports), "exports": len(exports)}}


def process_cell(cdir, toolbox=DEFAULT_CD_TOOLBOX):
    cdir = Path(cdir)
    receipt = json.loads((cdir / "build_receipt.json").read_text(encoding="utf-8"))
    program = receipt["job"]["program"]
    exe = cdir / "analyst" / (program + ".exe")
    sha = sha256_file(exe)
    t = run_tool(exe, toolbox)
    classes = t["rtti"]["classes"]
    by_name = collections.defaultdict(list)
    for c in classes:
        by_name[c["name"]].append(c["mangled"])
    claims = []
    for name, e in sorted(t["vnames"].items(), key=lambda kv: (kv[1]["rva"], kv[0])):
        cls, _, rest = name.rpartition("::vslot_")
        slot, _, off = rest.partition("@0x")
        mangled = by_name.get(cls, [])
        claims.append({"binary_sha256": sha, "kind": "function_name", "address": int(e["rva"]), "value": name, "route": "vslot",
                       "attrs": {"class": cls, "class_rtti_name": mangled[0] if len(mangled) == 1 else None,
                                 "class_rtti_names_seen": len(mangled), "slot": int(slot), "subobject_offset": int(off, 16) if off else 0,
                                 "inherited_by": e.get("inh"), "vtable_slots": e.get("slots"),
                                 "shared_by_unrelated_classes": e.get("fold"), "named_after_common_ancestor_of": e.get("anc")}})
    for b, e, u in t["primaries"]:
        claims.append({"binary_sha256": sha, "kind": "function_start", "address": int(b), "value": None, "route": "pdata",
                       "attrs": {"extent_end": int(e)}})
    for s, e, kind, target in t["gap_funcs"]:
        claims.append({"binary_sha256": sha, "kind": "function_start", "address": int(s), "value": None, "route": "gap:" + kind,
                       "attrs": {"extent_end": int(e), "referenced": s in t["known"],
                                 "thunk_target": int(target) if target is not None else None}})
    out = cdir / "claims"
    out.mkdir(exist_ok=True)
    with open(out / "claims.jsonl", "w", encoding="utf-8") as f:
        for c in claims:
            f.write(json.dumps(c) + "\n")
    meta = {"binary_sha256": sha, "binary": str(exe), "job": receipt["job"],
            "method": "cd-toolbox addrlib: extract_rtti + name_vslots, driven by claims_vslot.py (build_doc steps 1-4)",
            "tool": tool_identity(toolbox), "tool_log": t["logs"], "tool_stats": t["stats"],
            "vslot_stats": t["vstats"], "vslot_stubs_held_back": {k: {"functions": v[0], "slots": v[1]} for k, v in t["stubs"].items()},
            "rtti": {k: t["rtti"].get(k) for k in ("class_count", "classes_with_vtable", "locators", "vtable_count", "rejected_type_descriptors")},
            "rtti_vtables": [{"class": c["name"], "class_rtti_name": c["mangled"], "bases": c["bases"],
                              "vtables": [{"rva": int(v["rva"], 16), "offset": v["offset"], "methods": v["methods"]} for v in c["vtables"]]}
                             for c in classes],
            "claims": dict(collections.Counter("%s/%s" % (c["kind"], c["route"]) for c in claims))}
    (out / "claims_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return len(claims)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cell_dir")
    args = ap.parse_args(argv)
    n = process_cell(args.cell_dir)
    meta = json.loads((Path(args.cell_dir) / "claims" / "claims_meta.json").read_text(encoding="utf-8"))
    print("%d claims: %s" % (n, meta["claims"]))
    print("\n".join(meta["tool_log"]))
    print("vslot:", meta["vslot_stats"], meta["vslot_stubs_held_back"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
