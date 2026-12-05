"""
test_v2_guard.py - regression test for the tool_loop-v2 guard in ident.compute_keys.

    python test_v2_guard.py        (exit code 0 = both checks pass)

The case is the one found on Godot 4.7.2: an RTTI vslot name whose address is not an extracted function start. As
the only bearer of its name it becomes a unique depth-0 key. v1 then looks up that address's function record when it
expands depth 1 and raises KeyError. v2 skips the expansion, keeps the key, and returns.

v1 is read from git (commit 1b510f3, the FINAL freeze of 2026-11-29) where that history is present; without it only
the v2 half runs. v2 is ident.py of this package.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent / "funcmatch_msvc"
V1_COMMIT = "1b510f3"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def func(calls=(), crefs=()):
    return {"calls": list(calls), "crefs": list(crefs), "drefs": [], "strs": [], "vts": [], "icalls": [], "imps": [],
            "n": 3, "toks": ["ret"], "slots": []}


def synthetic():
    # two real functions; 0x3000 is named by a vtable slot but is not a function start
    return {"funcs": {0x1000: func(calls=[(0, 0x2000)]), 0x2000: func()},
            "vnames": {0x3000: [("A::vslot_0", {})]}, "classes": [], "meta": {"image_base": 0x140000000}}


PARAMS = {"routes": ["vslot", "callee", "cref", "only"], "max_depth": 6}


def main():
    sys.path.insert(0, str(PKG))            # v1 imports msvc_demangle by its bare name
    r = subprocess.run(["git", "-C", str(HERE), "show", "%s:workers/tool_loop/ident.py" % V1_COMMIT],
                       capture_output=True, text=True, encoding="utf-8")
    ok = True
    if r.returncode != 0:
        # a tree without the history before the lab rebuild: only the v2 half can be checked
        print("skip v1: commit %s is not in this repository" % V1_COMMIT)
    else:
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "ident_v1.py"
            p1.write_text(r.stdout, encoding="utf-8")
            v1 = load("ident_v1", p1)
            try:
                v1.compute_keys(synthetic(), PARAMS)
                print("FAIL v1: expected KeyError, got no error")
                ok = False
            except KeyError as e:
                print("ok   v1 raises KeyError(%r), as on Godot 4.7.2" % e.args[0])
    v2 = load("ident_v2", PKG / "ident.py")
    keys = v2.compute_keys(synthetic(), PARAMS)
    if 0x3000 in keys and keys[0x3000][0][1] == "vslot" and keys[0x3000][0][2] == 0:
        print("ok   v2 returns; the vslot key on 0x3000 is kept at depth 0 and not expanded")
    else:
        print("FAIL v2: unexpected keys %r" % keys)
        ok = False
    return 0 if ok else 1


def test_v2_guard():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
