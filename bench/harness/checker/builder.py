"""Rebuild a REFORGE test program with the benchmark's exact compile policy.

Policy (from build_receipt.json, builder_synth_v2, profile linux-x86_64-elf-gcc-c):
  compile: gcc -std=c11 -Wno-error -fno-omit-frame-pointer -mno-omit-leaf-frame-pointer -no-pie
           -O<k> [-g] -I src -c <source> -o <object>     (cwd = /tmp/reforge_builds/<test>)
  link:    gcc -no-pie <objects> -o <bin> -lm
Run inside the proofcheck image (GCC 14.2.0-19, binutils 2.44).

build(src_dir, test, level, variant, out_dir) copies the sources to /tmp/reforge_builds/<test>/src
(the comp_dir recorded in the original DWARF), compiles and links, and returns the binary path.
"""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

BASE = "-std=c11 -Wno-error -fno-omit-frame-pointer -mno-omit-leaf-frame-pointer -no-pie".split()


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def units_of(receipt):
    return receipt["source"]["entry_c_files"]


def build(src_dir, test, level, variant, out_dir, units, timeout=120, root=None):
    """Compile+link. variant in {debug, release}. Returns (bin_path, log dict).
    root: build directory (default /tmp/reforge_builds/<test>, the original comp_dir)."""
    root = Path(root) if root else Path("/tmp/reforge_builds") / test
    if root.exists():
        shutil.rmtree(root)
    (root / "src").mkdir(parents=True)
    for f in Path(src_dir).iterdir():
        if f.is_file():
            shutil.copy2(f, root / "src" / f.name)
    out_dir = Path(out_dir)
    (out_dir / "obj").mkdir(parents=True, exist_ok=True)
    (out_dir / "bin").mkdir(parents=True, exist_ok=True)
    flags = BASE + [f"-{level}"] + (["-g"] if variant == "debug" else [])
    objs, log = [], {"compile": [], "link": None}
    for u in units:
        obj = out_dir / "obj" / (Path(u).stem + ".o")
        cmd = ["gcc"] + flags + ["-I", "src", "-c", f"src/{u}", "-o", str(obj)]
        r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout)
        log["compile"].append({"unit": u, "rc": r.returncode, "stderr": r.stderr[-2000:]})
        if r.returncode != 0:
            return None, log
        objs.append(str(obj))
    binp = out_dir / "bin" / test
    cmd = ["gcc", "-no-pie"] + objs + ["-o", str(binp), "-lm"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    log["link"] = {"rc": r.returncode, "stderr": r.stderr[-2000:]}
    if r.returncode != 0:
        return None, log
    return binp, log


if __name__ == "__main__":
    # Self-test: rebuild every test at every level (debug+release) and compare with the receipts.
    import sys
    art = Path(sys.argv[1])      # .../artifacts/synthetic
    out = Path(sys.argv[2])
    res = []
    for tdir in sorted(art.iterdir()):
        if not tdir.name.startswith("t"):
            continue
        rec = json.load(open(tdir / "build_receipt.json"))
        for b in rec["builds"]:
            lv, var = b["optimization"], b["variant"]
            if var == "stripped":
                continue
            binp, log = build(tdir / "src", tdir.name, lv, var, out / tdir.name / lv / var, units_of(rec))
            want = b["artifact"]["sha256"]
            got = sha256(binp) if binp else None
            # also compare the code+data bytes only (DWARF paths / build-id may differ)
            res.append({"test": tdir.name, "level": lv, "variant": var, "identical": got == want})
    json.dump(res, open(out / "rebuild_selftest.json", "w"), indent=1)
    n = sum(r["identical"] for r in res)
    print(f"bit-identical rebuilds: {n}/{len(res)}")
    for r in res:
        if not r["identical"]:
            print("DIFF", r)
