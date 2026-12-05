"""Where the lab's data lives.  No file in the repository holds a machine path; these come from the environment.

REFORGE_LAB            the lab corpus (analyst copies, truth trees, tool outputs); default ./lab-corpus
REFORGE_LAB_OPENTTD    one project's folder; default <REFORGE_LAB>/openttd  (likewise REFORGE_LAB_GODOT)
REFORGE_CONTROLS       the recall controls; default <REFORGE_LAB>/controls
REFORGE_REPORTS        where table scripts write Markdown and JSON; default ./reports
REFORGE_SCRATCH        large temporary output; default ./scratch
"""
import os
from pathlib import Path


def lab_root() -> Path:
    return Path(os.environ.get("REFORGE_LAB") or "lab-corpus")


def lab(name: str, env: str | None = None) -> Path:
    """One folder of the lab corpus; its own environment variable wins over the corpus root."""
    return Path(os.environ.get(env or "REFORGE_LAB_" + name.upper()) or lab_root() / name)


def reports(name: str) -> Path:
    return Path(os.environ.get("REFORGE_REPORTS") or "reports") / name


def scratch(name: str) -> Path:
    return Path(os.environ.get("REFORGE_SCRATCH") or "scratch") / name


def artifacts() -> Path:
    """The pipeline's artifact tree (holds synthetic/ and results/); REFORGE_ARTIFACTS, default docker/local-files/artifacts."""
    return Path(os.environ.get("REFORGE_ARTIFACTS") or "docker/local-files/artifacts")
