"""
rename_apply.py - part B, step 2: rewrite the renamed lab's source tree with one mapping.

Who calls it: a person, after rename_collect.py.
    .venv\\Scripts\\python.exe rename_apply.py --mapping <controls>/renamed/15.3/mapping_neutral.json
Reads:  the mapping (old spelling -> new spelling)
Writes: <controls>/lab_renm/src/openttd-15.3/src/**  (C/C++ files of OpenTTD's own code, in place, in my
        worktree), <controls>/renamed/15.3/apply_report.json

Every identifier token is located with Clang's raw lexer (`clang -cc1 -dump-raw-tokens`, which reports
line and column of each token and never sees inside comments or string literals) and replaced if its
spelling is in the mapping.  Tokens on `#include` and `#pragma` lines are left alone.  Only files under
src/ outside src/3rdparty are touched.  The worktree is reset to the tag first, so the result depends only
on the mapping.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import subprocess
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
CLANG = next((CONTROLS / "tools" / "llvm").glob("clang+llvm-*")) / "bin" / "clang.exe"
TREE = CONTROLS / os.environ.get("REFORGE_RENAME_LAB", "lab_renm") / "src" / "openttd-15.3"   # lab_renm unless overridden
EXT = (".cpp", ".h", ".hpp", ".c", ".hxx", ".inc")


def tokens(path):
    r = subprocess.run([str(CLANG), "-cc1", "-x", "c++", "-std=c++20", "-fms-extensions", "-dump-raw-tokens", str(path)], capture_output=True)
    out = []
    for ln in r.stderr.decode("utf-8", "replace").splitlines():
        if ln.startswith("raw_identifier "):
            q = ln.find("'")
            sp = ln[q + 1:ln.find("'", q + 1)]
            loc = ln[ln.find("Loc=<") + 5:ln.find(">", ln.find("Loc=<"))]
            _, line, col = loc.rsplit(":", 2)
            out.append((int(line), int(col), sp))
    return out


def rewrite(job):
    path, mapping = job
    toks = tokens(path)
    data = path.read_bytes()
    lines = data.split(b"\n")
    by_line = collections.defaultdict(list)
    n = 0
    for line, col, sp in toks:
        if sp in mapping:
            by_line[line].append((col, sp))
    for line, items in by_line.items():
        raw = lines[line - 1]
        if raw.lstrip().startswith(b"#") and raw.lstrip()[1:].lstrip().startswith((b"include", b"pragma")):
            continue
        for col, sp in sorted(items, reverse=True):
            b = sp.encode()
            i = col - 1
            assert raw[i:i + len(b)] == b, (path, line, col, sp, raw[i:i + len(b)])
            raw = raw[:i] + mapping[sp].encode() + raw[i + len(b):]
            n += 1
        lines[line - 1] = raw
    if n:
        path.write_bytes(b"\n".join(lines))
    return str(path.relative_to(TREE)).replace("\\", "/"), n, len(toks)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    mapping = json.loads(Path(a.mapping).read_text(encoding="utf-8"))
    subprocess.run(["git", "-C", str(TREE), "checkout", "-q", "--", "."], check=True)
    files = [p for p in (TREE / "src").rglob("*") if p.is_file() and p.suffix.lower() in EXT and "3rdparty" not in p.relative_to(TREE).parts]
    rep = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as ex:
        for rel, n, nt in ex.map(rewrite, [(p, mapping) for p in files]):
            rep[rel] = {"replaced": n, "identifier_tokens": nt}
    tot = sum(v["replaced"] for v in rep.values())
    out = {"mapping": a.mapping, "mapping_size": len(mapping), "files": len(rep), "files_changed": sum(1 for v in rep.values() if v["replaced"]),
           "tokens_replaced": tot, "identifier_tokens": sum(v["identifier_tokens"] for v in rep.values()), "per_file": rep}
    (CONTROLS / "renamed" / "15.3" / ("apply_report_%s.json" % Path(a.mapping).stem)).write_text(json.dumps(out, indent=0), encoding="utf-8")
    print("%d files, %d changed, %d of %d identifier tokens replaced" % (out["files"], out["files_changed"], tot, out["identifier_tokens"]))


if __name__ == "__main__":
    main()
