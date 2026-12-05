"""
grade_claims.py - grade the claims of a method against the PDB oracle.

Who calls it: run_slice.py (stage "grade") per build cell and summarize.py (function summarize), or a
person:  python grade_claims.py <cell dir>
Reads:  <cell>/claims/claims.jsonl, claims_meta.json   (the method's output)
        <cell>/truth/oracle_functions.json, oracle_vtables.json, oracle_classes.json  (the oracle)
Writes: <cell>/claims/grades.json   every claim with the checks it passed and the grade those give

A grade is a function of recorded checks and nothing else (grade_name_claim, grade_start_claim).
What "right" means for a name of the form  Class::vslot_N :
  * the address is where the oracle has function record(s);
  * at least one function record at that address is a member function of Class;
  * some vftable of Class has that address in slot N.
When identical-code folding put several source functions at the address, the oracle carries all of
them and the claim is graded against all of them: RIGHT_FOLDED means the name is true for one of k
functions that share the address, and k is recorded.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import json
import sys
from pathlib import Path

NAME_GRADES = ("RIGHT_UNIQUE", "RIGHT_FOLDED", "RIGHT_THUNK", "OWNER_IS_DERIVED_CLASS", "OWNER_IS_BASE_CLASS",
               "WRONG_SLOT", "WRONG_OWNER", "WRONG_NOT_A_FUNCTION_START", "UNGRADABLE_CLASS_NOT_IN_ORACLE",
               "UNGRADABLE_NO_FUNCTION_RECORD")
START_GRADES = ("RIGHT_FUNCTION_START", "RIGHT_THUNK_START", "RIGHT_PUBLIC_CODE_SYMBOL", "WRONG_INSIDE_A_FUNCTION",
                "UNGRADABLE_NOTHING_IN_ORACLE")


def grade_name_claim(ch):
    """ch: the checks dict of one function_name claim.  Returns the grade."""
    if not ch["class_in_oracle"]:
        return "UNGRADABLE_CLASS_NOT_IN_ORACLE"
    ent = ch["oracle_entity_at_address"]
    if ent in ("none", "inside_function"):
        return "WRONG_NOT_A_FUNCTION_START"
    if ent == "thunk":
        return "RIGHT_THUNK" if ch["thunk_names_claimed_class"] else "WRONG_OWNER"
    if ent == "public_code":
        return "UNGRADABLE_NO_FUNCTION_RECORD"
    if ch["records_owned_by_claimed_class"] == 0:
        if ch["records_owned_by_a_derived_class"]:
            return "OWNER_IS_DERIVED_CLASS"
        if ch["records_owned_by_a_base_class"]:
            return "OWNER_IS_BASE_CLASS"
        return "WRONG_OWNER"
    if not ch["claimed_slot_of_class_points_here"]:
        return "WRONG_SLOT"
    return "RIGHT_UNIQUE" if ch["function_records_at_address"] == 1 else "RIGHT_FOLDED"


def grade_start_claim(ch):
    return {"function_start": "RIGHT_FUNCTION_START", "thunk": "RIGHT_THUNK_START", "public_code": "RIGHT_PUBLIC_CODE_SYMBOL",
            "inside_function": "WRONG_INSIDE_A_FUNCTION", "none": "UNGRADABLE_NOTHING_IN_ORACLE"}[ch["oracle_entity_at_address"]]


def process_cell(cdir):
    cdir = Path(cdir)
    truth = cdir / "truth"
    oracle = json.loads((truth / "oracle_functions.json").read_text(encoding="utf-8"))
    vt = json.loads((truth / "oracle_vtables.json").read_text(encoding="utf-8"))
    cl = json.loads((truth / "oracle_classes.json").read_text(encoding="utf-8"))
    meta = json.loads((cdir / "claims" / "claims_meta.json").read_text(encoding="utf-8"))
    claims = [json.loads(x) for x in (cdir / "claims" / "claims.jsonl").read_text(encoding="utf-8").splitlines() if x]
    if any(c["binary_sha256"] != oracle["binary_sha256"] for c in claims):
        raise ValueError("%s: claims are for another binary than the oracle" % cdir)

    funcs = [f for f in oracle["functions"] if f["ranges"]]
    by_rva = collections.defaultdict(list)
    for f in funcs:
        by_rva[f["pdb"]["rva"]].append(f)
    ranges = sorted({(f["pdb"]["rva"], f["pdb"]["rva"] + f["pdb"]["length"]) for f in funcs})
    starts = [r[0] for r in ranges]
    thunks = {t["rva"]: t for t in oracle["thunks"] if t["rva"] is not None}
    pubonly = {s["rva"] for s in oracle["public_only_code_symbols"] if s["relation"] == "no_function_record"}
    typedesc = vt["type_descriptors"]
    # class hierarchy from the PDB's base-class records (transitive)
    direct = collections.defaultdict(set)
    for c in cl["classes"]:
        for b in c["bases"]:
            direct[c["name"]].add(b["name"])
    def ancestors(name, seen=None):
        seen = set() if seen is None else seen
        for b in direct.get(name, ()):
            if b not in seen:
                seen.add(b)
                ancestors(b, seen)
        return seen
    anc = {name: ancestors(name) for name in list(direct)}
    slots_of = collections.defaultdict(set)         # (class, slot index) -> {target rva}
    slot_targets = set()
    for t in vt["vtables"]:
        for s in t["slots"]:
            slots_of[(t["class_name"], s["index"])].add(s["target_rva"])
            slot_targets.add(s["target_rva"])

    def entity(rva):
        if rva in by_rva:
            return "function_start"
        if rva in thunks:
            return "thunk"
        if rva in pubonly:
            return "public_code"
        i = bisect.bisect_right(starts, rva) - 1
        if i >= 0 and ranges[i][0] <= rva < ranges[i][1]:
            return "inside_function"
        return "none"

    graded = []
    name_counts, start_counts = collections.Counter(), collections.Counter()
    claimed_classes_at = collections.defaultdict(set)
    start_claimed = {}
    extent = collections.Counter()
    for c in claims:
        a = c["address"]
        ent = entity(a)
        if c["kind"] == "function_name":
            at = c["attrs"]
            td = typedesc.get(at["class_rtti_name"] or "")
            cls = td["class_name"] if td else None
            recs = by_rva.get(a, [])
            owners = [r["pdb"]["class_name"] for r in recs]
            ch = {"class_in_oracle": cls is not None, "claimed_class_in_oracle_spelling": cls,
                  "oracle_entity_at_address": "function" if ent == "function_start" else ent,
                  "function_records_at_address": len(recs),
                  "records_owned_by_claimed_class": sum(1 for o in owners if o == cls),
                  "records_owned_by_a_derived_class": sum(1 for o in owners if o and cls in anc.get(o, ())),
                  "records_owned_by_a_base_class": sum(1 for o in owners if o and o in anc.get(cls, ())),
                  "records_from_project_objects": sum(1 for r in recs if r["pdb"]["compiland_is_project_object"]),
                  "distinct_owner_classes_at_address": len({o for o in owners if o}),
                  "claimed_slot_of_class_points_here": a in slots_of.get((cls, at["slot"]), ()),
                  "thunk_names_claimed_class": bool(ent == "thunk" and cls and (cls + "::") in (thunks[a]["name"] or ""))}
            grade = grade_name_claim(ch)
            name_counts[grade] += 1
            if cls:
                claimed_classes_at[a].add(cls)
            graded.append({"kind": c["kind"], "route": c["route"], "address": a, "value": c["value"], "checks": ch, "grade": grade,
                           "oracle_names_at_address": [r["name"] for r in recs][:8],
                           "named_after_common_ancestor": bool(at.get("named_after_common_ancestor_of"))})
        elif c["kind"] == "function_start":
            ch = {"oracle_entity_at_address": ent}
            grade = grade_start_claim(ch)
            start_counts[(c["route"].split(":")[0], grade)] += 1
            start_counts[(c["route"], grade)] += 1 if ":" in c["route"] else 0
            start_claimed.setdefault(a, c["route"])
            if c["route"] == "pdata" and ent == "function_start":
                ends = {r["pdb"]["rva"] + r["pdb"]["length"] for r in by_rva[a]}
                e = c["attrs"]["extent_end"]
                extent["claimed end equals the oracle's end" if e in ends else
                       ("claimed end is before the oracle's end" if e < min(ends) else "claimed end is after the oracle's end")] += 1
            graded.append({"kind": c["kind"], "route": c["route"], "address": a, "checks": ch, "grade": grade})

    # ---- the other direction: what share of the oracle the method reached
    cov = collections.Counter()
    for f in funcs:
        a = f["pdb"]["rva"]
        if a not in slot_targets:
            continue
        who = "project" if f["pdb"]["compiland_is_project_object"] else "library"
        cov["%s: function records behind a vftable slot" % who] += 1
        cls = f["pdb"]["class_name"]
        if cls in claimed_classes_at.get(a, ()):
            cov["%s:   named after their own class" % who] += 1
        elif a in claimed_classes_at:
            cov["%s:   their address is named, after another class only" % who] += 1
        else:
            cov["%s:   no name at their address" % who] += 1
    for a in slot_targets:
        recs = by_rva.get(a, [])
        if not recs:
            continue
        who = "project" if any(r["pdb"]["compiland_is_project_object"] for r in recs) else "library"
        cov["%s: distinct addresses behind a vftable slot" % who] += 1
        if a in claimed_classes_at:
            cov["%s:   address has a name" % who] += 1
            if len(recs) > 1:
                cov["%s:   address has a name and holds several function records" % who] += 1
        elif len(recs) > 1:
            cov["%s:   address has no name and holds several function records" % who] += 1
    startcov = collections.Counter()
    for lo, hi in ranges:
        recs = by_rva[lo]
        who = "project" if any(r["pdb"]["compiland_is_project_object"] for r in recs) else "library"
        startcov["%s: distinct function start addresses" % who] += 1
        route = start_claimed.get(lo)
        startcov["%s:   %s" % (who, "found from the exception directory" if route == "pdata" else
                               "found by the gap walk" if route else "not found")] += 1
    for a in thunks:
        startcov["thunk records"] += 1
        startcov["  thunk record " + ("found" if a in start_claimed else "not found")] += 1
    out = {"binary_sha256": oracle["binary_sha256"], "job": meta["job"], "method": meta["method"], "tool": meta["tool"],
           "name_grades": {g: name_counts.get(g, 0) for g in NAME_GRADES},
           "name_claims": sum(name_counts.values()),
           "name_claims_folded_detail": dict(collections.Counter(
               "%s at an address with %s function records" % (g["grade"], "1" if g["checks"]["function_records_at_address"] == 1 else
                                                              "2-3" if g["checks"]["function_records_at_address"] <= 3 else "4 or more")
               for g in graded if g["kind"] == "function_name" and g["checks"]["function_records_at_address"])),
           "name_coverage": dict(sorted(cov.items())),
           "start_grades": {"%s -> %s" % k: v for k, v in sorted(start_counts.items()) if v},
           "start_extent_pdata": dict(extent),
           "start_coverage": dict(sorted(startcov.items())),
           "held_back_by_the_tool": meta["vslot_stubs_held_back"], "vslot_stats": meta["vslot_stats"],
           "tool_stats": meta["tool_stats"], "rtti": meta["rtti"],
           "oracle_vftable_symbols": len(vt["vtables"]), "oracle_vftable_slots": sum(t["n_slots"] for t in vt["vtables"]),
           "claims": graded}
    # control: do the method's vtables and the oracle's vftable symbols agree on where tables are and how long?
    ov = {t["rva"]: t["n_slots"] for t in vt["vtables"]}
    mv = {v["rva"]: v["methods"] for c in meta["rtti_vtables"] for v in c["vtables"]}
    out["vtable_agreement"] = {"oracle vftable symbols": len(ov), "method vtables": len(mv),
                               "at the same address": len(set(ov) & set(mv)),
                               "same address and same slot count": sum(1 for a in set(ov) & set(mv) if ov[a] == mv[a]),
                               "same address, method reads more slots": sum(1 for a in set(ov) & set(mv) if mv[a] > ov[a]),
                               "same address, method reads fewer slots": sum(1 for a in set(ov) & set(mv) if mv[a] < ov[a]),
                               "only in the oracle": len(set(ov) - set(mv)), "only in the method": len(set(mv) - set(ov))}
    (cdir / "claims" / "grades.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out["name_grades"]


# --------------------------------------------------------------------------- tables over all cells
def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(out)


def summarize(out_root, index):
    cells = [c["cell"] for c in index["cells"]]
    primary = next((c["cell"] for c in index["cells"] if c.get("primary")), None)
    per = {c: {"n": 0, "names": collections.Counter(), "cov": collections.Counter(), "held": collections.Counter(),
               "start": collections.Counter(), "startcov": collections.Counter(), "vt": collections.Counter(),
               "extent": collections.Counter(), "fold": collections.Counter(), "claims": 0} for c in cells}
    per_prog = collections.defaultdict(lambda: collections.Counter())
    examples = collections.defaultdict(list)
    n = 0
    for b in index["builds"]:
        p = Path(out_root) / b["dir"] / "claims" / "grades.json"
        if not p.is_file():
            continue
        g = json.loads(p.read_text(encoding="utf-8"))
        n += 1
        d = per[b["cell"]]
        d["n"] += 1
        d["claims"] += g["name_claims"]
        d["names"].update(g["name_grades"])
        d["cov"].update(g["name_coverage"])
        d["start"].update(g["start_grades"])
        d["startcov"].update(g["start_coverage"])
        d["vt"].update(g["vtable_agreement"])
        d["extent"].update(g["start_extent_pdata"])
        d["fold"].update(g["name_claims_folded_detail"])
        for k, v in g["held_back_by_the_tool"].items():
            d["held"][k + ": functions"] += v["functions"]
            d["held"][k + ": slots"] += v["slots"]
        if b["cell"] == primary:
            per_prog[b["program"]].update(g["name_grades"])
            per_prog[b["program"]]["claims"] += g["name_claims"]
        for c in g["claims"]:
            if c["kind"] == "function_name" and not c["grade"].startswith("RIGHT") and len(examples[c["grade"]]) < 6:
                examples[c["grade"]].append({"cell": b["dir"], "address": c["address"], "claim": c["value"],
                                             "oracle_names": c["oracle_names_at_address"][:4],
                                             "records_at_address": c["checks"]["function_records_at_address"]})
    if not n:
        return None
    short = {"RIGHT_UNIQUE": "right, unique", "RIGHT_FOLDED": "right, folded", "RIGHT_THUNK": "right, thunk",
             "OWNER_IS_DERIVED_CLASS": "owner is a derived class", "OWNER_IS_BASE_CLASS": "owner is a base class",
             "WRONG_SLOT": "wrong slot", "WRONG_OWNER": "wrong owner", "WRONG_NOT_A_FUNCTION_START": "not a function start",
             "UNGRADABLE_CLASS_NOT_IN_ORACLE": "ungradable: class", "UNGRADABLE_NO_FUNCTION_RECORD": "ungradable: no record"}
    mark = lambda c: ("**%s**" % c) if c == primary else c   # noqa: E731
    md = ["## Method under test: virtual-slot names (cd-toolbox `name_vslots`), graded against the oracle", "",
          "Sum over the programs of each configuration; the primary configuration (closest to the game) is bold.", "",
          table(["cell", "claims"] + [short[g] for g in NAME_GRADES],
                [[mark(c), per[c]["claims"]] + [per[c]["names"].get(g, 0) for g in NAME_GRADES] for c in cells]), ""]
    covkeys = ["project: function records behind a vftable slot", "project:   named after their own class",
               "project:   their address is named, after another class only", "project:   no name at their address",
               "project: distinct addresses behind a vftable slot", "project:   address has a name",
               "project:   address has no name and holds several function records"]
    md += ["### Coverage of project code: function records and addresses that a vftable slot points to", "",
           table(["cell", "records behind a slot", "named, own class", "address named after another class", "no name",
                  "distinct addresses", "address has a name", "unnamed address holding several records"],
                 [[mark(c)] + [per[c]["cov"].get(k, 0) for k in covkeys] for c in cells]), ""]
    libkeys = [k.replace("project", "library") for k in covkeys[:4]]
    md += ["### The same for library code (C runtime classes; present only with the static runtime)", "",
           table(["cell", "records behind a slot", "named, own class", "address named after another class", "no name"],
                 [[mark(c)] + [per[c]["cov"].get(k, 0) for k in libkeys] for c in cells if per[c]["cov"].get(libkeys[0], 0)]), ""]
    heldkeys = sorted({k for c in cells for k in per[c]["held"]})
    md += ["### What the tool itself held back (its own stub categories)", "",
           table(["cell"] + heldkeys, [[mark(c)] + [per[c]["held"].get(k, 0) for k in heldkeys] for c in cells]), ""]
    foldkeys = sorted({k for c in cells for k in per[c]["fold"]})
    md += ["### Name claims by grade and by how many function records share the address", "",
           table(["cell"] + foldkeys, [[mark(c)] + [per[c]["fold"].get(k, 0) for k in foldkeys] for c in cells]), ""]
    vtkeys = ["oracle vftable symbols", "method vtables", "at the same address", "same address and same slot count",
              "same address, method reads more slots", "same address, method reads fewer slots", "only in the oracle", "only in the method"]
    md += ["### Control: the method's vtables against the oracle's vftable symbols", "",
           table(["cell"] + vtkeys, [[mark(c)] + [per[c]["vt"].get(k, 0) for k in vtkeys] for c in cells]), ""]
    if primary:
        md += ["### Primary configuration, per program", "",
               table(["program", "claims"] + [short[g] for g in NAME_GRADES],
                     [[p, v["claims"]] + [v.get(g, 0) for g in NAME_GRADES] for p, v in sorted(per_prog.items())]), ""]
    md += ["### Examples of claims that are not right", ""]
    for g, lst in examples.items():
        md += ["**%s**" % g, ""] + ["- `%s` at %#x in `%s`; the oracle has %d record(s): %s" % (
            e["claim"], e["address"], e["cell"], e["records_at_address"], ", ".join("`%s`" % x for x in e["oracle_names"]) or "none")
            for e in lst] + [""]
    # function starts
    skeys = ["project: distinct function start addresses", "project:   found from the exception directory",
             "project:   found by the gap walk", "project:   not found",
             "library: distinct function start addresses", "library:   found from the exception directory",
             "library:   found by the gap walk", "library:   not found", "thunk records", "  thunk record found"]
    md += ["## Method under test: function starts (cd-toolbox exception directory + gap walk)", "",
           "### Coverage: every distinct function start address of the oracle", "",
           table(["cell", "project starts", "from exception directory", "by gap walk", "not found",
                  "library starts", "from exception directory", "by gap walk", "not found", "thunk records", "thunks found"],
                 [[mark(c)] + [per[c]["startcov"].get(k, 0) for k in skeys] for c in cells]), ""]
    gkeys = sorted({k for c in cells for k in per[c]["start"]})
    md += ["### Grades of the start claims, by route", "",
           table(["cell"] + gkeys, [[mark(c)] + [per[c]["start"].get(k, 0) for k in gkeys] for c in cells]), ""]
    ekeys = sorted({k for c in cells for k in per[c]["extent"]})
    md += ["### Extent of exception-directory claims that start at a function record", "",
           table(["cell"] + ekeys, [[mark(c)] + [per[c]["extent"].get(k, 0) for k in ekeys] for c in cells]), ""]
    js = {"binaries": n, "primary_cell": primary,
          "per_cell": {c: {k: (dict(v) if isinstance(v, collections.Counter) else v) for k, v in per[c].items()} for c in cells},
          "primary_per_program": {p: dict(v) for p, v in per_prog.items()}, "examples": dict(examples)}
    return {"json": js, "markdown": md}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cell_dir")
    args = ap.parse_args(argv)
    print(json.dumps(process_cell(args.cell_dir), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
