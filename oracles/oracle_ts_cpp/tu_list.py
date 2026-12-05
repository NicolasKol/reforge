"""
tu_list.py - the translation units of one OpenTTD build, and the /P command line for each.

Which TUs: every compiland of the PDB that is a project object (its object path is under the build dir),
matched to the cl.exe command that produced it in the build's recorded ninja_commands.txt (/Fo path).
Host tools (strgen, settingsgen) are compiled too but not linked into openttd.exe; they are not compilands
of the PDB and so are not TUs here.

The /P command: the recorded command line, character for character, with
  removed  (output control only; none changes what the preprocessor sees):
           /Yu<hdr> /Yc<hdr> /Fp<pch>   precompiled-header use/creation (the /FI<hdr> forced include stays,
                                        so the header text is preprocessed into the TU as the PCH carried it)
           /Fo<obj> /Fd<pdb> /FS /MP /showIncludes
  added    /P /Fi"<scratch>.i"          (/P keeps #line directives; /EP would drop them)
The command runs with the scratch directory as working directory, so nothing is written to the build dir.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from oracle_ts_cpp.common import LAB, norm_path

DROP = [r"/Yu\S+", r"/Yc\S+", r"/Fp\S+", r"/Fo\S+", r"/Fd\S+", r"/FS(?=\s)", r"/MP(?=\s)", r"/showIncludes(?=\s)"]


def load_tus(release: str, config: str) -> list[dict]:
    tdir = LAB / "truth" / release / config
    bdir = norm_path(str(LAB / "builds" / release / config)) + "\\"
    comps = json.loads((tdir / "truth" / "pdb_tables.json").read_text(encoding="utf-8"))["compilands"]
    proj = [c for c in comps if c["is_project_object"]]
    by_obj = {}
    for line in (tdir / "ninja_commands.txt").read_text(encoding="utf-8", errors="replace").splitlines():
        head = line.split(" /nologo")[0]
        if not head.lower().endswith("cl.exe "):
            continue
        m = re.search(r"/Fo(\S+)", line)
        s = re.search(r" -c (\S+)\s*$", line)
        if not m or not s:
            continue
        by_obj[norm_path(m.group(1))] = {"command": line, "source": s.group(1)}
    tus, unmatched = [], []
    for c in proj:
        rel = norm_path(c["name"])[len(bdir):] if norm_path(c["name"]).startswith(bdir) else None
        hit = by_obj.get(rel)
        if hit is None:
            unmatched.append(c["name"])
            continue
        tus.append({"object": c["name"], "object_rel": rel, "source": hit["source"], "command": hit["command"]})
    tus.sort(key=lambda t: t["object_rel"])
    return tus, unmatched


def tu_stem(t: dict) -> str:
    """File-system-safe unique name: the object path relative to the build dir, '\\' -> '__', '.obj' dropped."""
    s = t["object_rel"]
    if s.endswith(".obj"):
        s = s[:-4]
    return s.replace("\\", "__").replace(":", "_")


def p_command(t: dict, i_path: Path) -> str:
    cmd = t["command"]
    for pat in DROP:
        cmd = re.sub(r"\s" + pat, "", cmd)
    head, tail = cmd.split(" -c ", 1)
    return '%s /P /Fi"%s" -c %s' % (head, str(i_path), tail)
