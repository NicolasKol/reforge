"""The toolbox never sees truth.

Static: no file under toolbox/ imports a package of the oracles, the bench, the adapters or the targets, and no
string in it names a truth location or a debug-information file.
Runtime: importing a tool opens and imports nothing outside its own folder and the interpreter.
Rust: the crate has no path dependency outside its folder.
"""
import ast
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOLBOX = REPO / "toolbox"
TOOLS = sorted(p for p in TOOLBOX.iterdir() if p.is_dir()) if TOOLBOX.is_dir() else []
SECTIONS = ("oracles", "bench", "adapters", "targets", "tests")
# roots whose sub-folders are importable by their own name
NAME_ROOTS = ("oracles", "adapters/ghidra_decompile", "bench/FuncJudge_msvc", "bench/FuncJudge_gcc",
              "bench/NameJudge", "bench/FuncTier_gcc")
TRUTH_WORDS = ("truth", ".pdb", ".map", "oracle_functions", "grader_log", "dwarf")


def forbidden_names():
    names = set(SECTIONS)
    for root in NAME_ROOTS:
        d = REPO / root
        if d.is_dir():
            names |= {p.name for p in d.iterdir() if p.is_dir() and (p / "__init__.py").is_file()}
            names |= {p.stem for p in d.glob("*.py")}
    return names


def py_files(tool):
    return sorted(p for p in tool.rglob("*.py") if "target" not in p.parts and ".venv" not in p.parts)


def test_there_are_tools():
    if not TOOLS:
        pytest.skip("toolbox/ not populated yet")
    assert all(py_files(t) for t in TOOLS)


@pytest.mark.parametrize("tool", TOOLS, ids=[t.name for t in TOOLS])
def test_no_import_of_truth_side(tool):
    bad = forbidden_names()
    hits = []
    for p in py_files(tool):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            mods = []
            if isinstance(n, ast.Import):
                mods = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                mods = [n.module]
            for m in mods:
                if m.split(".")[0] in bad:
                    hits.append("%s:%d imports %s" % (p.relative_to(REPO).as_posix(), n.lineno, m))
    assert not hits, "\n".join(hits)


@pytest.mark.parametrize("tool", TOOLS, ids=[t.name for t in TOOLS])
def test_no_string_names_truth(tool):
    allowed = {}
    allow_file = tool / "tests" / "truth_words_allowed.json"
    if allow_file.is_file():
        import json
        allowed = json.loads(allow_file.read_text(encoding="utf-8"))
    hits = []
    for p in py_files(tool):
        if "tests" in p.relative_to(tool).parts:
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        docstrings = set()
        for n in ast.walk(tree):
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body \
                    and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant):
                docstrings.add(id(n.body[0].value))
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings:
                low = n.value.lower()
                for w in TRUTH_WORDS:
                    if w in low and w not in allowed.get(p.relative_to(tool).as_posix(), []):
                        hits.append("%s:%d string contains %r" % (p.relative_to(REPO).as_posix(), n.lineno, w))
    assert not hits, "\n".join(hits)


AUDIT = r"""
import sys, os
tool, repo = sys.argv[1], sys.argv[2]
tool_n, repo_n = os.path.normcase(os.path.abspath(tool)), os.path.normcase(os.path.abspath(repo))
bad = []
def hook(event, args):
    if event in ("open", "import"):
        target = args[0] if event == "open" else (args[1] if len(args) > 1 and args[1] else None)
        if isinstance(target, (str, bytes, os.PathLike)):
            t = os.path.normcase(os.path.abspath(os.fsdecode(target)))
            if t.startswith(repo_n + os.sep) and not t.startswith(tool_n + os.sep):
                bad.append("%s %s" % (event, t))
sys.addaudithook(hook)
sys.path.insert(0, tool)
import importlib
missing = None
for name in sys.argv[3:]:
    try:
        importlib.import_module(name)
    except ImportError as e:
        if e.name and e.name.split(".")[0] not in name:
            missing = e.name          # a third-party package that is not installed here
            break
        raise
print("MISSING " + missing if missing else ("BAD\n" + "\n".join(bad) if bad else "CLEAN"))
"""


@pytest.mark.parametrize("tool", TOOLS, ids=[t.name for t in TOOLS])
def test_import_touches_nothing_outside_the_tool(tool):
    pkgs = [p.name for p in tool.iterdir() if p.is_dir() and (p / "__init__.py").is_file()]
    mods = []
    for pkg in pkgs:
        mods += [".".join(p.relative_to(tool).with_suffix("").parts) for p in sorted((tool / pkg).rglob("*.py"))
                 if p.name != "__init__.py"]
    assert mods, "no importable module in %s" % tool.name
    env = {k: v for k, v in __import__("os").environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-B", "-c", AUDIT, str(tool), str(REPO), *mods], capture_output=True, text=True,
                       env=env, cwd=str(tool))
    out = (r.stdout or "").strip()
    if out.startswith("MISSING"):
        pytest.skip("third-party package not installed here: " + out.split(" ", 1)[1])
    assert r.returncode == 0 and out == "CLEAN", (r.stdout + r.stderr)[-2000:]


def test_rust_crates_have_no_outside_path_dependency():
    crates = sorted(TOOLBOX.rglob("Cargo.toml")) if TOOLBOX.is_dir() else []
    crates = [c for c in crates if "target" not in c.parts]
    if not crates:
        pytest.skip("no Rust crate in the toolbox yet")
    for c in crates:
        data = tomllib.loads(c.read_text(encoding="utf-8"))
        for section in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, spec in (data.get(section) or {}).items():
                if isinstance(spec, dict) and "path" in spec:
                    dep = (c.parent / spec["path"]).resolve()
                    assert c.parent.resolve() in dep.parents or dep == c.parent.resolve(), \
                        "%s: path dependency %s leaves the crate" % (c.relative_to(REPO), name)
