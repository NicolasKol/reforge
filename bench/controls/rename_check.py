"""
rename_check.py - part B, step 3: let the compiler find what the static rules miss, and shrink the
mapping until the renamed tree compiles.

Who calls it: a person, after rename_apply.py, with the renamed lab configured (its compile database).
    .venv\\Scripts\\python.exe rename_check.py --mapping <...>/mapping_neutral.json [--rounds 6]
Reads:  <controls>/lab_renm/builds/15.3/P/compile_commands.json, the renamed tree
Writes: <mapping>.checked.json (the mapping without the spellings the compiler rejected),
        <controls>/renamed/15.3/check_rounds_<mapping>.json (per round: TUs with errors, spellings dropped, why)

Each round: apply the mapping (rename_apply), syntax-check every TU of the renamed tree with Clang using the
renamed build's own compile flags, and read the diagnostics.  A spelling is dropped when a diagnostic
names it and it is either an OLD spelling the source no longer declares (its uses were produced by token
pasting or stringification that the rules did not see, e.g. `_debug_##name##_level`) or a NEW spelling the
source does not declare (its declaration was produced inside a macro).  The diagnostic text is the
compiler's; the identifier is the quoted name in it.  Stops when a round drops nothing.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bench.controls import history_inventory as hi  # noqa: E402

CONTROLS = hi.CONTROLS
LAB = CONTROLS / os.environ.get("REFORGE_RENAME_LAB", "lab_renm")   # lab_renm unless overridden
TREE = LAB / "src" / "openttd-15.3"
QUOTED = re.compile(r"'([A-Za-z_][A-Za-z0-9_]*)'")


def check_tu(job):
    path, args = job
    sys.path.insert(0, str(CONTROLS / "tools" / "clang-bindings"))
    from clang import cindex
    if not cindex.Config.loaded:
        try:
            cindex.Config.set_library_file(str(hi.LLVM / "bin" / "libclang.dll"))
        except Exception:
            pass
    idx = cindex.Index.create()
    tu = idx.parse(path, args=args, options=cindex.TranslationUnit.PARSE_INCOMPLETE)
    return path, [d.spelling for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    mpath = Path(a.mapping)
    mapping = json.loads(mpath.read_text(encoding="utf-8"))
    out_map = mpath.with_suffix(".checked.json")
    cdb = json.loads((LAB / "builds" / "15.3" / "P" / "compile_commands.json").read_text(encoding="utf-8"))
    inc = hi.msvc_include()
    jobs = []
    for e in cdb:
        rel = os.path.relpath(os.path.normpath(e["file"]), TREE).replace("\\", "/")
        if rel.startswith("src/"):        # 3rdparty TUs too: they include OpenTTD headers
            args = hi.translate(hi.split_cmd(e["command"]), str(TREE), str(TREE), inc)
            # generated headers: the renamed build may not have produced them yet; the original build's are
            # used (rule G guarantees no renamed spelling occurs in them)
            gen_r, gen_o = str(LAB / "builds" / "15.3" / "P" / "generated"), str(CONTROLS / "lab_orig" / "builds" / "15.3" / "P" / "generated")
            args = [x.replace(gen_r, gen_o) for x in args]
            jobs.append((str(TREE / rel), args))
    rounds = []
    for rnd in range(1, a.rounds + 1):
        out_map.write_text(json.dumps(mapping, indent=0, sort_keys=True), encoding="utf-8")
        subprocess.run([sys.executable, str(HERE / "rename_apply.py"), "--mapping", str(out_map)], check=True)
        inverse = {v: k for k, v in mapping.items()}
        errs_by_tu, drop = {}, collections.defaultdict(list)
        with concurrent.futures.ProcessPoolExecutor(max_workers=a.jobs) as ex:
            for path, errs in ex.map(check_tu, jobs, chunksize=4):
                if errs:
                    errs_by_tu[os.path.relpath(path, TREE)] = errs[:5]
                for msg in errs:
                    for name in QUOTED.findall(msg):
                        if name in mapping:
                            drop[name].append(msg[:160])
                        elif name in inverse:
                            drop[inverse[name]].append(msg[:160])
        rounds.append({"round": rnd, "mapping_size": len(mapping), "tus_with_errors": len(errs_by_tu),
                       "dropped": {k: v[:2] for k, v in drop.items()}, "errors_sample": dict(list(errs_by_tu.items())[:20])})
        print("round %d: mapping %d, TUs with errors %d, spellings dropped %d" % (rnd, len(mapping), len(errs_by_tu), len(drop)), flush=True)
        if not drop:
            break
        for k in drop:
            mapping.pop(k, None)
    (CONTROLS / "renamed" / "15.3" / ("check_rounds_%s.json" % mpath.stem)).write_text(json.dumps(rounds, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
