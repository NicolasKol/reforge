"""Shared helpers for the tool-evaluation drivers (run inside the containers)."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

LAB_ROOT = Path("/files/artifacts/synthetic")


def read_binlist(path: str) -> list[str]:
    """Binary list: one path per line, relative to the lab root.

    Blank lines and lines starting with '#' are ignored.
    """
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def split_rel(rel: str) -> tuple[str, str]:
    """'t01_x/O2/stripped/bin/t01_x' -> ('t01_x', 'O2')."""
    parts = rel.split("/")
    return parts[0], parts[1]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
