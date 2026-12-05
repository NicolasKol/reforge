"""
check_strorder.py - Rust pilot check aid: does the Rust emulation of CPython's str hash + frozenset order (pyset.rs)
give the order match.py's T step sees under PYTHONHASHSEED=0? Compares, for every function with at least two distinct
referenced strings, [hash(s) for s in frozenset(s for _, s in f["strs"])] with `tool_loop_rs --strorder`.

    python -X utf8 -B check_strorder.py <rust exe> <x.pkl> [<y.pkl> ...]      (PYTHONHASHSEED=0)
Prints one JSON line per cache; exit 1 on any difference.
"""
import json
import os
import pickle
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    if os.environ.get("PYTHONHASHSEED") != "0":
        sys.exit("set PYTHONHASHSEED=0")
    exe, pkls = sys.argv[1], sys.argv[2:]
    bad = 0
    for p in pkls:
        with open(p, "rb") as f:
            d = pickle.load(f)
        py = {}
        for e, f in d["funcs"].items():
            fs = frozenset(s for _, s in f["strs"])
            if len(fs) >= 2:
                py[e] = [hash(s) for s in fs]
        with tempfile.TemporaryDirectory() as td:
            o = Path(td) / "o.txt"
            subprocess.run([exe, "--strorder", p, str(o)], check=True)
            rs = {}
            for line in o.read_text(encoding="utf-8").splitlines():
                xs = [int(x) for x in line.split()]
                rs[xs[0]] = xs[1:]
        diff = [e for e in set(py) | set(rs) if py.get(e) != rs.get(e)]
        nonascii = sum(1 for f in d["funcs"].values() for _, s in f["strs"] if not s.isascii())
        print(json.dumps({"cache": Path(p).name, "functions_checked": len(py), "differ": len(diff),
                          "first_diffs": [hex(e) for e in sorted(diff)[:5]], "non_ascii_strings": nonascii}))
        bad += len(diff)
        del d
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
