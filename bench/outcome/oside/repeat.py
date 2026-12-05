"""Repeatability: the same scenario and seed run twice. Saves are compared field by field
(analyst instrument); image data is compared byte by byte at equal RVAs and the differing bytes
are named by the truth side (which variables differ between two identical runs)."""
from __future__ import annotations

import collections
import re
from pathlib import Path

import numpy as np

from . import savediff, savefmt
from .watcher import load_snapshot


def compare_saves(a: Path, b: Path):
    out = {"pairs": 0, "identical_except": collections.Counter(), "differing_pairs": 0}
    for sa in sorted((Path(a) / "saves").glob("*.sav")):
        sb = Path(b) / "saves" / sa.name
        if not sb.exists():
            continue
        out["pairs"] += 1
        d = savediff.diff(savefmt.parse(sa), savefmt.parse(sb))
        keys = {(x["chunk"], x.get("field") or x["kind"]) for x in d}
        if keys:
            out["differing_pairs"] += 1
        for k in keys:
            out["identical_except"][f"{k[0]}.{k[1]}"] += 1
    out["identical_except"] = dict(out["identical_except"])
    return out


def compare_image(a: Path, b: Path, truth=None, labels=None):
    res = {}
    for snap in sorted((Path(a) / "watch").glob("snap_*.npz"))[: (labels or 6)]:
        sb = Path(b) / "watch" / snap.name
        if not sb.exists():
            continue
        ma, aa = load_snapshot(snap)
        mb, ab = load_snapshot(sb)
        ea = {r["base"] - r["module_base"]: aa[r["base"]] for r in ma["regions"] if r.get("module") == "target.exe"}
        eb = {r["base"] - r["module_base"]: ab[r["base"]] for r in mb["regions"] if r.get("module") == "target.exe"}
        diff_rvas = []
        total = 0
        for rva, x in ea.items():
            y = eb.get(rva)
            if y is None or y.shape != x.shape:
                continue
            xb, yb = x.view(np.uint8), y.view(np.uint8)
            total += xb.size
            diff_rvas.append(rva + np.flatnonzero(xb != yb))
        d = np.concatenate(diff_rvas) if diff_rvas else np.zeros(0, np.int64)
        names = collections.Counter()
        if truth is not None:
            for r in d.tolist():
                n = truth.name_rva(int(r))["name"]
                names[re.sub(r"\[\d+\]", "[]", n.split(".")[0].split("+")[0])] += 1
        res[snap.stem] = {"bytes": int(total), "differ": int(d.size), "by_variable": names.most_common(25)}
    return res
