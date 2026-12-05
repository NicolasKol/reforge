"""
history_names.py - part A, step 3: when did each identifier first exist anywhere in OpenTTD's source?

Who calls it: a person, or run_strata.py.
    .venv\\Scripts\\python.exe history_names.py [--jobs 12]
Reads:  <controls>/openttd-history (full clone)
Writes: <controls>/strata/names/snapshots.json      the snapshot commits (date, sha)
        <controls>/strata/names/first_seen.json     {identifier: snapshot index where it first appears}

Snapshots: the last first-parent commit of master before 00:00 UTC on the first day of every month from
the first commit to now, plus the release tags used by the pilot.  Each snapshot's files under src/
(C/C++ sources and headers; src/3rdparty excluded) are lexed with Clang's raw lexer
(`clang -cc1 -dump-raw-tokens`, no preprocessing, so comments and string contents are not identifiers;
identifiers inside inactive #if blocks do count).  Each file version (blob) is lexed once.
An identifier's first-seen date is therefore known to one month: it is absent in snapshot i-1 and
present in snapshot i.  For a cutoff on a month boundary the answer "did the name exist before the
cutoff" is exact up to the lexer and the src/ restriction.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import subprocess
import tempfile
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
REPO = CONTROLS / "openttd-history"
CLANG = next((CONTROLS / "tools" / "llvm").glob("clang+llvm-*")) / "bin" / "clang.exe"
EXT = (".cpp", ".h", ".hpp", ".c", ".cc", ".hxx", ".inc")
TAGS = ("15.2", "15.3", "16.0-RC1")


def git(*args, input=None):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, input=input).stdout


def snapshots():
    first = int(git("log", "--reverse", "--format=%ct", "master").split(b"\n", 1)[0])
    d = dt.datetime.fromtimestamp(first, dt.timezone.utc).replace(day=1, hour=0, minute=0, second=0)
    now = dt.datetime.now(dt.timezone.utc)
    snaps = []
    while d <= now + dt.timedelta(days=31):
        d = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        sha = git("rev-list", "-1", "--first-parent", "--before=" + d.isoformat(), "master").decode().strip()
        if sha and (not snaps or snaps[-1]["sha"] != sha):
            snaps.append({"label": d.date().isoformat(), "boundary_utc": d.isoformat(), "sha": sha})
    for t in TAGS:
        sha = git("rev-list", "-1", t).decode().strip()
        ct = int(git("log", "-1", "--format=%ct", t).decode().strip())
        snaps.append({"label": "tag " + t, "boundary_utc": dt.datetime.fromtimestamp(ct + 1, dt.timezone.utc).isoformat(), "sha": sha, "tag": t})
    snaps.sort(key=lambda s: s["boundary_utc"])
    return snaps


def tree_blobs(sha):
    out = git("ls-tree", "-r", sha, "--", "src").decode("utf-8", "replace")
    res = {}
    for ln in out.splitlines():
        meta, path = ln.split("\t", 1)
        mode, typ, blob = meta.split()
        if typ == "blob" and path.lower().endswith(EXT) and not path.startswith("src/3rdparty/"):
            res[path] = blob
    return res


def lex_blob(job):
    blob, data, ext = job
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as fh:
        fh.write(data)
        name = fh.name
    try:
        r = subprocess.run([str(CLANG), "-cc1", "-x", "c++", "-std=c++20", "-fms-extensions", "-dump-raw-tokens", name],
                           capture_output=True)
        toks = set()
        err_lines = 0
        for ln in r.stderr.decode("utf-8", "replace").splitlines():
            if ln.startswith("raw_identifier "):
                q = ln.find("'")
                toks.add(ln[q + 1:ln.find("'", q + 1)])
            elif "error:" in ln:
                err_lines += 1
        return blob, toks, err_lines
    finally:
        os.unlink(name)


def cat_blobs(blobs):
    """Read many blobs through one `git cat-file --batch` process."""
    p = subprocess.Popen(["git", "-C", str(REPO), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    out = {}
    for b in blobs:
        p.stdin.write((b + "\n").encode())
        p.stdin.flush()
        header = p.stdout.readline().split()
        size = int(header[2])
        out[b] = p.stdout.read(size)
        p.stdout.read(1)
    p.stdin.close()
    p.wait()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    odir = CONTROLS / "strata" / "names"
    odir.mkdir(parents=True, exist_ok=True)
    snaps = snapshots()
    first_seen, seen_blobs = {}, set()
    lex_errors = {"blobs_with_lexer_errors": 0, "blobs": 0}
    for i, s in enumerate(snaps):
        blobs = tree_blobs(s["sha"])
        s["files"] = len(blobs)
        new = {b: p for p, b in blobs.items() if b not in seen_blobs}
        data = cat_blobs(list(new))
        jobs = [(b, data[b], Path(new[b]).suffix) for b in new]
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as ex:
            for blob, toks, errs in ex.map(lex_blob, jobs):
                seen_blobs.add(blob)
                lex_errors["blobs"] += 1
                lex_errors["blobs_with_lexer_errors"] += int(errs > 0)
                for t in toks:
                    if t not in first_seen:
                        first_seen[t] = i
        s["new_blobs"] = len(new)
        if i % 24 == 0:
            print("  %s: %d files, %d new blobs, %d identifiers so far" % (s["label"], len(blobs), len(new), len(first_seen)), flush=True)
    (odir / "snapshots.json").write_text(json.dumps({"snapshots": snaps, "lexer": str(CLANG), "lex_report": lex_errors}, indent=1), encoding="utf-8")
    (odir / "first_seen.json").write_text(json.dumps(first_seen), encoding="utf-8")
    print("%d snapshots, %d blobs lexed, %d identifiers" % (len(snaps), lex_errors["blobs"], len(first_seen)))


if __name__ == "__main__":
    main()
