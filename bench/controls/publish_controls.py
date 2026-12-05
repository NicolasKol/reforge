"""
publish_controls.py - make the recall controls usable by a tool developer without exposing truth.

Who calls it: a person (truth owner).
    .venv\\Scripts\\python.exe publish_controls.py [--steps analyst pairkeys strata modelset registry]
Writes, ANALYST side (what a tool developer may read):
    <lab-corpus>/controls_analyst/<name>/target.exe     byte copies of the executables, nothing else
    <lab-corpus>/controls_analyst/MANIFEST.json          sha256, size, what each build is (no truth)
    (README.md is written by hand next to it)
Writes, TRUTH side (never to be read by a tool developer), all under <controls>/grader/:
    pair_keys_<lab>.json        {rva: [pairing keys in ORIGINAL spelling]} for the renamed builds
    strata_16.0-RC1_P.json      per function start of the pilot's 16.0-RC1 P build and per cutoff: NEW / SEEN /
                                UNKNOWN, separately for the naming and the structural task
    modelset/<program>/         build_receipt.json + truth/ (oracle files with an "origin" field added)
    ../grader_registry.json     the list the grading command reads (see grade_controls.py)

Pair keys.  grade_pilot pairs two builds by a function's name (decorated name, else qualified name).  A
renamed build has different names by construction, so its keys are replaced by the keys of its counterpart
in the unrenamed build lab_orig, using the record-by-record pairing that rename_equiv.py verified (same
normalised undecorated name after the inverse mapping, then address order).  Name claims on a renamed build
are still graded against its own (renamed) names.

Strata.  From strata.py's function table joined to the 16.0-RC1 oracle: a function start is NEW for a cutoff
when every OpenTTD record at that address joins a function whose stratum is not *_OLD (naming: N_NEW_TOKEN or
N_NEW_DECL; structural: S_NEW or S_CHANGED), SEEN when any joined record is *_OLD, UNKNOWN when no record
joins (library, compiler-generated, runtime, or an OpenTTD record outside every extent).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bench.controls import rename_equiv as re_  # noqa: E402

CONTROLS = re_.CONTROLS
CORPUS = CONTROLS.parent
LAB = CORPUS / "openttd"
ANALYST = CORPUS / "controls_analyst"
GRADER = CONTROLS / "grader"
R = CONTROLS / "renamed" / "15.3"
CELL = "O2_gl1_ref1_icf1_md"

BUILDS = {   # analyst folder name -> (truth dir, what it is, mapping or None)
    "15.3_P-rebuild": (CONTROLS / "lab_orig" / "truth" / "15.3" / "P", "OpenTTD 15.3, primary configuration, built again from the tag with the pilot's recipe in a separate folder (unrenamed)", None),
    "15.3_P-renamed-neutral": (CONTROLS / "lab_renm" / "truth" / "15.3" / "P", "OpenTTD 15.3, primary configuration, with 19,953 of its own identifiers replaced by meaningless names", R / "mapping_neutral_final.json"),
    "15.3_P-renamed-meaning": (CONTROLS / "lab_mean" / "truth" / "15.3" / "P", "OpenTTD 15.3, primary configuration, with the same identifiers replaced by reworded names of similar meaning", R / "mapping_meaning_filtered.json"),
}


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def modelset_programs():
    return sorted(p.name for p in (CONTROLS / "modelset" / "programs").iterdir() if p.is_dir())


def step_analyst():
    ANALYST.mkdir(exist_ok=True)
    man = {"written_by": "recall-controls session (truth owner)", "image_base": "0x140000000", "builds": {}}
    for name, (tdir, what, _) in BUILDS.items():
        rec = json.loads((tdir / "build_receipt.json").read_text(encoding="utf-8"))
        d = ANALYST / name
        d.mkdir(exist_ok=True)
        shutil.copyfile(tdir / "openttd.exe", d / "target.exe")
        s = sha256(d / "target.exe")
        assert s == rec["artifacts"]["exe"]["sha256"], name
        man["builds"][name] = {"sha256": s, "bytes": (d / "target.exe").stat().st_size, "what": what,
                               "toolset": "MSVC 14.51", "configuration": "P (/O2 /Ob2, LTCG, /OPT:REF,ICF, /MD)"}
    ms = ANALYST / "modelset"
    ms.mkdir(exist_ok=True)
    for prog in modelset_programs():
        cdir = CONTROLS / "modelset" / "out" / "builds" / prog / CELL
        src = cdir / "analyst" / (prog + ".exe")
        d = ms / prog
        d.mkdir(exist_ok=True)
        shutil.copyfile(src, d / "target.exe")
        s = sha256(d / "target.exe")
        rec = json.loads((cdir / "build_receipt.json").read_text(encoding="utf-8"))
        assert s == rec["artifacts"]["exe"]["sha256"], prog
        man["builds"]["modelset/" + prog] = {"sha256": s, "bytes": (d / "target.exe").stat().st_size,
                                             "what": "small C++ program written by a model to specification %s (implementation %s of 3)" % (prog.split("_")[0], prog.split("_")[1][1:]),
                                             "toolset": "MSVC 14.51", "configuration": "O2_gl1_ref1_icf1_md (/O2 /GL /LTCG /OPT:REF,ICF /MD), console program"}
    (ANALYST / "MANIFEST.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    print("analyst: %d executables" % len(man["builds"]))


def pair_key(r):
    from funcjudge_msvc import grade_pilot
    return r["linkage_name"] or grade_pilot.norm_class(r["name"])


def step_pairkeys():
    GRADER.mkdir(parents=True, exist_ok=True)
    o_funcs = json.loads((CONTROLS / "lab_orig" / "truth" / "15.3" / "P" / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))["functions"]
    o_funcs = [f for f in o_funcs if f["ranges"]]
    for name, (tdir, _, mpath) in BUILDS.items():
        if mpath is None:
            continue
        mapping = json.loads(mpath.read_text(encoding="utf-8"))
        norm_r = re_.make_norm({v: k for k, v in mapping.items()})
        r_funcs = [f for f in json.loads((tdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))["functions"] if f["ranges"]]
        key = lambda f, n: n(f.get("pdb", {}).get("undecorated_name") or f["name"])
        go, gr = collections.defaultdict(list), collections.defaultdict(list)
        for f in o_funcs:
            go[key(f, lambda s: s or "")].append(f)
        for f in r_funcs:
            gr[key(f, norm_r)].append(f)
        keys_at = collections.defaultdict(set)
        paired = unpaired = 0
        for k, B in gr.items():
            A = sorted(go.get(k, []), key=lambda f: f["pdb"]["rva"])
            B = sorted(B, key=lambda f: f["pdb"]["rva"])
            for i, fb in enumerate(B):
                if i < len(A):
                    keys_at[fb["pdb"]["rva"]].add(pair_key(A[i]))
                    paired += 1
                else:
                    keys_at[fb["pdb"]["rva"]].add("unpaired:" + pair_key(fb))   # cannot equal any original key
                    unpaired += 1
        # thunks (grade_pilot pairs thunk-to-thunk by thunk name): same pairing rule on the thunk records
        o_th = json.loads((CONTROLS / "lab_orig" / "truth" / "15.3" / "P" / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))["thunks"]
        r_th = json.loads((tdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))["thunks"]
        tk = lambda t, n: n(t.get("undecorated_name") or t.get("name") or "")
        to, tr = collections.defaultdict(list), collections.defaultdict(list)
        for t in o_th:
            if t["rva"] is not None:
                to[tk(t, lambda x: x)].append(t)
        for t in r_th:
            if t["rva"] is not None:
                tr[tk(t, norm_r)].append(t)
        thunk_names_at = collections.defaultdict(set)
        th_paired = th_unpaired = 0
        for k, B in tr.items():
            A = sorted(to.get(k, []), key=lambda t: t["rva"])
            for i, t in enumerate(sorted(B, key=lambda t: t["rva"])):
                if i < len(A):
                    thunk_names_at[t["rva"]].add(A[i]["name"])
                    th_paired += 1
                else:
                    thunk_names_at[t["rva"]].add("unpaired:" + t["name"])
                    th_unpaired += 1
        out = {"_meta": {"build": name, "keys_from": "lab_orig (15.3 P rebuild), pairing verified by rename_equiv.py",
                         "records_paired": paired, "records_unpaired": unpaired, "thunks_paired": th_paired, "thunks_unpaired": th_unpaired},
               "keys_at": {str(a): sorted(v) for a, v in keys_at.items()},
               "thunk_names_at": {str(a): sorted(v) for a, v in thunk_names_at.items()}}
        (GRADER / ("pair_keys_%s.json" % name)).write_text(json.dumps(out), encoding="utf-8")
        print("pair keys %s: %d records paired, %d unpaired, %d addresses; thunks %d paired, %d unpaired" % (name, paired, unpaired, len(keys_at), th_paired, th_unpaired))


def step_strata(tag="16.0-RC1", config="P"):
    GRADER.mkdir(parents=True, exist_ok=True)
    rows = {}
    for l in open(CONTROLS / "strata" / tag / "function_table.jsonl", encoding="utf-8"):
        r = json.loads(l)
        rows[json.dumps(r["key"], sort_keys=True)] = r["strata"]
    tables = json.loads((CONTROLS / "strata" / "strata_tables.json").read_text(encoding="utf-8"))
    cutoffs = [c["id"] for c in tables["cutoffs"]]
    per_addr = collections.defaultdict(list)
    for l in open(CONTROLS / "strata" / tag / "oracle_join.jsonl", encoding="utf-8"):
        j = json.loads(l)
        if j.get("key") is not None and j.get("rva") is not None:
            per_addr[j["rva"]].append(rows.get(json.dumps(j["key"], sort_keys=True)))
    o = json.loads((LAB / "truth" / tag / config / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    starts = sorted({f["pdb"]["rva"] for f in o["functions"] if f["ranges"]})
    out = {"_meta": {"build": "%s/%s" % (tag, config), "cutoffs": {c["id"]: {"models": c["models"], "effective_utc": c["effective_utc"]} for c in tables["cutoffs"]},
                     "margin_months": tables["margin_months"],
                     "rule": "NEW if every joined OpenTTD record at the address is newer than the cutoff for the task; SEEN if any is older; UNKNOWN if none joins"},
           "naming": {}, "structural": {}}
    cnt = collections.Counter()
    for a in starts:
        js = [s for s in per_addr.get(a, []) if s]
        for task, oldname in (("naming", "N_OLD"), ("structural", "S_OLD")):
            codes = []
            for cid in cutoffs:
                if not js:
                    codes.append("U")
                elif any(s[cid][task] == oldname for s in js):
                    codes.append("S")
                else:
                    codes.append("N")
            out[task][str(a)] = "".join(codes)
            cnt[(task, codes[cutoffs.index("all-evaluated")])] += 1
    out["_meta"]["code_order"] = cutoffs
    out["_meta"]["codes"] = {"N": "NEW", "S": "SEEN", "U": "UNKNOWN"}
    (GRADER / ("strata_%s_%s.json" % (tag, config))).write_text(json.dumps(out), encoding="utf-8")
    print("strata %s/%s: %d starts; at all-evaluated %s" % (tag, config, len(starts), dict(cnt)))


def origin_modelset(f, prog_dir):
    df = (f.get("dominant_file") or "").lower()
    if df.startswith(str(prog_dir).lower()):
        return "project"
    if not f.get("n_line_rows"):
        return "compiler_generated"
    return "runtime_or_stdlib"


def step_modelset():
    for prog in modelset_programs():
        cdir = CONTROLS / "modelset" / "out" / "builds" / prog / CELL
        dst = GRADER / "modelset" / prog
        (dst / "truth").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cdir / "build_receipt.json", dst / "build_receipt.json")
        o = json.loads((cdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
        prog_dir = (CONTROLS / "modelset" / "programs" / prog).resolve()
        for f in o["functions"]:
            f["origin"] = origin_modelset(f, prog_dir)
        (dst / "truth" / "oracle_functions.json").write_text(json.dumps(o), encoding="utf-8")
        for n in ("oracle_vtables.json", "oracle_classes.json", "oracle_publics.json"):
            shutil.copyfile(cdir / "truth" / n, dst / "truth" / n)
    print("modelset grader truth: %d programs" % len(modelset_programs()))


def step_registry():
    reg = {"_meta": {"owner": "recall-controls session", "read_by": "grade_controls.py (and grade_pilot.py if it adopts the registry)",
                     "analyst_tree": str(ANALYST), "grader_log": str(ANALYST / "GRADER_LOG.jsonl")},
           "builds": []}
    for name, (tdir, _, mpath) in BUILDS.items():
        e = {"truth_dir": str(tdir), "release": "15.3", "config": name.split("_", 1)[1]}
        if mpath is not None:
            e["pair_keys"] = str(GRADER / ("pair_keys_%s.json" % name))
        reg["builds"].append(e)
    for prog in modelset_programs():
        reg["builds"].append({"truth_dir": str(GRADER / "modelset" / prog), "release": "modelset", "config": prog})
    reg["strata"] = [{"truth_dir": str(LAB / "truth" / "16.0-RC1" / "P"), "file": str(GRADER / "strata_16.0-RC1_P.json")}]
    (CONTROLS / "grader_registry.json").write_text(json.dumps(reg, indent=1), encoding="utf-8")
    print("registry: %d builds, %d strata files" % (len(reg["builds"]), len(reg["strata"])))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--steps", nargs="*", default=["analyst", "pairkeys", "strata", "modelset", "registry"])
    a = ap.parse_args(argv)
    for s in a.steps:
        globals()["step_" + s]()


if __name__ == "__main__":
    main()
