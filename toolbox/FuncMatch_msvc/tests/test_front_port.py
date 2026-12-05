"""The front end is a verbatim copy of the pinned cd-toolbox addrlib functions.

Needs the source files: set REFORGE_CD_TOOLBOX to a cd-toolbox checkout whose addrlib/cdaddr.py and cdfunc.py
have the pinned sha256.  Skipped when it is not set or the files are another version.
"""
import ast
import hashlib
import os
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parent.parent / "funcmatch_msvc" / "front"
PINS = {"cdaddr.py": ("pe_image.py", "4ba001016b4f031327e69dbd8ca5925d0831b9c0cc2ada213b8135b0d3acf016"),
        "cdfunc.py": ("pe_funcs.py", "bf297b24286b1dee49e3123adcf792b75395aab34ba57112bc2ffb1840ada877")}
LEFT_OUT_METHODS = {"Image": {"identity"}}       # reads one program's version file; the matcher never calls it


def _items(tree):
    out = {}
    for s in tree.body:
        if isinstance(s, (ast.FunctionDef, ast.ClassDef)):
            if isinstance(s, ast.ClassDef) and s.name in LEFT_OUT_METHODS:
                s.body = [m for m in s.body if not (isinstance(m, ast.FunctionDef) and m.name in LEFT_OUT_METHODS[s.name])]
            out[s.name] = ast.dump(s)
        elif isinstance(s, ast.Assign):
            for t in s.targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        out[n.id] = ast.dump(s)
    return out


@pytest.mark.parametrize("source", sorted(PINS))
def test_copied_items_equal_the_pinned_source(source):
    root = os.environ.get("REFORGE_CD_TOOLBOX")
    if not root:
        pytest.skip("REFORGE_CD_TOOLBOX is not set")
    src = Path(root) / "addrlib" / source
    copy, pin = PINS[source]
    if not src.is_file() or hashlib.sha256(src.read_bytes()).hexdigest() != pin:
        pytest.skip("%s is absent or not the pinned version" % src)
    original = _items(ast.parse(src.read_text(encoding="utf-8")))
    copied = _items(ast.parse((FRONT / copy).read_text(encoding="utf-8")))
    assert copied, "nothing was copied"
    wrong = sorted(k for k, v in copied.items() if original.get(k) != v)
    assert not wrong, "items that differ from %s: %s" % (source, wrong)


def test_front_end_names_no_outside_checkout():
    for name in ("baseline.py", "pe_image.py", "pe_funcs.py"):
        text = (FRONT / name).read_text(encoding="utf-8")
        tree = ast.parse(text)
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("insert", "append"):
                seg = ast.get_source_segment(text, n) or ""
                assert "sys.path" not in seg, "%s changes sys.path: %s" % (name, seg)
            if isinstance(n, ast.Attribute) and n.attr == "home":
                raise AssertionError("%s reads a home folder" % name)
