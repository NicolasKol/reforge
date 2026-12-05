"""
handover_toolset.py - analyst-only tree for the toolset extension (14.44 builds, 16.0-RC1, incremental LTCG).

    python handover_toolset.py
Writes  <lab>\\..\\openttd_analyst_toolsets\\<release>_<config>-msvc<toolset>\\target.exe
        baseline_claims\\<same name>.jsonl, MANIFEST.json
The original analyst tree (openttd_analyst, 14.51 builds of 15.2/15.3) is left as it is; another session
develops against it.  Folder names here always carry the toolset, also for 14.51 (16.0-RC1_P-msvc14.51).
"""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from targets.lab import lab

LAB = lab("openttd")
AN = LAB.parent / "openttd_analyst_toolsets"
OLD_TREE = {"15.2_P", "15.2_noltcg", "15.2_noicf", "15.2_Od", "15.3_P", "15.3_noltcg", "15.3_noicf", "15.3_Od"}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    AN.mkdir(exist_ok=True)
    (AN / "baseline_claims").mkdir(exist_ok=True)
    man = {"layout": "one folder per <release>_<config>-msvc<toolset>, each holding target.exe only", "executables": []}
    for d in sorted((LAB / "analyst").iterdir()):
        exe = d / "target.exe"
        if d.name in OLD_TREE or not exe.is_file():
            continue
        name = d.name if "-msvc" in d.name else d.name + "-msvc14.51"
        dst = AN / name
        dst.mkdir(exist_ok=True)
        for old in dst.iterdir():
            old.unlink()
        shutil.copyfile(exe, dst / "target.exe")
        rel, cfg = d.name.split("_", 1)
        man["executables"].append({"folder": name, "release": rel, "config": cfg.split("-msvc")[0],
                                   "toolset": cfg.split("-msvc")[1] if "-msvc" in cfg else "14.51",
                                   "sha256": sha(dst / "target.exe"), "bytes": (dst / "target.exe").stat().st_size})
        cl = LAB / "claims" / d.name / "claims.jsonl"
        if cl.is_file():
            shutil.copyfile(cl, AN / "baseline_claims" / (name + ".jsonl"))
    (AN / "MANIFEST.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    print("wrote", AN, len(man["executables"]), "executables")


if __name__ == "__main__":
    sys.exit(main())
