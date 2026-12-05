"""
diskgate.py - disk-space gate for the Godot stand-in builds and pipeline stages.

Rule (coordinator, 2026-11-30): before each build, estimate what it writes and start only if every drive it
writes to keeps its floor free afterwards (E: >= 8 GB). A drive outside the project folder (C:) is used only
when disk_policy.json lists it as approved (the user decides that, through the coordinator).

Estimate per build, split by the drive each part lands on (paths are resolved, so junctions count where
their bytes really go):
  build tree   bytes per compile unit x units of this build (units from the build's compile_commands.json
               or, before configure, from the same target's configure output)
  truth        exe + PDB + map copies and pipeline outputs, per target
  analyst      the stripped exe copy
Coefficients come from the newest measured receipt (receipt["disk"]["measured"]) of the same lto class and
target; when none exists, from DEFAULTS below, which are inferred (OpenTTD's measured 5.1 MB per /GL unit,
x2 for Godot's static module libraries; OpenTTD 15.3 P's truth folder, 777 MB for 93 MB of PDB, scaled
up for Godot's larger function count). Every receipt records which source was used.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
POLICY = HERE / "disk_policy.json"
GB = 2**30
MB = 2**20

DEFAULTS = {  # inferred, replaced by measurements as soon as a build has been measured
    "tree_bytes_per_unit": {"none": 7 * MB, "full": 11 * MB},
    "truth_bytes": {"editor": 5 * GB, "template_release": 3 * GB},
    "analyst_bytes": {"editor": 250 * MB, "template_release": 150 * MB},
}
UNITS_FALLBACK = {"editor": 2867, "template_release": 2420}   # measured: 4.7.2 noltcg configure-only compile_commands


def policy():
    # caps_gb: at most this much of ours on that drive at any one time (everything under my_roots[drive] plus the
    # estimate of the next build); coordinator 2026-11-30: <= 30 GB on C:, one build tree at a time
    p = {"floors_gb": {"E": 8, "C": 20}, "approved_drives": ["E"], "caps_gb": {"C": 30},
         "my_roots": {}, "note": ""}
    if POLICY.is_file():
        p.update(json.loads(POLICY.read_text(encoding="utf-8")))
    return p


def drive_of(path: Path) -> str:
    q = Path(path)
    while not q.exists() and q != q.parent:
        q = q.parent
    return os.path.splitdrive(str(q.resolve()))[0].rstrip(":").upper()


def free_bytes(drive: str) -> int:
    return shutil.disk_usage(drive + ":\\").free


def free_all(drives) -> dict:
    return {d: free_bytes(d) for d in sorted(set(drives))}


def tree_bytes(path: Path) -> int:
    total = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for f in files:
            try:
                total += os.stat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def measured_coefficients(lab: Path, lto: str, target: str):
    """Newest receipt with disk.measured for the same lto class (tree) and target (truth, analyst)."""
    best = {}
    for r in sorted((lab / "truth").glob("*/*/build_receipt.json"), key=lambda p: p.stat().st_mtime):
        try:
            rc = json.loads(r.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        m = (rc.get("disk") or {}).get("measured")
        if not m:
            continue
        job = rc.get("job") or {}
        if job.get("lto") == lto and m.get("tree_bytes_per_unit"):
            best["tree_bytes_per_unit"] = (m["tree_bytes_per_unit"], str(r))
        if job.get("target") == target:
            if m.get("analyst_bytes"):
                best["analyst_bytes"] = (m["analyst_bytes"], str(r))
            ta = rc.get("truth_archive") or {}
            if ta.get("unpacked_bytes"):          # packed: the unpacked size is the peak the pipeline needs
                best["truth_bytes"] = (ta["unpacked_bytes"] + ta.get("bytes", 0), str(r) + " (measured: unpacked + archive)")
            elif (r.parent / "truth" / "crosscheck.json").is_file():      # pipeline has run: the folder's real size
                best["truth_bytes"] = (tree_bytes(r.parent), str(r.parent) + " (measured folder size after pipeline)")
    return best


def estimate(lab: Path, lto: str, target: str, units: int, tree_dir: Path, truth_dir: Path, analyst_dir: Path):
    meas = measured_coefficients(lab, lto, target)
    parts, sources = {}, {}
    per_unit = meas.get("tree_bytes_per_unit", (DEFAULTS["tree_bytes_per_unit"][lto], "default (inferred)"))
    # 2026-12-02: a resumed build or relink writes only what its existing tree does not hold yet (the tree is already
    # counted in "ours" against the cap; before this, a relink of the 16 GB 4.7.2 tree was refused as 30.8 GB new)
    existing = tree_bytes(tree_dir) if Path(tree_dir).is_dir() else 0
    parts["tree"] = (drive_of(tree_dir), max(0, int(per_unit[0] * units) - existing))
    sources["tree_bytes_per_unit"] = {"value": per_unit[0], "source": per_unit[1], "units": units,
                                      "existing_tree_bytes_subtracted": existing}
    for k, d in (("truth_bytes", truth_dir), ("analyst_bytes", analyst_dir)):
        v = meas.get(k, (DEFAULTS[k][target], "default (inferred)"))
        parts[k.replace("_bytes", "")] = (drive_of(d), int(v[0]))
        sources[k] = {"value": v[0], "source": v[1]}
    by_drive = {}
    for _, (drv, b) in parts.items():
        by_drive[drv] = by_drive.get(drv, 0) + b
    return {"parts": {k: {"drive": v[0], "bytes": v[1]} for k, v in parts.items()}, "by_drive_bytes": by_drive,
            "sources": sources}


def check(est: dict) -> dict:
    """ok only if every drive written to is approved and keeps its floor after the estimated writes."""
    pol = policy()
    rows, ok = {}, True
    for drv, need in est["by_drive_bytes"].items():
        free = free_bytes(drv)
        floor = pol["floors_gb"].get(drv, 20) * GB
        approved = drv in pol["approved_drives"]
        fits = free - need >= floor
        rows[drv] = {"free_gb": round(free / GB, 2), "estimate_gb": round(need / GB, 2), "floor_gb": floor / GB,
                     "free_after_gb": round((free - need) / GB, 2), "approved": approved}
        cap = pol.get("caps_gb", {}).get(drv)
        if cap is not None:
            root = Path(pol.get("my_roots", {}).get(drv, ""))
            ours = tree_bytes(root) if root.is_dir() else 0
            rows[drv].update({"cap_gb": cap, "ours_now_gb": round(ours / GB, 2), "ours_after_gb": round((ours + need) / GB, 2)})
            fits = fits and ours + need <= cap * GB
        rows[drv]["fits"] = fits
        ok = ok and approved and fits
    return {"ok": ok, "drives": rows, "policy": pol}
