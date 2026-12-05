"""
analyst_freeze.py - the Godot analyst tree is frozen (coordinator 2026-12-02 ~08:25): "The analyst copies are now
evidence for the transfer test ... Make the restart skip publish when the published hashes already match
MANIFEST.json, and refuse loudly if they don't. Never write into godot_analyst again without my word."

    python analyst_freeze.py snapshot     write <lab>/truth/analyst_freeze.json (every file in godot_analyst + sha256)
    python analyst_freeze.py check        exit 0 if the tree matches the snapshot and MANIFEST.json, 9 otherwise

The snapshot lives on the truth side.  While it exists:
  * publish_godot.py writes nothing: it checks and exits 0 on a match, 9 (logged as a note) on any difference;
  * grade_godot.py appends its consultation log to <lab>/truth/grader_log_analyst_frozen.jsonl instead of
    godot_analyst/GRADER_LOG.jsonl.
Removing the snapshot (on the coordinator's word) lifts the freeze.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

from oracle_pdb.project import godot_compat as gc  # noqa: I001

LAB, AN = gc.LAB, gc.ANALYST
FREEZE = LAB / "truth" / "analyst_freeze.json"


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def tree():
    return {str(p.relative_to(AN)).replace("\\", "/"): {"sha256": sha(p), "bytes": p.stat().st_size}
            for p in sorted(AN.rglob("*")) if p.is_file()}


def active():
    return FREEZE.is_file()


def check():
    """(ok, problems): the tree equals the snapshot, and every file MANIFEST.json lists has its listed hash."""
    snap = json.loads(FREEZE.read_text(encoding="utf-8"))["files"]
    now = tree()
    problems = []
    for k in sorted(set(snap) | set(now)):
        if k not in now:
            problems.append("missing: %s" % k)
        elif k not in snap:
            problems.append("new file: %s" % k)
        elif now[k]["sha256"] != snap[k]["sha256"]:
            problems.append("changed: %s" % k)
    man = json.loads((AN / "MANIFEST.json").read_text(encoding="utf-8")) if (AN / "MANIFEST.json").is_file() else {}
    for f in man.get("files", []):
        if now.get(f["path"], {}).get("sha256") != f["sha256"]:
            problems.append("differs from MANIFEST.json: %s" % f["path"])
    return not problems, problems


def log_note(problems):
    with open(LAB / "truth" / "overnight_godot.log", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "note",
                             "what": "ANALYST TREE DIFFERS FROM ITS FROZEN SNAPSHOT: publish refused, nothing written",
                             "problems": problems[:50]}) + "\n")


def main(argv):
    if argv[:1] == ["snapshot"]:
        if FREEZE.is_file():
            raise SystemExit("snapshot exists already: %s" % FREEZE)
        FREEZE.write_text(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": "coordinator",
                                      "why": "analyst copies are evidence for the transfer test; no writes into "
                                             "godot_analyst without the coordinator's word", "files": tree()}, indent=1),
                          encoding="utf-8")
        print("frozen:", FREEZE)
        return 0
    ok, problems = check()
    print("analyst tree matches its frozen snapshot" if ok else "ANALYST TREE DIFFERS: %s" % problems)
    return 0 if ok else 9


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
