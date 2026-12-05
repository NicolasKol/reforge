"""
claims_pilot.py - baseline claims (virtual-slot names, function starts) for one analyst executable.

    python claims_pilot.py <analyst exe> <out dir>
Reads:  the executable only.
Writes: <out>/claims.jsonl        the claims (the same records the matcher's front end writes per cell)
        <out>/claims_meta.json   tool identity, the tool's statistics
        <out>/resemblance.json   counts of this executable: functions located, RTTI classes, vtables, slots

The routes are funcmatch_msvc.front.baseline.run_tool (function location from the exception directory and
the code it does not list, then the virtual-slot naming rule).  Only the paths are new.
"""
from __future__ import annotations

import collections
import contextlib
import io
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from funcmatch_msvc.front import baseline as claims_vslot  # noqa: E402  (unchanged)

TOOLBOX = claims_vslot.DEFAULT_CD_TOOLBOX


def run(exe, outdir):
    exe, outdir = Path(exe), Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    sha = claims_vslot.sha256_file(exe)
    t = claims_vslot.run_tool(exe, TOOLBOX)
    classes = t["rtti"]["classes"]
    by_name = collections.defaultdict(list)
    for c in classes:
        by_name[c["name"]].append(c["mangled"])
    claims = []
    # ---- exactly as claims_vslot.process_cell writes them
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
    with open(outdir / "claims.jsonl", "w", encoding="utf-8") as f:
        for c in claims:
            f.write(json.dumps(c) + "\n")
    meta = {"binary_sha256": sha, "binary": str(exe), "job": {"analyst_copy": exe.parent.name},
            "method": "cd-toolbox addrlib: extract_rtti + name_vslots, driven by claims_vslot.run_tool (build_doc steps 1-4)",
            "tool": claims_vslot.tool_identity(TOOLBOX), "tool_log": t["logs"], "tool_stats": t["stats"],
            "vslot_stats": t["vstats"], "vslot_stubs_held_back": {k: {"functions": v[0], "slots": v[1]} for k, v in t["stubs"].items()},
            "rtti": {k: t["rtti"].get(k) for k in ("class_count", "classes_with_vtable", "locators", "vtable_count", "rejected_type_descriptors")},
            "rtti_vtables": [{"class": c["name"], "class_rtti_name": c["mangled"], "bases": c["bases"],
                              "vtables": [{"rva": int(v["rva"], 16), "offset": v["offset"], "methods": v["methods"]} for v in c["vtables"]]}
                             for c in classes],
            "claims": dict(collections.Counter("%s/%s" % (c["kind"], c["route"]) for c in claims))}
    (outdir / "claims_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    # ---- statistics of this executable alone (the tool's own counts)
    res = {}
    slot_targets = [m for c in classes for v in c["vtables"] for m in v.get("method_rvas", [])]
    res.update({
        "functions_located": len(t["primaries"]) + len(t["gap_funcs"]),
        "functions_located_from_exception_directory": len(t["primaries"]),
        "functions_located_by_gap_walk": len(t["gap_funcs"]),
        "gap_functions_by_kind": t["stats"]["gap_functions_by_kind"],
        "rtti_type_descriptors": t["rtti"].get("class_count"),
        "rtti_classes_with_vtable": t["rtti"].get("classes_with_vtable"),
        "vtables": t["rtti"].get("vtable_count"),
        "vtable_slots_raw": len(slot_targets),
        "vtable_distinct_functions_raw": len(set(slot_targets)),
        # name_vslots' own counts (vtables cut where code addresses a slot as a second vtable start);
        "vtable_slots": t["vstats"].get("slots"),
        "vtable_distinct_functions": t["vstats"].get("distinct slot functions"),
        "vslot_stubs_held_back": meta["vslot_stubs_held_back"],
        "vslot_names": len(t["vnames"]),
    })
    fill = collections.Counter(collections.Counter(slot_targets).values())
    res["functions_by_number_of_slots_filled"] = {k: fill[k] for k in sorted(fill)}
    (outdir / "resemblance.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return meta, res


if __name__ == "__main__":
    m, r = run(sys.argv[1], sys.argv[2])
    print(json.dumps(m["claims"]), json.dumps({k: v for k, v in r.items() if k != "functions_by_number_of_slots_filled"}))
