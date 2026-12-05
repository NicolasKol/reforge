"""Where the harnesses find the graders, and which interpreter runs them.

The graders are started as separate processes (a grader call is a logged consultation).  REFORGE_BENCH_PYTHON
names the interpreter; the default is the one running the harness.  Importing this module also puts the
repository's import roots on PYTHONPATH for those child processes.
"""
import os
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
JUDGE_MSVC = REPO / "bench" / "FuncJudge_msvc" / "funcjudge_msvc"
ROOTS = [str((REPO / r).resolve()) for r in
         tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]["pythonpath"]]
os.environ["PYTHONPATH"] = os.pathsep.join(ROOTS + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and p not in ROOTS])


def python() -> Path:
    return Path(os.environ.get("REFORGE_BENCH_PYTHON") or sys.executable)
