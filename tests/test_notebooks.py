"""The thesis notebooks: their imports of our own modules resolve.

The notebooks under bench/reports are records with stored outputs; no notebook is executed.  Each import of a
repo module in a code cell is resolved statically, and an import from the layout before the rebuild fails.
"""
import ast
import json
from pathlib import Path

import pytest

from tests.test_imports_resolve import defined, find, our_top_names

REPO = Path(__file__).resolve().parent.parent
NOTEBOOKS = sorted(p.relative_to(REPO).as_posix() for p in (REPO / "bench" / "reports").rglob("*.ipynb"))


@pytest.mark.parametrize("nb_path", NOTEBOOKS)
def test_imports_resolve(nb_path):
    names = our_top_names()
    nb = json.loads((REPO / nb_path).read_text(encoding="utf-8"))
    problems = []
    for i, c in enumerate(nb["cells"]):
        if c["cell_type"] != "code":
            continue
        code = "\n".join(l if not l.lstrip().startswith(("%", "!")) else "" for l in "".join(c["source"]).split("\n"))
        try:
            tree = ast.parse(code)
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                if n.module.split(".")[0] in ("data", "workers", "app"):
                    problems.append("cell %d: from %s (old layout)" % (i, n.module))
                    continue
                target = find(n.module, names)
                if target is False:
                    problems.append("cell %d: from %s: no such module" % (i, n.module))
                elif target is not None:
                    have = defined(target)
                    for a in n.names:
                        if have is not None and a.name != "*" and a.name not in have:
                            problems.append("cell %d: from %s import %s: not defined there" % (i, n.module, a.name))
    assert not problems, "\n".join(problems)
