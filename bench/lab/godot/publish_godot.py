"""
publish_godot.py - publish the Godot analyst tree: stripped executables and analyst-side outputs only.

    python publish_godot.py

Writes lab-corpus/godot_analyst\\:
  <rel>_<cfgdir>\\target.exe          byte copy of the linked executable (the PDB and map are not copied)
  baseline_claims\\<rel>_<cfgdir>.jsonl  claims of the existing generic tools, computed from target.exe alone
  baseline_claims\\pairs_<old>_<new>_<cfgdir>.jsonl   vslot-name pair claims (claims_pairs_godot.py)
  README.md, MANIFEST.json (sha256 and size of every file), GRADER_LOG.jsonl (appended by grade_godot.py)
Guards (the publish stops on any failure):
  * every target.exe has the sha256 its build receipt recorded for the linked executable;
  * nothing named *.pdb, *.map, *.ipdb, *.iobj, oracle*, truth*, grades*, crosscheck* is in the tree;
  * the CodeView record of every exe names its PDB without a directory (/PDBALTPATH:%_PDB%).
"""
from __future__ import annotations

from oracle_pdb.project import godot_compat as gc  # noqa: I001

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from oracle_pdb import pe_min  # noqa: E402
from bench.lab.godot import claims_pairs_godot  # noqa: E402

LAB, AN = gc.LAB, gc.ANALYST
FORBIDDEN = re.compile(r"(\.pdb|\.map|\.ipdb|\.iobj)$|^(oracle|truth|grades|crosscheck)", re.I)


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    from bench.lab.godot import analyst_freeze                            # coordinator 2026-12-02 ~08:25: the analyst tree is frozen evidence
    if analyst_freeze.active():
        ok, problems = analyst_freeze.check()
        if ok:
            print("analyst tree frozen (truth/analyst_freeze.json): hashes match the snapshot and MANIFEST.json; nothing written")
            return
        analyst_freeze.log_note(problems)
        print("ANALYST TREE DIFFERS FROM ITS FROZEN SNAPSHOT; publish refused, nothing written: %s" % problems, flush=True)
        raise SystemExit(9)
    AN.mkdir(exist_ok=True)
    (AN / "baseline_claims").mkdir(exist_ok=True)
    pub = []
    for rd in sorted((LAB / "truth").iterdir(), key=lambda p: p.name):
        if not rd.is_dir() or not re.match(r"^\d+\.\d+", rd.name):
            continue
        for cd in sorted(rd.iterdir()):
            r = cd / "build_receipt.json"
            if not r.is_file():
                continue
            rec = json.loads(r.read_text(encoding="utf-8"))
            if rec.get("status") != "SUCCESS":
                continue
            name = "%s_%s" % (rd.name, cd.name)
            src = LAB / "analyst" / name / "target.exe"
            if sha(src) != rec["artifacts"]["exe"]["sha256"]:
                raise SystemExit("analyst copy %s differs from the receipt's executable" % src)
            rsds = pe_min.PE(src).rsds()
            pdbname = rsds[0]["path"] if rsds else None
            if pdbname and ("\\" in pdbname or "/" in pdbname):
                raise SystemExit("%s names its PDB with a directory: %s" % (src, pdbname))
            (AN / name).mkdir(exist_ok=True)
            shutil.copyfile(src, AN / name / "target.exe")
            cl = LAB / "claims" / name / "claims.jsonl"
            if cl.is_file():
                shutil.copyfile(cl, AN / "baseline_claims" / (name + ".jsonl"))
            pub.append({"folder": name, "release": rd.name, "config": cd.name.split("_")[0], "target": rec["job"]["target"],
                        "toolset": rec["toolchain"]["msvc_toolset_version"], "pdb_name_in_exe": pdbname,
                        # as in openttd_analyst_toolsets/MANIFEST.json (added 2026-12-01 for the coordinator's tools)
                        "sha256": rec["artifacts"]["exe"]["sha256"], "bytes": (AN / name / "target.exe").stat().st_size})
    rels = sorted({p["release"] for p in pub}, key=lambda s: [int(x) for x in s.split(".")])
    for cfg in sorted({p["folder"].split("_", 1)[1] for p in pub}):
        have = [r for r in rels if (AN / "baseline_claims" / ("%s_%s.jsonl" % (r, cfg))).is_file()]
        if len(have) >= 2:
            o, n = have[-2], have[-1]
            claims_pairs_godot.main(AN / "baseline_claims" / ("%s_%s.jsonl" % (o, cfg)), AN / "baseline_claims" / ("%s_%s.jsonl" % (n, cfg)),
                                    AN / "baseline_claims" / ("pairs_%s_%s_%s.jsonl" % (o, n, cfg)))
    bad = [p for p in AN.rglob("*") if p.is_file() and FORBIDDEN.search(p.name)]
    if bad:
        raise SystemExit("forbidden files in the analyst tree: %s" % bad)
    files = []
    for p in sorted(AN.rglob("*")):
        if p.is_file() and p.name not in ("MANIFEST.json", "GRADER_LOG.jsonl"):
            files.append({"path": str(p.relative_to(AN)).replace("\\", "/"), "sha256": sha(p), "bytes": p.stat().st_size})
    pairs = sorted(str(p.relative_to(AN)).replace("\\", "/") for p in (AN / "baseline_claims").glob("pairs_*.jsonl"))
    (AN / "MANIFEST.json").write_text(json.dumps({"layout": "one folder per <release>_<config>_<target>[-msvc<toolset>], each holding "
                                                            "target.exe only; target: editor or tmpl (export template)",
                                                  "executables": pub, "pair_claims": pairs, "files": files,
                                                  "excluded_from_hashing": ["MANIFEST.json", "GRADER_LOG.jsonl (append-only log)"]},
                                                 indent=1), encoding="utf-8")
    print("published %d executables, %d files" % (len(pub), len(files)))


if __name__ == "__main__":
    sys.exit(main())
