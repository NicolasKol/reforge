"""
pairs_pilot.py - first cross-build matching number: pair functions of two releases by the names the
existing routes produce, and grade the pairs against the PDB names on both sides.

Who calls it: run_pilot.py (stage "pairs"), or a person:
    python pairs_pilot.py --old 15.2 --new 15.3 --config P
Reads:  <lab>/claims/<rel>_<cfg>/claims.jsonl            names from the analyst copies (both releases)
        <lab>/truth/<rel>/<cfg>/truth/oracle_functions.json, oracle_vtables.json   (both releases)
Writes: <lab>/truth/pairs/<old>_<new>_<cfg>.json

Pairing rule (the method under test): two function_name claims, one per release, with the same value
make a pair (old address, new address).  The vslot route's names are unique per binary, so each name
pairs at most once.
Grade of a pair, from recorded checks:
  RIGHT_PAIR   the sets of PDB function names at the two addresses share a name that is unique to its
               address-set in both builds (the same source function exists at both addresses)
  RIGHT_PAIR_FOLDED_ONLY   they share a name, but on at least one side the address holds several records
  WRONG_PAIR   no PDB name in common
  UNGRADABLE   no function record at one of the addresses
Recall denominator ("has a true counterpart"): a distinct old-build function start address whose PDB
record names include a name that occurs at exactly one address in the old build and exactly one in the
new build.  Reported over all functions, over functions behind a vftable slot, and per origin class.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path

from funcjudge_msvc.grade_pilot import norm_class  # noqa: E402
from targets.lab import lab

LAB = lab("openttd")


def load(rel, cfg):
    t = LAB / "truth" / rel / cfg / "truth"
    o = json.loads((t / "oracle_functions.json").read_text(encoding="utf-8"))
    vt = json.loads((t / "oracle_vtables.json").read_text(encoding="utf-8"))
    by_rva = collections.defaultdict(list)
    for f in o["functions"]:
        if f["ranges"]:
            by_rva[f["pdb"]["rva"]].append(f)
    addr_of = collections.defaultdict(set)
    for a, recs in by_rva.items():
        for r in recs:
            # the decorated name identifies overloads; fall back to the qualified name
            addr_of[r["linkage_name"] or r["name"]].add(a)
    slot_targets = {s["target_rva"] for t_ in vt["vtables"] for s in t_["slots"]}
    claims = [json.loads(x) for x in (LAB / "claims" / ("%s_%s" % (rel, cfg)) / "claims.jsonl").read_text(encoding="utf-8").splitlines() if x]
    names = {c["value"]: c["address"] for c in claims if c["kind"] == "function_name"}
    return {"by_rva": by_rva, "addr_of": addr_of, "slot_targets": slot_targets, "names": names, "sha": o["binary_sha256"]}


def key_names(recs):
    return {r["linkage_name"] or r["name"] for r in recs}


def origin_at(recs):
    s = {r["origin"] for r in recs}
    return next(iter(s)) if len(s) == 1 else ("mixed" if s else "none")


STRATA_ROOT = LAB.parent / "controls" / "strata"


def strata_index(release):
    """The recall-controls session's function table for a release (key: file relative to the repository,
    first and last line, qualified name), indexed by file.  None if it does not exist."""
    p = STRATA_ROOT / release / "function_table.jsonl"
    if not p.is_file():
        return None
    idx = collections.defaultdict(list)
    for line in p.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        k = r["key"]
        st = r["strata"].get("all-evaluated") or {}
        idx[k["file"].lower()].append((k["start"], k["end"], st.get("structural"), st.get("naming")))
    return idx


def stratum_of(recs, idx, release):
    """Join like the recall-controls session: same file, the record's line rows inside the function's
    extent, innermost extent wins.  Uses the dominant file and its line span."""
    sep = chr(92)
    marker = (sep + "src" + sep + "openttd-" + release + sep).lower()
    for r in recs:
        f = (r.get("dominant_file") or "").lower()
        if marker not in f or r.get("line_min") is None:
            continue
        rel = f.split(marker, 1)[1].replace("\\", "/")
        cands = [(e - s_, st, nm) for s_, e, st, nm in idx.get(rel, []) if s_ <= r["line_min"] and r["line_max"] <= e]
        if cands:
            _, st, nm = min(cands)
            return st, nm
    return None, None


def run(old, new, cfg, new_cfg=None):
    new_cfg = new_cfg or cfg
    A, B = load(old, cfg), load(new, new_cfg)
    grades = collections.Counter()
    by_origin = collections.defaultdict(collections.Counter)
    paired_old = set()
    examples = collections.defaultdict(list)
    wrong_split = collections.Counter()
    for nm, a in A["names"].items():
        if nm not in B["names"]:
            grades["name only in old build (no pair)"] += 1
            continue
        b = B["names"][nm]
        ra, rb = A["by_rva"].get(a, []), B["by_rva"].get(b, [])
        if not ra or not rb:
            g = "UNGRADABLE"
        else:
            common = key_names(ra) & key_names(rb)
            if not common:
                g = "WRONG_PAIR"
                # diagnostic only (the grade stays WRONG_PAIR): does a qualified name survive, i.e. the same
                # Class::Method whose decorated name changed (signature, const, calling convention)?
                qa = {norm_class(r["name"]) for r in ra if r.get("name")}
                qb = {norm_class(r["name"]) for r in rb if r.get("name")}
                wrong_split["qualified name shared (decorated name changed)" if qa & qb else "no name shared"] += 1
            elif len(ra) == 1 and len(rb) == 1:
                g = "RIGHT_PAIR"
            else:
                g = "RIGHT_PAIR_FOLDED_ONLY"
        grades[g] += 1
        by_origin[origin_at(ra)][g] += 1
        paired_old.add(a)
        if g in ("WRONG_PAIR", "UNGRADABLE") and len(examples[g]) < 10:
            examples[g].append({"claim_name": nm, "old": sorted(key_names(ra))[:3], "new": sorted(key_names(rb))[:3]})
    grades["name only in new build (no pair)"] = sum(1 for nm in B["names"] if nm not in A["names"])
    # recall
    rec = collections.defaultdict(collections.Counter)
    sidx = strata_index(new)
    lenA = {a: max(r["pdb"]["length"] for r in recs) for a, recs in A["by_rva"].items()}
    lenB = {b: max(r["pdb"]["length"] for r in recs) for b, recs in B["by_rva"].items()}
    for a, recs in A["by_rva"].items():
        keys = [k for k in sorted(key_names(recs)) if len(A["addr_of"][k]) == 1 and len(B["addr_of"].get(k, ())) == 1]
        if not keys:
            continue
        b = next(iter(B["addr_of"][keys[0]]))
        scopes = ["all functions", "behind a vftable slot" if a in A["slot_targets"] else None, "origin: " + origin_at(recs),
                  "length " + ("unchanged" if lenA[a] == lenB[b] else "changed")]
        if sidx is not None:
            st, nm = stratum_of(B["by_rva"][b], sidx, new)
            scopes.append("new side, structural stratum (all-evaluated cutoff): %s" % st)
        for scope in scopes:
            if scope is None:
                continue
            rec[scope]["with a true counterpart"] += 1
            rec[scope]["paired (any grade)" if a in paired_old else "no pair"] += 1
    # how different the two releases are, for functions whose decorated name is unique in both (truth
    # side; the field profile reports the same three shares for the game's named pairs)
    from oracle_pdb import pe_min
    pa = pe_min.PE(LAB / "truth" / old / cfg / "openttd.exe")
    pb = pe_min.PE(LAB / "truth" / new / new_cfg / "openttd.exe")
    len_a = {a: max(r["pdb"]["length"] for r in recs) for a, recs in A["by_rva"].items()}
    len_b = {a: max(r["pdb"]["length"] for r in recs) for a, recs in B["by_rva"].items()}
    diff = collections.Counter()
    for k, aa in A["addr_of"].items():
        bb = B["addr_of"].get(k)
        if len(aa) != 1 or not bb or len(bb) != 1:
            continue
        a, b = next(iter(aa)), next(iter(bb))
        diff["name-unique pairs"] += 1
        diff["same RVA"] += int(a == b)
        diff["same length"] += int(len_a[a] == len_b[b])
        diff["identical bytes"] += int(len_a[a] == len_b[b] and pa.read(a, len_a[a]) == pb.read(b, len_b[b]))
    out_diff = dict(diff)
    out = {"old": old, "new": new, "config": cfg, "new_config": new_cfg, "old_sha256": A["sha"], "new_sha256": B["sha"],
           "release_difference_name_unique_pairs": out_diff,
           "names_old": len(A["names"]), "names_new": len(B["names"]),
           "pair_grades": dict(grades), "wrong_pair_split": dict(wrong_split), "pair_grades_by_origin": {k: dict(v) for k, v in by_origin.items()},
           "recall": {k: dict(v) for k, v in rec.items()}, "examples": dict(examples)}
    d = LAB / "truth" / "pairs"
    d.mkdir(exist_ok=True)
    name = ("%s_%s_%s.json" % (old, new, cfg)) if new_cfg == cfg else ("%s_%s__%s_%s.json" % (old, cfg, new, new_cfg))
    (d / name).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("config", "pair_grades", "recall")}, indent=1))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--new-config", help="config folder of the new side, if it differs (e.g. P-msvc14.44)")
    args = ap.parse_args(argv)
    run(args.old, args.new, args.config, args.new_config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
