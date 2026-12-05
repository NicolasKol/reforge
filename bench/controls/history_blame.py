"""
history_blame.py - part A, step 2: for every source file that holds a function at a tag, the commit and
author date of each line (git blame), and for every path its creation date (git log with rename
detection).  Both are git's own line and rename tracking; nothing here parses C++.

Who calls it: a person, or run_strata.py.
    .venv\\Scripts\\python.exe history_blame.py --tag 15.3 [--jobs 12]
Reads:  <controls>/openttd-history (full clone), <controls>/strata/<tag>/functions.jsonl
Writes: <controls>/strata/<tag>/blame.json        {file: {"commits": {sha: [author_time, committer_time]},
                                                           "lines": [sha index per line, 1-based order]}}
        <controls>/strata/<tag>/file_created.json {path at tag: {"author_time", "commit", "created_as"}}

Blame flags: -w (ignore whitespace-only changes), -M (moves within a file), -C (code moved or copied
from other files changed in the same commit).  A line keeps the date of the commit that last wrote it;
a pure re-indentation does not count, a reformatting that changes tokens does.  Author time is used
because it is the earliest time the code can have existed; a cherry-pick onto a release branch keeps it.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
REPO = CONTROLS / "openttd-history"


def blame(job):
    tag, path = job
    r = subprocess.run(["git", "-C", str(REPO), "blame", "--porcelain", "-w", "-M", "-C", tag, "--", path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return path, None, r.stderr.strip()[:300]
    commits, order, lines = {}, [], []
    cur = None
    for ln in r.stdout.splitlines():
        if ln.startswith("\t"):
            lines.append(cur)
            continue
        parts = ln.split(" ")
        if len(parts[0]) == 40 and all(c in "0123456789abcdef" for c in parts[0]) and len(parts) >= 3:
            cur = parts[0]
            if cur not in commits:
                commits[cur] = {"at": None, "ct": None, "file": None}
                order.append(cur)
        elif parts[0] == "author-time":
            commits[cur]["at"] = int(parts[1])
        elif parts[0] == "committer-time":
            commits[cur]["ct"] = int(parts[1])
        elif parts[0] == "filename":
            commits[cur]["file"] = ln[len("filename "):]
    idx = {s: i for i, s in enumerate(order)}
    return path, {"commits": [[s, commits[s]["at"], commits[s]["ct"], commits[s]["file"]] for s in order],
                  "lines": [idx[s] for s in lines]}, None


def file_creation(tag):
    """Walk the tag's history oldest first; 'A' creates a path, 'R' carries the creation over to the new name."""
    r = subprocess.run(["git", "-C", str(REPO), "log", tag, "--reverse", "-M", "--diff-filter=AR", "--name-status",
                        "--format=C %H %at"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    created = {}
    cur = None
    for ln in r.stdout.splitlines():
        if ln.startswith("C "):
            _, sha, at = ln.split(" ")
            cur = (sha, int(at))
        elif ln and ln[0] in "AR" and cur:
            parts = ln.split("\t")
            if parts[0] == "A":
                created.setdefault(parts[1], {"author_time": cur[1], "commit": cur[0], "created_as": parts[1]})
            else:
                old, new = parts[1], parts[2]
                created[new] = created.get(old, {"author_time": cur[1], "commit": cur[0], "created_as": old})
    return created


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    sdir = CONTROLS / "strata" / a.tag
    files = sorted({json.loads(l)["file"] for l in open(sdir / "functions.jsonl", encoding="utf-8")})
    out, failed = {}, {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as ex:
        for i, (path, res, err) in enumerate(ex.map(blame, [(a.tag, f) for f in files])):
            if res is None:
                failed[path] = err
            else:
                out[path] = res
            if (i + 1) % 200 == 0:
                print("  blamed %d/%d" % (i + 1, len(files)), flush=True)
    (sdir / "blame.json").write_text(json.dumps({"tag": a.tag, "flags": "-w -M -C", "files": out, "failed": failed}), encoding="utf-8")
    fc = file_creation(a.tag)
    (sdir / "file_created.json").write_text(json.dumps({k: fc.get(k) for k in files}, indent=0), encoding="utf-8")
    print("%s: blamed %d files, %d failed; creation dates for %d of %d files" % (
        a.tag, len(out), len(failed), sum(1 for k in files if k in fc), len(files)))


if __name__ == "__main__":
    main()
