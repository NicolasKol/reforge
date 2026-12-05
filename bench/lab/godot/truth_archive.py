"""
truth_archive.py - pack one Godot build's truth folder into a single archive on E:, verify it, and only then
remove the unpacked files; unpack it again to a scratch place for grading.

    python truth_archive.py pack   <release> <cfgdir> [--open-reviewed "why open disagreements are accepted"]
    python truth_archive.py verify <release> <cfgdir>
    python truth_archive.py ratio  <release> <cfgdir>        (compressed vs unpacked, per file kind; no change)

Coordinator decision 2026-11-30 (E: has ~7 GB above its 8 GB floor): pack a build's truth after all its
cross-checks have run and its analyst copy is published; record the archive's sha256 and every file's sha256
in the receipt; verify by reading every member back against those hashes; then delete the unpacked files.

What stays unpacked in <lab>/truth/<rel>/<cfgdir>/: build_receipt.json, truth_archive.zip, and grading/
(grading outputs written after packing). Everything else goes into the archive, paths relative to the folder.

Preconditions for pack (each recorded in the receipt):
  truth/crosscheck.json, truth/mutation_check.json, truth/control_totals.json, claims/grades.json exist;
  godot_analyst/MANIFEST.json lists this build's exe sha256 (analyst copy published);
  crosscheck open_total == 0, or --open-reviewed gives the reason they are accepted (reported in PILOT_GODOT.md).
Members are written in sorted order with a fixed timestamp, LZMA-compressed (zipfile, readable by 7-Zip).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc.godot import diskgate  # noqa: E402

LAB = lab("godot")
ANALYST = LAB.parent / "godot_analyst"
ARCHIVE = "truth_archive.zip"
KEEP = {"build_receipt.json", ARCHIVE}
KEEP_DIRS = {"grading"}
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
CHUNK = 8 * 2**20
PACK_RATIO_PLANNING = 0.5     # inferred until the first build's ratio is measured; used only for the free-space check


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def tdir_of(rel, cfg):
    return LAB / "truth" / rel / cfg


def receipt_path(rel, cfg):
    return tdir_of(rel, cfg) / "build_receipt.json"


def members(tdir):
    out = []
    for root, dirs, files in os.walk(tdir):
        r = Path(root)
        if r == tdir:
            dirs[:] = [d for d in dirs if d not in KEEP_DIRS]
        for f in files:
            p = r / f
            rel = p.relative_to(tdir).as_posix()
            if rel in KEEP:
                continue
            out.append(rel)
    return sorted(out)


def preconditions(rel, cfg, open_reviewed):
    t = tdir_of(rel, cfg)
    rc = json.loads(receipt_path(rel, cfg).read_text(encoding="utf-8"))
    need = {k: (t / k).is_file() for k in ("truth/crosscheck.json", "truth/mutation_check.json", "truth/control_totals.json",
                                          "claims/grades.json")}
    exe_sha = ((rc.get("artifacts") or {}).get("exe") or {}).get("sha256")
    man = ANALYST / "MANIFEST.json"
    published = False
    if man.is_file() and exe_sha:
        published = exe_sha in json.dumps(json.loads(man.read_text(encoding="utf-8")))
    open_total = None
    if need["truth/crosscheck.json"]:
        open_total = json.loads((t / "truth" / "crosscheck.json").read_text(encoding="utf-8")).get("open_total")
    ok = all(need.values()) and published and (open_total == 0 or bool(open_reviewed))
    return ok, {"files_present": need, "analyst_copy_published": published, "crosscheck_open_total": open_total,
                "open_reviewed": open_reviewed}


def pack(rel, cfg, open_reviewed=None, method=zipfile.ZIP_LZMA):
    t = tdir_of(rel, cfg)
    rp = receipt_path(rel, cfg)
    rc = json.loads(rp.read_text(encoding="utf-8"))
    if (rc.get("truth_archive") or {}).get("verified"):
        return {"packed": False, "reason": "already packed", "archive": rc["truth_archive"]["path"]}
    ok, pre = preconditions(rel, cfg, open_reviewed)
    if not ok:
        return {"packed": False, "reason": "preconditions not met", "preconditions": pre}
    names = members(t)
    unpacked = sum((t / n).stat().st_size for n in names)
    drv = diskgate.drive_of(t)
    pol = diskgate.policy()
    floor = pol["floors_gb"].get(drv, 20) * diskgate.GB
    free = diskgate.free_bytes(drv)
    if free - unpacked * PACK_RATIO_PLANNING < floor:
        return {"packed": False, "reason": "not enough free space on %s for the archive next to the unpacked files" % drv,
                "free_gb": round(free / diskgate.GB, 2), "unpacked_gb": round(unpacked / diskgate.GB, 2)}
    arc = t / ARCHIVE
    tmp = t / (ARCHIVE + ".partial")
    t0 = time.perf_counter()
    files = {}
    with zipfile.ZipFile(tmp, "w", compression=method, allowZip64=True) as z:
        for n in names:
            zi = zipfile.ZipInfo(n, date_time=FIXED_TIME)
            zi.compress_type = method
            zi.external_attr = 0o644 << 16
            h, size = hashlib.sha256(), 0
            with open(t / n, "rb") as src, z.open(zi, "w", force_zip64=True) as dst:
                for b in iter(lambda: src.read(CHUNK), b""):
                    h.update(b)
                    size += len(b)
                    dst.write(b)
            files[n] = {"sha256": h.hexdigest(), "bytes": size}
    os.replace(tmp, arc)
    secs_pack = round(time.perf_counter() - t0, 1)
    rec = {"path": str(arc), "sha256": sha256_file(arc), "bytes": arc.stat().st_size, "method": "zip/lzma",
           "unpacked_bytes": unpacked, "ratio": round(arc.stat().st_size / unpacked, 4) if unpacked else None,
           "files_count": len(files), "files": files, "preconditions": pre, "packed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "seconds_pack": secs_pack, "ratio_by_kind": ratio_by_kind(arc), "verified": False}
    rc["truth_archive"] = rec
    rp.write_text(json.dumps(rc, indent=1), encoding="utf-8")
    v = verify(rel, cfg)
    if not v["ok"]:
        return {"packed": True, "removed_unpacked": False, "verify": v}
    removed = 0
    for n in names:
        (t / n).unlink()
        removed += 1
    for root, dirs, _ in os.walk(t, topdown=False):
        for d in dirs:
            dp = Path(root) / d
            if dp.name not in KEEP_DIRS and not any(dp.iterdir()):
                dp.rmdir()
    rc = json.loads(rp.read_text(encoding="utf-8"))
    rc["truth_archive"].update({"verified": True, "verified_at": v["at"], "unpacked_files_removed": removed,
                                "free_gb_after": diskgate.free_all([drv])})
    rp.write_text(json.dumps(rc, indent=1), encoding="utf-8")
    return {"packed": True, "removed_unpacked": True, "archive_gb": round(rec["bytes"] / diskgate.GB, 3),
            "unpacked_gb": round(unpacked / diskgate.GB, 3), "ratio": rec["ratio"]}


def ratio_by_kind(arc):
    kinds = {}
    with zipfile.ZipFile(arc) as z:
        for zi in z.infolist():
            k = Path(zi.filename).suffix or "(none)"
            a = kinds.setdefault(k, [0, 0])
            a[0] += zi.file_size
            a[1] += zi.compress_size
    return {k: {"unpacked": a[0], "packed": a[1], "ratio": round(a[1] / a[0], 4) if a[0] else None} for k, a in sorted(kinds.items())}


def verify(rel, cfg):
    """Archive sha256 as recorded; the member list equals the recorded file list; every member's bytes hash to
    the recorded sha256."""
    rc = json.loads(receipt_path(rel, cfg).read_text(encoding="utf-8"))
    rec = rc.get("truth_archive") or {}
    arc = Path(rec.get("path", ""))
    out = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "archive_sha256_ok": False, "missing": [], "extra": [], "mismatch": []}
    if not arc.is_file():
        out["ok"] = False
        out["error"] = "archive missing"
        return out
    out["archive_sha256_ok"] = sha256_file(arc) == rec["sha256"]
    with zipfile.ZipFile(arc) as z:
        names = set(z.namelist())
        want = set(rec["files"])
        out["missing"], out["extra"] = sorted(want - names), sorted(names - want)
        for n in sorted(want & names):
            h = hashlib.sha256()
            with z.open(n) as f:
                for b in iter(lambda: f.read(CHUNK), b""):
                    h.update(b)
            if h.hexdigest() != rec["files"][n]["sha256"]:
                out["mismatch"].append(n)
    out["ok"] = out["archive_sha256_ok"] and not (out["missing"] or out["extra"] or out["mismatch"])
    return out


def is_packed(tdir):
    return (tdir / ARCHIVE).is_file()


def extract(tdir, dest):
    """Unpack tdir's archive into dest after checking the archive's sha256 against the receipt; every file is
    re-hashed as it is written. Copies the receipt too. Raises on any mismatch."""
    rc = json.loads((tdir / "build_receipt.json").read_text(encoding="utf-8"))
    rec = rc["truth_archive"]
    arc = tdir / ARCHIVE
    if sha256_file(arc) != rec["sha256"]:
        raise SystemExit("truth archive %s does not match the sha256 in its receipt" % arc)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arc) as z:
        for n, meta in rec["files"].items():
            out = dest / n
            out.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with z.open(n) as src, open(out, "wb") as dst:
                for b in iter(lambda: src.read(CHUNK), b""):
                    h.update(b)
                    dst.write(b)
            if h.hexdigest() != meta["sha256"]:
                raise SystemExit("member %s of %s does not match its recorded sha256" % (n, arc))
    shutil.copyfile(tdir / "build_receipt.json", dest / "build_receipt.json")
    return dest


@contextlib.contextmanager
def unpacked_in_place(rel, cfg):
    """For truth-side stages that must read a packed build where the pilot code expects it (the cross-release
    pairs stage): unpack into the build's own folder, then remove exactly the unpacked files again."""
    t = tdir_of(rel, cfg)
    if not is_packed(t):
        yield t
        return
    rec = json.loads((t / "build_receipt.json").read_text(encoding="utf-8"))["truth_archive"]
    stage = t.parent / (t.name + ".unpacking")
    if stage.exists():
        shutil.rmtree(stage)
    extract(t, stage)
    try:
        for n in rec["files"]:
            (t / n).parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage / n, t / n)
        shutil.rmtree(stage)
        yield t
    finally:
        for n in rec["files"]:
            (t / n).unlink(missing_ok=True)
        for root, dirs, _ in os.walk(t, topdown=False):
            for d in dirs:
                dp = Path(root) / d
                if dp.name not in KEEP_DIRS and not any(dp.iterdir()):
                    dp.rmdir()


def read_bytes(tdir, relpath):
    """A truth file's bytes, from the folder when unpacked, else from the archive (for summaries)."""
    p = tdir / relpath
    if p.is_file():
        return p.read_bytes()
    if is_packed(tdir):
        with zipfile.ZipFile(tdir / ARCHIVE) as z:
            if relpath in z.namelist():
                return z.read(relpath)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["pack", "verify", "ratio"])
    ap.add_argument("release")
    ap.add_argument("cfgdir")
    ap.add_argument("--open-reviewed", default=None)
    a = ap.parse_args(argv)
    if a.action == "pack":
        r = pack(a.release, a.cfgdir, a.open_reviewed)
    elif a.action == "verify":
        r = verify(a.release, a.cfgdir)
    else:
        rc = json.loads(receipt_path(a.release, a.cfgdir).read_text(encoding="utf-8"))
        r = {k: rc.get("truth_archive", {}).get(k) for k in ("bytes", "unpacked_bytes", "ratio", "ratio_by_kind")}
    print(json.dumps(r, indent=1))
    return 0 if r.get("packed", r.get("ok", True)) else 1


if __name__ == "__main__":
    sys.exit(main())
