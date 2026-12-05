"""
rename_build.py - part B: build a source tree with the pilot's own recipe (build_openttd.py, imported
unchanged) inside one of my private labs, so the pilot session's folders are never written.

Who calls it: a person.
    .venv\\Scripts\\python.exe rename_build.py --lab lab_orig      (OpenTTD 15.3 as published)
    .venv\\Scripts\\python.exe rename_build.py --lab lab_renm      (the renamed tree)
Lab layout (both labs have paths of equal length, so __FILE__ strings and PDB paths differ only in
`orig` vs `renm`):
    <controls>/<lab>/src/openttd-15.3     git worktree of my clone at tag 15.3 (renamed in lab_renm)
    <controls>/<lab>/tools/vcpkg          junction to <controls>/tools/vcpkg (my clone at the pilot's commit)
    <controls>/<lab>/tools/vcpkg_installed, manifest_openttd15, opengfx-8.0, vcpkg_binary_cache: copies
Writes what build_openttd writes, under the lab: builds/, truth/, analyst/, run/.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
CONTROLS = lab("controls", env="REFORGE_CONTROLS")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lab", required=True, choices=["lab_orig", "lab_renm", "lab_ori2", "lab_mean"])
    ap.add_argument("--config", default="P")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--skip-build", action="store_true")
    a = ap.parse_args(argv)
    os.environ["REFORGE_LAB_OPENTTD"] = str(CONTROLS / a.lab)      # read by build_openttd at import time
    from targets.binary.pe_x64_msvc.openttd import build_openttd                                            # noqa: E402  (pilot recipe, unchanged)
    assert str(build_openttd.LAB) == str(CONTROLS / a.lab), build_openttd.LAB
    args = ["--release", "15.3", "--config", a.config, "--jobs", str(a.jobs)] + (["--skip-build"] if a.skip_build else [])
    return build_openttd.main(args)


if __name__ == "__main__":
    sys.exit(main())
