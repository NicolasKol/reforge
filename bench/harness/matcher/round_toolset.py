r"""
round_toolset.py - drive the FROZEN tools over the toolset (14.44) analyst copies. No tool logic here.

    python round_toolset.py <run name> [--toolset 14.44] [--dry-run]

1. finds every `<release>_<config>-msvc<toolset>` folder in openttd_analyst_toolsets
2. pairs, where both sides exist:
     a. same release and configuration, 14.51 -> <toolset>   (14.51 side from openttd_analyst\<release>_<config>
        or openttd_analyst_toolsets\<release>_<config>-msvc14.51)
     b. 15.2 -> 15.3 within <toolset>, same configuration
     c. 15.3 -> 16.0-RC1 within <toolset>, same configuration
3. copies the executables into lab-corpus\tool_loop\targets_<run>\ (sha256 checked against the manifests)
4. run_loop.py --pairs ..., change_level.py, grade_run.py (one consultation per file; name files only for
   builds whose names were not graded before), report_tables.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from targets.lab import lab_root, reports

HERE = Path(__file__).resolve().parent
from bench.harness.common import judges
PY = judges.python()
LAB = lab_root()
AN = LAB / "openttd_analyst"
TS = LAB / "openttd_analyst_toolsets"
JOURNAL = reports("pilot_tools")
PAIR_FILES = "claims_pairs_step,claims_pairs_conf,claims_pairs_noO,claims_fuzzy_curve,claims_fuzzy_alone,claims_keys.jsonl,claims_keys_hash"


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def manifest_shas():
    out = {}
    for m in (AN / "MANIFEST.json", TS / "MANIFEST.json"):
        d = json.loads(m.read_text(encoding="utf-8"))
        for e in d["executables"]:
            out[e["folder"]] = e["sha256"]
    return out


def find_51(release, config):
    for p in (AN / ("%s_%s" % (release, config)), TS / ("%s_%s-msvc14.51" % (release, config))):
        if (p / "target.exe").exists():
            return p
    return None


def run(cmd, env=None):
    print(">", " ".join(str(c) for c in cmd), flush=True)
    r = subprocess.run([str(c) for c in cmd], env=env, cwd=HERE)
    if r.returncode:
        raise SystemExit("failed: %s" % cmd)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--toolset", default="14.44")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    tag = "-msvc" + a.toolset
    new = sorted(p for p in TS.iterdir() if p.name.endswith(tag) and (p / "target.exe").exists())
    if not new:
        raise SystemExit("no %s folders in %s" % (tag, TS))
    by = {}
    for p in new:
        rel, cfg = p.name[:-len(tag)].split("_", 1)
        by[(rel, cfg)] = p
    pairs = []          # (old folder path, new folder path, old name, new name)
    for (rel, cfg), p in sorted(by.items()):
        q = find_51(rel, cfg)
        if q and q.resolve() != p.resolve():
            pairs.append((q, p, "%s_%s-msvc14.51" % (rel, cfg), p.name))
    for older, newer in (("15.2", "15.3"), ("15.3", "16.0-RC1")):
        for (rel, cfg), p in sorted(by.items()):
            if rel == newer and (older, cfg) in by:
                o = by[(older, cfg)]
                pairs.append((o, p, o.name, p.name))
    if not pairs:
        raise SystemExit("no pairs with both sides present for %s" % tag)
    shas = manifest_shas()
    tgt = LAB / "tool_loop" / ("targets_" + a.name)
    for o, n, on, nn in pairs:
        for src, name in ((o, on), (n, nn)):
            d = tgt / name
            if not (d / "target.exe").exists():
                d.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / "target.exe", d / "target.exe")
            want = shas.get(src.name)
            got = sha(d / "target.exe")
            if want and want != got:
                raise SystemExit("sha mismatch %s" % d)
            print("%-40s %s %s" % (name, got[:12], "(manifest ok)" if want else "(not in manifest)"))
    spec = ",".join("%s:%s" % (on, nn) for _, _, on, nn in pairs)
    print("pairs:", spec)
    if a.dry_run:
        return
    runs = LAB / "tool_loop" / "runs" / a.name
    run([PY, "-X", "utf8", "-m", "funcmatch_msvc.run_loop", tgt, runs, "--pairs", spec])
    with open(LAB / "tool_loop" / ("change_level_%s.jsonl" % a.name), "w", encoding="utf-8") as f:
        r = subprocess.run([str(PY), "-X", "utf8", "change_level.py", str(tgt)] + spec.split(","), cwd=HERE,
                           capture_output=True, text=True, encoding="utf-8")
        f.write(r.stdout)
        print(r.stdout)
    graded_names = set()
    for o, n, on, nn in pairs:
        folder = runs / ("pair_%s__%s" % (on, nn))
        only = PAIR_FILES
        for name in (on, nn):
            if name.endswith(tag) and name not in graded_names:
                only += ",names_" + name
                graded_names.add(name)
        run([PY, "-X", "utf8", "grade_run.py", folder, "--side", "heldback", "--experiment", a.name.upper() + "-frozen",
             "--only", only])
    with open(JOURNAL / ("tables_%s.md" % a.name), "w", encoding="utf-8") as f:
        r = subprocess.run([str(PY), "-X", "utf8", "report_tables.py", str(LAB / "tool_loop" / "runs"), a.name],
                           cwd=HERE, capture_output=True, text=True, encoding="utf-8")
        f.write(r.stdout)


if __name__ == "__main__":
    main()
