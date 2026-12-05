"""Every import of one of our own modules points at a file that exists, and at names that module defines.

A static check (nothing is imported or run), so it also covers scripts that need a toolchain, a container or
lab data to execute.  Third-party imports are not checked.
"""
import ast
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ROOTS = [REPO / r for r in tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
         ["tool"]["pytest"]["ini_options"]["pythonpath"]]
SKIP_DIRS = {".git", ".venv", "venv-ts", "node_modules", "target", "__pycache__", "docker", "ui", "docs", "_out"}
# scripts that are copied into a container or run next to their siblings on purpose
SIBLING_SCRIPT_DIRS = ("targets/binary/elf_x64_gcc/builder/", "bench/reports/", "adapters/bindiff/", "adapters/ghidriff/", "adapters/ghidra_inventory/measure.py")


def our_top_names():
    names = {}
    for root in ROOTS:
        if not root.is_dir():
            continue
        for p in root.iterdir():
            if p.name in SKIP_DIRS or p.name.startswith("."):
                continue
            if p.is_dir() and (root != REPO or p.name in ("targets", "adapters", "bench", "tests") or (p / "__init__.py").is_file()):
                if any(p.rglob("*.py")):
                    names.setdefault(p.name, root)
            elif p.suffix == ".py" and root != REPO:
                names.setdefault(p.stem, root)
    return names


def module_name(path):
    """Dotted name of a file under one of the import roots (the longest root wins)."""
    best = None
    for root in ROOTS:
        try:
            rel = path.resolve().relative_to(root.resolve())
        except ValueError:
            continue
        if best is None or len(rel.parts) < len(best.parts):
            best = rel
    if best is None:
        return None
    parts = list(best.with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def find(module, names):
    """Path of a module of ours, or None when the first part is not ours; False when it cannot be found."""
    parts = module.split(".")
    if parts[0] not in names:
        return None
    base = names[parts[0]].joinpath(*parts)
    if base.with_suffix(".py").is_file():
        return base.with_suffix(".py")
    if base.is_dir():
        return base / "__init__.py" if (base / "__init__.py").is_file() else base
    return False


def defined(path):
    """Names a module defines or imports from elsewhere (a name it imports from itself does not count)."""
    if path.is_dir():
        return None
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out, star = set(), False
    own = module_name(path)
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module == own:
            continue
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.add(n.id)
        elif isinstance(n, ast.ImportFrom):
            star = star or any(a.name == "*" for a in n.names)
            out |= {a.asname or a.name for a in n.names}
        elif isinstance(n, ast.Import):
            out |= {(a.asname or a.name).split(".")[0] for a in n.names}
    return None if star else out


def all_files():
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO)
        if set(rel.parts) & SKIP_DIRS:
            continue
        yield p


def test_our_imports_resolve():
    names = our_top_names()
    problems = []
    for p in all_files():
        rel = p.relative_to(REPO).as_posix()
        siblings = {q.stem for q in p.parent.glob("*.py")} | {q.name for q in p.parent.iterdir() if q.is_dir()}
        tree = ast.parse(p.read_text(encoding="utf-8"))
        own = module_name(p)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module and n.module == own and p.name != "__init__.py":
                problems.append("%s:%d from %s: a module imports from itself" % (rel, n.lineno, n.module))
                continue
            if isinstance(n, ast.Import):
                for a in n.names:
                    if find(a.name, names) is False:
                        problems.append("%s:%d import %s: no such module" % (rel, n.lineno, a.name))
                    elif find(a.name, names) is None and a.name.split(".")[0] in siblings \
                            and not rel.startswith(SIBLING_SCRIPT_DIRS) and (p.parent / "__init__.py").is_file():
                        problems.append("%s:%d import %s: sibling imported by its bare name" % (rel, n.lineno, a.name))
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                target = find(n.module, names)
                if target is False:
                    problems.append("%s:%d from %s: no such module" % (rel, n.lineno, n.module))
                elif target is None:
                    if n.module.split(".")[0] in siblings and not rel.startswith(SIBLING_SCRIPT_DIRS) \
                            and (p.parent / "__init__.py").is_file():
                        problems.append("%s:%d from %s: sibling imported by its bare name" % (rel, n.lineno, n.module))
                else:
                    have = defined(target)
                    for a in n.names:
                        if a.name == "*" or have is None:
                            continue
                        sub = target.parent / a.name if target.name == "__init__.py" else None
                        if a.name not in have and not (sub and (sub.with_suffix(".py").is_file() or sub.is_dir())):
                            problems.append("%s:%d from %s import %s: name not defined there" % (rel, n.lineno, n.module, a.name))
    assert not problems, "\n".join(problems[:200])
