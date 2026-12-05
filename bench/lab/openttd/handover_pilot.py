"""
handover_pilot.py - build the analyst-only folder for the next sessions.

    python handover_pilot.py
Writes  <lab>\\..\\openttd_analyst\\          (a sibling of the truth tree, nothing from truth/, src/ or builds/)
          <rel>_<cfg>\\target.exe            byte copies of the analyst copies
          baseline_claims\\<rel>_<cfg>.jsonl   what the existing generic tools claim (analyst-side output only)
          sample_claims.jsonl                a small mixed claims file to try the grading command on
          MANIFEST.json                      sha256 of every executable, release and configuration label
The README is written by hand (README.md in the same folder).
"""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from targets.lab import lab

LAB = lab("openttd")
AN = LAB.parent / "openttd_analyst"


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    AN.mkdir(exist_ok=True)
    (AN / "baseline_claims").mkdir(exist_ok=True)
    man = {"layout": "one folder per <release>_<config>, each holding target.exe only", "executables": []}
    for d in sorted((LAB / "analyst").iterdir()):
        exe = d / "target.exe"
        if not exe.is_file():
            continue
        dst = AN / d.name
        dst.mkdir(exist_ok=True)
        for old in dst.iterdir():
            old.unlink()
        shutil.copyfile(exe, dst / "target.exe")
        rel, cfg = d.name.split("_", 1)
        man["executables"].append({"folder": d.name, "release": rel, "config": cfg, "sha256": sha(dst / "target.exe"),
                                   "bytes": (dst / "target.exe").stat().st_size})
        cl = LAB / "claims" / d.name / "claims.jsonl"
        if cl.is_file():
            shutil.copyfile(cl, AN / "baseline_claims" / (d.name + ".jsonl"))
    # sample: 40 baseline vslot names, 40 starts, and 4 plain-name claims (two plausible, two nonsense)
    src = AN / "baseline_claims" / "15.3_P.jsonl"
    if src.is_file():
        lines = [json.loads(x) for x in src.read_text(encoding="utf-8").splitlines()]
        names = [c for c in lines if c["kind"] == "function_name"][:40]
        starts = [c for c in lines if c["kind"] == "function_start"][::500][:40]
        s = names[0]["binary_sha256"]
        plain = [{"binary_sha256": s, "kind": "function_name", "address": starts[i]["address"], "value": v, "route": "sample:plain",
                  "attrs": {}} for i, v in enumerate(["main", "WinMain", "Vehicle::OnNewDay", "NotARealFunction"])]
        with open(AN / "sample_claims.jsonl", "w", encoding="utf-8") as f:
            for c in names + starts + plain:
                f.write(json.dumps(c) + "\n")
    (AN / "MANIFEST.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    print("wrote", AN, len(man["executables"]), "executables")


if __name__ == "__main__":
    sys.exit(main())
