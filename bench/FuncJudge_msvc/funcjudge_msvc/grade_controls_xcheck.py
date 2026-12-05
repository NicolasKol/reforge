"""
grade_controls_xcheck.py - the truth owner's validation of grade_controls.py.  Builds claims FROM THE TRUTH
(right ones and deliberately wrong ones), grades them through grade_controls.py, and checks the grades.
Claims files stay on the truth side (<controls>/grader/xcheck/); runs are logged as
"recall-controls cross-check".

    .venv\\Scripts\\python.exe grade_controls_xcheck.py
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
CONTROLS = lab("controls", env="REFORGE_CONTROLS")
LAB = CONTROLS.parent / "openttd"
X = CONTROLS / "grader" / "xcheck"
MAN = json.loads((CONTROLS.parent / "controls_analyst" / "MANIFEST.json").read_text(encoding="utf-8"))["builds"]


def oracle(tdir):
    o = json.loads((Path(tdir) / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    return [f for f in o["functions"] if f["ranges"]]


def sha_of(tdir):
    return json.loads((Path(tdir) / "build_receipt.json").read_text(encoding="utf-8"))["artifacts"]["exe"]["sha256"]


def run(path):
    env = dict(os.environ, REFORGE_GRADER_WHO="recall-controls cross-check")
    r = subprocess.run([sys.executable, "-X", "utf8", str(HERE / "grade_controls.py"), "grade", str(path), "--json"], capture_output=True, text=True, env=env)
    if r.returncode:
        raise SystemExit(r.stderr[-2000:])
    return json.loads(r.stdout)


def write(name, claims):
    X.mkdir(parents=True, exist_ok=True)
    p = X / name
    p.write_text("".join(json.dumps(c) + "\n" for c in claims), encoding="utf-8")
    return p


def main():
    rnd = random.Random(11)
    out = {}
    orig = CONTROLS / "lab_orig" / "truth" / "15.3" / "P"
    renm = CONTROLS / "lab_renm" / "truth" / "15.3" / "P"
    mapping = json.loads((CONTROLS / "renamed" / "15.3" / "mapping_neutral_final.json").read_text(encoding="utf-8"))
    inv = {v: k for k, v in mapping.items()}
    fo, fr = oracle(orig), oracle(renm)
    sr = sha_of(renm)
    # 1. name claims on the renamed build: its own names right, the original names wrong
    proj = [f for f in fr if f.get("origin") == "openttd" and any(t in inv for t in f["name"].replace("::", " ").replace("<", " ").replace(">", " ").split())]
    pick = rnd.sample(proj, 300)
    from bench.controls import rename_equiv as re_
    norm = re_.make_norm(inv)
    claims = [{"binary_sha256": sr, "kind": "function_name", "address": f["pdb"]["rva"], "value": f["name"], "route": "xcheck:renamed-names", "attrs": {}} for f in pick]
    claims += [{"binary_sha256": sr, "kind": "function_name", "address": f["pdb"]["rva"], "value": norm(f["name"]), "route": "xcheck:original-names", "attrs": {}} for f in pick]
    s = run(write("names_on_renamed.jsonl", claims))
    out["names_on_renamed"] = s["kinds"]["function_name"]["by_route"]
    # 2. pairs renamed (new side) -> unrenamed rebuild (old side), right and rotated
    pk = json.loads((CONTROLS / "grader" / "pair_keys_15.3_P-renamed-neutral.json").read_text(encoding="utf-8"))["keys_at"]
    from funcjudge_msvc import grade_pilot
    key_o = {}
    for f in fo:
        key_o.setdefault(grade_pilot.pair_key(f), set()).add(f["pdb"]["rva"])
    pairs = []
    for a_r, ks in pk.items():
        cands = set().union(*(key_o.get(k, set()) for k in ks))
        if len(cands) == 1:
            pairs.append((int(a_r), next(iter(cands))))
    sample = rnd.sample(pairs, 400)
    so = sha_of(orig)
    rot = [b for _, b in sample[1:]] + [sample[0][1]]
    claims = [{"binary_sha256": sr, "kind": "function_pair", "address": b, "value": None, "route": "xcheck:pairs", "attrs": {"counterpart": {"binary_sha256": so, "address": a}, "evidence": "truth-right"}} for b, a in sample]
    claims += [{"binary_sha256": sr, "kind": "function_pair", "address": b, "value": None, "route": "xcheck:pairs-rotated", "attrs": {"counterpart": {"binary_sha256": so, "address": a}, "evidence": "truth-rotated"}} for (b, _), a in zip(sample, rot)]
    s = run(write("pairs_renamed_to_rebuild.jsonl", claims))
    out["pairs_renamed_to_rebuild"] = {"by_route": s["kinds"]["function_pair"]["by_route"], "denominator": s["kinds"]["function_pair"]["denominator"]["functions"]}
    # 3. pairs renamed -> the pilot's own 15.3 P build (different addresses, matched through names)
    pilot = LAB / "truth" / "15.3" / "P"
    fp = oracle(pilot)
    key_p = {}
    for f in fp:
        key_p.setdefault(grade_pilot.pair_key(f), set()).add(f["pdb"]["rva"])
    pp = []
    for a_r, ks in pk.items():
        cands = set().union(*(key_p.get(k, set()) for k in ks))
        if len(cands) == 1:
            pp.append((int(a_r), next(iter(cands))))
    sample = rnd.sample(pp, 300)
    claims = [{"binary_sha256": sr, "kind": "function_pair", "address": b, "value": None, "route": "xcheck:pairs-pilot", "attrs": {"counterpart": {"binary_sha256": sha_of(pilot), "address": a}, "evidence": "truth-right"}} for b, a in sample]
    s = run(write("pairs_renamed_to_pilot.jsonl", claims))
    out["pairs_renamed_to_pilot153P"] = s["kinds"]["function_pair"]["by_route"]
    # 3b. thunk-to-thunk pairs renamed -> rebuild (adjustor and import thunks), right and rotated
    pkf = json.loads((CONTROLS / "grader" / "pair_keys_15.3_P-renamed-neutral.json").read_text(encoding="utf-8"))
    th_o = {}
    for t in json.loads((orig / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))["thunks"]:
        if t["rva"] is not None:
            th_o.setdefault(t["name"], set()).add(t["rva"])
    tp = []
    for a_r, names in pkf["thunk_names_at"].items():
        c = set().union(*(th_o.get(n, set()) for n in names))
        if len(c) == 1:
            tp.append((int(a_r), next(iter(c))))
    rot = [a for _, a in tp[1:]] + [tp[0][1]]
    claims = [{"binary_sha256": sr, "kind": "function_pair", "address": b, "value": None, "route": "xcheck:thunks", "attrs": {"counterpart": {"binary_sha256": so, "address": a}, "evidence": "truth-right"}} for b, a in tp]
    claims += [{"binary_sha256": sr, "kind": "function_pair", "address": b, "value": None, "route": "xcheck:thunks-rotated", "attrs": {"counterpart": {"binary_sha256": so, "address": a}, "evidence": "truth-rotated"}} for (b, _), a in zip(tp, rot)]
    s = run(write("thunk_pairs_renamed_to_rebuild.jsonl", claims))
    out["thunk_pairs_renamed_to_rebuild"] = s["kinds"]["function_pair"]["by_route"]
    # 4. a model-written program: every function start right, plus names
    ms = CONTROLS / "grader" / "modelset" / "S4_i2"
    fm = oracle(ms)
    sm = sha_of(ms)
    claims = [{"binary_sha256": sm, "kind": "function_start", "address": f["pdb"]["rva"], "value": None, "route": "xcheck:starts", "attrs": {}} for f in fm]
    claims += [{"binary_sha256": sm, "kind": "function_name", "address": f["pdb"]["rva"], "value": f["name"], "route": "xcheck:names", "attrs": {}} for f in fm if f["origin"] == "project"]
    s = run(write("modelset_S4_i2.jsonl", claims))
    out["modelset_S4_i2"] = {k: v.get("by_route") for k, v in s["kinds"].items()}
    # 5. strata split on 16.0-RC1 with the pilot's own baseline claims (copied to the truth side unchanged)
    base = CONTROLS.parent / "openttd_analyst_toolsets" / "baseline_claims"
    f16 = next(p for p in base.iterdir() if p.name.startswith("16.0-RC1"))
    s = run(f16)
    out["strata_16.0-RC1_baseline"] = s.get("by_stratum")
    (X / "xcheck_result.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1)[:6000])


if __name__ == "__main__":
    main()
