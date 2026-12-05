"""The pages in README.md and docs/ name only things that exist in the tree.

Checked for every page listed in PAGES:
  * a backticked repo path (first segment is a top-level folder) exists;
  * a module after `python -m` resolves under one of the import roots of pyproject.toml;
  * an environment variable written in backticks (REFORGE_*, FUNCMATCH_*, PILOT_ALIGN_*) is read somewhere in the code;
  * no page holds an absolute Windows path or a home directory.
"""
import re
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PAGES = ["README.md"] + ["docs/%s.md" % n for n in ("INDEX", "overview", "GLOSSARY", "toolbox", "adapters", "oracles", "targets", "bench", "ui")]
TOP = ("targets", "oracles", "toolbox", "adapters", "bench", "ui", "tests", "docker", "docs")
ROOTS = [REPO / r for r in tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]["pythonpath"]]
NOT_OURS = {"pytest", "venv", "pip", "http", "json"}
OLD_LAYOUT = {"workers", "app", "data"}          # quoted by the pages as what stale READMEs still say
DATA_ROOTS = ("docker/local-files", "ui/public/data")      # default data folders; generated, never in git
SKIP_PARTS = {".git", "node_modules", "target", "__pycache__", "dist", ".venv", "venv-ts"}
CODE_SUFFIXES = {".py", ".sh", ".ps1", ".yml", ".yaml", ".toml", ".ts", ".tsx", ".json", ".rs", ".java", ".cmake"}


def _text(page):
    return (REPO / page).read_text(encoding="utf-8")


def _paths(text):
    for tok in re.findall(r"`([^`\n]+)`", text):
        tok = tok.strip()
        if not tok.startswith(tuple(t + "/" for t in TOP)) or re.search(r"[<>*{}$ |,()\[\]]|\.\.\.", tok):
            continue
        if tok.startswith(DATA_ROOTS):
            continue
        tok = re.sub(r":\d+(-\d+)?(,\d+(-\d+)?)*$", "", tok).rstrip("/")      # file.py:12-30 line references
        yield tok


def _modules(text):
    for mod in re.findall(r"python3? -m ([A-Za-z_][\w.]*)", text):
        if mod.split(".")[0] not in NOT_OURS | OLD_LAYOUT:
            yield mod


def _module_exists(mod):
    rel = Path(*mod.split("."))
    return any((root / rel).with_suffix(".py").is_file() or (root / rel / "__main__.py").is_file() for root in ROOTS)


@pytest.fixture(scope="module")
def code_text():
    chunks = []
    for p in REPO.rglob("*"):
        if p.is_file() and p.suffix in CODE_SUFFIXES and not set(p.relative_to(REPO).parts) & SKIP_PARTS \
                and p.name != "package-lock.json":
            chunks.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


@pytest.mark.parametrize("page", PAGES)
def test_page_exists_and_names_no_machine_path(page):
    text = _text(page)
    hits = re.findall(r"[A-Za-z]:\\(?!Program Files)[^\s`]*|/home/\w+|\\Users\\\w+|/c/Users/\w+", text)
    assert not hits, "%s holds machine paths: %s" % (page, hits[:5])


@pytest.mark.parametrize("page", PAGES)
def test_paths_in_page_exist(page):
    missing = sorted({t for t in _paths(_text(page)) if not (REPO / t).exists()})
    assert not missing, "%s names paths that are not in the tree: %s" % (page, missing)


@pytest.mark.parametrize("page", PAGES)
def test_modules_in_page_resolve(page):
    missing = sorted({m for m in _modules(_text(page)) if not _module_exists(m)})
    assert not missing, "%s names modules that do not resolve: %s" % (page, missing)


@pytest.mark.parametrize("page", PAGES)
def test_environment_variables_in_page_are_read(page, code_text):
    names = set(re.findall(r"`\$?((?:REFORGE|FUNCMATCH|PILOT_ALIGN)_[A-Z0-9_]+)`", _text(page)))
    missing = sorted(n for n in names if n not in code_text)
    assert not missing, "%s names environment variables no code reads: %s" % (page, missing)
