"""
grade_godot.py - the grading command for the Godot stand-in, for tool developers.

    python -X utf8 grade_godot.py grade <claims.jsonl> [--json]

It is the OpenTTD pilot's grade_pilot.py, run unchanged on the Godot truth tree:
  * same claim kinds (function_start with optional attrs.extent_end -> also function_extent, function_name,
    function_pair, data_pair), same rules, same minimum group size (grade_pilot.MIN_GROUP = 25), aggregates
    only, per-claim detail kept on the truth side (<lab>/truth/<rel>/<cfg>/grading/<stamp>/);
  * every consultation is logged to lab-corpus/godot_analyst/GRADER_LOG.jsonl and the truth log
    <lab>/truth/grader_log.jsonl (grade_pilot.ANALYST_LOG is pointed at the Godot analyst tree);
  * the pilot's second, "loose" identity for pairs across releases (identity_pilot) is NOT available: it reads
    OpenTTD's source layout and the recall-controls function table.  A stub returns no identity, so
    function_pair claims between 4.7.1 and 4.7.2 get the strict grade only (decorated name, else qualified
    name); renamed or re-signatured functions grade NO_COUNTERPART, as on OpenTTD 15.3 -> 16.0-RC1.
  * --dev-detail is refused for every Godot pair (no truth/dev_pairs.json): Godot is the held-out project.
Godot's ground truth (PDB, map, oracle, grades) never leaves <lab>/truth; see godot_analyst\\README.md.
"""
from __future__ import annotations

from oracle_pdb.project import godot_compat as gc  # noqa: I001  (first: points the pilot modules at the Godot lab)

import sys
import types

_stub = types.ModuleType("identity_pilot")
_stub.__doc__ = "stub for the Godot corpus: no second identity (see grade_godot.py)"
_stub.load = lambda *a, **k: None
sys.modules["identity_pilot"] = _stub

from funcjudge_msvc import grade_pilot as gp  # noqa: E402  (unchanged)

gp.ANALYST_LOG = gc.ANALYST / "GRADER_LOG.jsonl"
from bench.lab.godot import analyst_freeze  # noqa: E402
if analyst_freeze.active():                          # coordinator 2026-12-02 ~08:25: no writes into godot_analyst
    gp.ANALYST_LOG = gc.LAB / "truth" / "grader_log_analyst_frozen.jsonl"
assert gp.MIN_GROUP == 25

# ---- packed truth (coordinator 2026-11-30): a build whose truth folder was packed into truth_archive.zip is
# graded from a fresh unpack of that archive, never from a leftover copy. The archive's sha256 and every
# member's sha256 are checked against the receipt while unpacking (truth_archive.extract); the unpack goes to
# <lab>/_grade_scratch/<stamp>/ and is removed afterwards; the grading outputs (grading/<stamp>/) are moved
# back next to the archive. Unpacked builds are graded in place, as before.
import json  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from targets.binary.pe_x64_msvc.godot import diskgate  # noqa: E402
from bench.lab.godot import truth_archive  # noqa: E402

SCRATCH_ROOT = gc.LAB / "_grade_scratch"
_orig_find_build = gp.find_build
_redirect = {}            # real truth folder -> scratch copy


def _find_build(sha):
    hit = _orig_find_build(sha)
    if hit and hit[2] in _redirect:
        return hit[0], hit[1], _redirect[hit[2]]
    return hit


gp.find_build = _find_build


def _needed_builds(claims_path):
    shas = set()
    for x in Path(claims_path).read_text(encoding="utf-8").splitlines():
        if x.strip():
            c = json.loads(x)
            shas.add(c.get("binary_sha256"))
            shas.add(((c.get("attrs") or {}).get("counterpart") or {}).get("binary_sha256"))
    return [h for h in (_orig_find_build(s) for s in shas if s) if h]


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    hold = gc.LAB / "truth" / "grade_hold.json"
    if hold.is_file():          # oracle-foldfix 2026-12-02 ~13:10: no Godot grade until its equivalence suite has passed
        with open(gc.LAB / "truth" / "overnight_godot.log", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "grade_held", "argv": argv,
                                "what": "grade_godot not run: truth/grade_hold.json present"}) + "\n")
        print("grading held: %s present; nothing graded" % hold, flush=True)
        return 10
    if SCRATCH_ROOT.exists():                       # a leftover from an interrupted run is never reused
        shutil.rmtree(SCRATCH_ROOT)
    packed = []
    if len(argv) >= 2 and argv[0] == "grade" and Path(argv[1]).is_file():
        packed = [h for h in _needed_builds(argv[1]) if truth_archive.is_packed(h[2])]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if packed:
        need = sum(json.loads((h[2] / "build_receipt.json").read_text(encoding="utf-8"))["truth_archive"]["unpacked_bytes"]
                   for h in packed)
        drv = diskgate.drive_of(SCRATCH_ROOT)
        pol = diskgate.policy()
        free = diskgate.free_bytes(drv)
        if drv not in pol["approved_drives"] or free - need < pol["floors_gb"].get(drv, 20) * diskgate.GB:
            raise SystemExit("not enough approved space to unpack truth for grading: need %.2f GB on %s, free %.2f GB"
                             % (need / diskgate.GB, drv, free / diskgate.GB))
        for rel, cfg, tdir in packed:
            dest = SCRATCH_ROOT / stamp / "truth" / rel / cfg
            truth_archive.extract(tdir, dest)
            _redirect[tdir] = dest
    try:
        return gp.main(argv)
    finally:
        for real, tmp in _redirect.items():
            g = tmp / "grading"
            if g.is_dir():
                for d in g.iterdir():
                    (real / "grading").mkdir(exist_ok=True)
                    shutil.move(str(d), str(real / "grading" / d.name))
        _redirect.clear()
        if SCRATCH_ROOT.exists():
            shutil.rmtree(SCRATCH_ROOT)


if __name__ == "__main__":
    sys.exit(main())
