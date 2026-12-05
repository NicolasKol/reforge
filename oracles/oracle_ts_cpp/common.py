"""
common.py - shared paths, path-normalisation contract and hashing for the MSVC alignment port (pilot_align).

The port carries REFORGE's per-build source-to-binary alignment (stages 2a, 2b, 3: oracle_dwarf, oracle_ts,
join_dwarf_ts) from GCC/DWARF to MSVC/PDB.  Report: reports/pilot_align/ALIGN_MSVC.md.

Path-normalisation contract (identical on both sides of the join):
    norm_path(p) = p with every '/' replaced by '\\', then lower-cased (str.lower).
  * binary side: applied to the file name of every PDB line record before it enters line_rows,
    file_row_counts, dominant_file and line_rows_inlinee (the raw spelling is kept in pdb.file_spellings).
  * source side: applied to the path of every '#line N "path"' directive after the directive's escapes
    are removed (MSVC writes '\\\\' for '\\'; join_dwarf_ts's unescape rule '\\\\' -> '\\', '\\"' -> '"').
  Windows file names are case-insensitive, and the two producers spell case differently (DIA keeps the
  spelling the compiler recorded; /P writes the spelling of the include search), hence lower-casing.
"""
from __future__ import annotations

import hashlib
import sys
from targets.lab import lab, scratch

sys.dont_write_bytecode = True     # never leave __pycache__ in this repository (read-only imports)
import os
from pathlib import Path

LAB = lab("openttd")
SCRATCH = Path(os.environ.get("PILOT_ALIGN_SCRATCH") or scratch("pilot_align"))
VS_ROOT = Path(r"C:\Program Files\Microsoft Visual Studio\18\Insiders")
SDK_ROOT = Path(r"C:\Program Files (x86)\Windows Kits\10")

ALIGN_VERSION = "align-msvc-v0.1.0"      # name of the versioned output folder under truth/<rel>/<cfg>/


def norm_path(p: str | None) -> str:
    return (p or "").replace("/", "\\").lower()


def sha256_file(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def excluded_prefixes(toolset_version: str, sdk_version: str, vcpkg_installed: Path) -> tuple[str, ...]:
    """MSVC analogue of join_dwarf_ts's ('/usr/include', '/usr/lib/gcc', '<built-in>', '<command-line>'):
    the toolset's headers, the Windows SDK, the vcpkg installed tree (all normalised), plus the two
    synthetic markers kept verbatim."""
    msvc = VS_ROOT / "VC" / "Tools" / "MSVC" / toolset_version
    return (
        norm_path(str(msvc)) + "\\",            # STL, CRT headers of the toolset (include\, atlmfc\, ...)
        norm_path(str(SDK_ROOT)) + "\\",        # ucrt, um, shared, winrt, cppwinrt
        norm_path(str(vcpkg_installed)) + "\\",  # vcpkg headers (zlib, png, lzma, fmt? - whatever is installed)
        "<built-in>",
        "<command-line>",
    )


def truth_dir(release: str, config: str) -> Path:
    return LAB / "truth" / release / config


def out_dir(release: str, config: str) -> Path:
    return truth_dir(release, config) / ALIGN_VERSION
