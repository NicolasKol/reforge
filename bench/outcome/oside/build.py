"""Snapshot one lab build into the outcome tree, so a rebuild in the shared tree cannot
change files under a running experiment.

analyst side:  outcome/build/<id>/template/   run folder: target.exe + game data, no PDB
truth side:    outcome/truth/<id>/            openttd.pdb, openttd.exe, openttd.map, receipt

<id> = <release>_<config>_<first 12 hex of the exe sha256>. Every copied file is checked
against the sha256 the pilot's build receipt recorded; a mismatch stops the snapshot.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from targets.lab import lab_root
CORPUS = lab_root()
OUT = CORPUS / "outcome"
GS_SRC = Path(__file__).resolve().parent / "gs" / "OutcomePlayer"

SKIP_TEMPLATE = {"save", "screenshot", "openttd.cfg", "smoke.log", "openttd.exe",
                 "secrets.cfg", "private.cfg", "favs.cfg", "hs.dat", "windows.cfg"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def build_id(release: str, config: str) -> str:
    receipt = json.loads((CORPUS / "openttd" / "truth" / release / config / "build_receipt.json").read_text())
    return f"{release}_{config}_{receipt['artifacts']['exe']['sha256'][:12]}"


def snapshot(release: str, config: str, force: bool = False) -> dict:
    tdir = CORPUS / "openttd" / "truth" / release / config
    receipt = json.loads((tdir / "build_receipt.json").read_text())
    art = receipt["artifacts"]
    bid = f"{release}_{config}_{art['exe']['sha256'][:12]}"
    bdir, trdir = OUT / "build" / bid, OUT / "truth" / bid
    done = bdir / "snapshot.json"
    if done.exists() and not force:
        return json.loads(done.read_text())

    analyst_exe = CORPUS / "openttd_analyst" / f"{release}_{config}" / "target.exe"
    run_src = CORPUS / "openttd" / "run" / release / config
    checks = {}
    for label, p, want in [("analyst_exe", analyst_exe, art["exe"]["sha256"]),
                           ("run_exe", run_src / "openttd.exe", art["exe"]["sha256"]),
                           ("truth_exe", tdir / "openttd.exe", art["exe"]["sha256"]),
                           ("pdb", tdir / "openttd.pdb", art["pdb"]["sha256"]),
                           ("map", tdir / "openttd.map", art["map"]["sha256"])]:
        got = sha256(p)
        checks[label] = {"path": str(p), "sha256": got, "receipt": want, "equal": got == want}
        if got != want:
            raise SystemExit(f"snapshot refused: {label} {p} sha256 {got} != receipt {want} "
                             "(build in progress or stale receipt)")

    tmpl = bdir / "template"
    if tmpl.exists():
        shutil.rmtree(tmpl)
    tmpl.mkdir(parents=True)
    for item in run_src.iterdir():
        if item.name in SKIP_TEMPLATE:
            continue
        if item.is_dir():
            shutil.copytree(item, tmpl / item.name)
        else:
            shutil.copy2(item, tmpl / item.name)
    shutil.copy2(analyst_exe, tmpl / "target.exe")
    shutil.copytree(GS_SRC, tmpl / "game" / "OutcomePlayer", dirs_exist_ok=True)

    trdir.mkdir(parents=True, exist_ok=True)
    for name in ("openttd.pdb", "openttd.exe", "openttd.map", "build_receipt.json"):
        shutil.copy2(tdir / name, trdir / name)

    info = {"build_id": bid, "release": release, "config": config,
            "exe_sha256": art["exe"]["sha256"], "pdb_sha256": art["pdb"]["sha256"],
            "template": str(tmpl), "truth_dir": str(trdir), "checks": checks}
    bdir.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps(info, indent=1))
    (trdir / "snapshot.json").write_text(json.dumps(info, indent=1))
    return info


if __name__ == "__main__":
    import sys
    print(json.dumps(snapshot(sys.argv[1], sys.argv[2], force="--force" in sys.argv), indent=1))
