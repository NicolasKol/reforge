"""
rename_pipeline.py - part B end to end: rename set -> mapping -> compiler fixpoint -> MSVC build -> oracle
-> equivalence.  Re-creates exactly what this session did step by step.

Who calls it: a person.
    .venv\\Scripts\\python.exe rename_pipeline.py --scheme neutral|meaning [--from-step collect|filter|check|build|oracle|equiv]
Prerequisites: lab_orig built (rename_build.py --lab lab_orig) and its oracle run (step `oracle` does both labs).

Steps
  collect  rename_collect.py: rules P, X, M, G, S_macro_arg, S_literal, D, K, T_3RDPARTY (see its docstring);
           writes rename_set.json and mapping_neutral.json.  (The meaning scheme then needs rename_meaning.py
           `words`, the synonym tables, and `compose`.)
  filter   two rules that need the original build tree:
             T  identifier tokens of src/3rdparty files (vendored code calls OpenTTD helpers, e.g. TO_LE32);
             I  identifier tokens of every source file that ninja lists as an input of a code-generation step
                (`ninja -t inputs generated/...`): the script-API generator recognises classes by name, the
                settings tables and templates are not C++ and are not rewritten.
  check    rename_check.py: compiler fixpoint (drop spellings that Clang's diagnostics show to be pasted or
           macro-declared), leaves the tree renamed with the converged mapping.
  build    rename_build.py --lab lab_renm (pilot recipe, primary configuration P, headless smoke run).
  oracle   the pilot's oracle_pilot.py on both labs (REFORGE_LAB_OPENTTD pointed at each lab).
  equiv    rename_equiv.py.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bench.controls import rename_collect as rc  # noqa: E402

C = rc.CONTROLS
R = C / "renamed" / "15.3"
PY = sys.executable
NINJA = r"C:\Program Files\Microsoft Visual Studio\18\Insiders\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe"
PDBDUMP = C / "modelset" / "out" / "tools" / "pdbdump.exe"
STEPS = ("collect", "filter", "check", "build", "oracle", "equiv")


def lex_all(paths):
    ids = set()
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        for s in ex.map(rc.raw_identifiers, paths):
            ids |= s
    return ids


def step_filter(mapping_in: Path, mapping_out: Path):
    m = json.loads(mapping_in.read_text(encoding="utf-8"))
    repo = C / "checkouts" / "openttd-15.3"
    third = [p for p in (repo / "src" / "3rdparty").rglob("*") if p.suffix.lower() in (".cpp", ".h", ".hpp", ".c", ".inc", ".hxx")]
    t_ids = lex_all(third)
    b, src = C / "lab_orig" / "builds" / "15.3" / "P", C / "lab_orig" / "src" / "openttd-15.3"
    tg = subprocess.run([NINJA, "-C", str(b), "-t", "targets", "all"], capture_output=True, text=True).stdout.splitlines()
    gen = [l.split(":")[0] for l in tg if l.startswith("generated/") and not l.split(":")[0].endswith((".obj", ".res"))]
    inputs = set()
    for i in range(0, len(gen), 50):
        out = subprocess.run([NINJA, "-C", str(b), "-t", "inputs"] + gen[i:i + 50], capture_output=True, text=True).stdout
        inputs.update(os.path.normpath(x) for x in out.splitlines())
    root = str(src / "src").lower() + os.sep
    gin = sorted(p for p in inputs if p.lower().startswith(root) and "3rdparty" not in p and not p.lower().endswith(".txt"))
    i_ids = lex_all(gin)
    drop_t = sorted(k for k in m if k in t_ids)
    drop_i = sorted(k for k in m if k in i_ids and k not in t_ids)
    out = {k: v for k, v in m.items() if k not in t_ids and k not in i_ids}
    mapping_out.write_text(json.dumps(out, indent=0, sort_keys=True), encoding="utf-8")
    (R / ("filter_report_%s.json" % mapping_out.stem)).write_text(json.dumps({
        "T_3rdparty_files": len(third), "T_dropped": drop_t,
        "I_generator_inputs": [os.path.relpath(p, src) for p in gin], "I_dropped": drop_i,
        "mapping_in": len(m), "mapping_out": len(out)}, indent=0), encoding="utf-8")
    print("filter: %d -> %d (T %d, I %d)" % (len(m), len(out), len(drop_t), len(drop_i)))


def run(*a, env=None):
    print("$", " ".join(str(x) for x in a), flush=True)
    subprocess.run([str(x) for x in a], check=True, env=env)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scheme", choices=["neutral", "meaning"], default="neutral")
    ap.add_argument("--from-step", choices=STEPS, default="collect")
    a = ap.parse_args(argv)
    todo = STEPS[STEPS.index(a.from_step):]
    base = R / ("mapping_%s.json" % a.scheme)
    filt = R / ("mapping_%s_filtered.json" % a.scheme)
    final = R / ("mapping_%s_final.json" % a.scheme)
    if "collect" in todo:
        run(PY, HERE / "rename_collect.py")
        if a.scheme == "meaning":
            run(PY, HERE / "rename_meaning.py", "compose")
    if "filter" in todo:
        step_filter(base, filt)
    if "check" in todo:
        run(PY, HERE / "rename_check.py", "--mapping", filt)
        final.write_text(filt.with_suffix(".checked.json").read_text(encoding="utf-8"), encoding="utf-8")
    if "build" in todo:
        run(PY, HERE / "rename_build.py", "--lab", "lab_renm")
    if "oracle" in todo:
        for lab in ("lab_orig", "lab_renm"):
            env = dict(os.environ, REFORGE_LAB_OPENTTD=str(C / lab))
            run(PY, HERE.parents[1] / "oracles" / "oracle_pdb" / "project" / "oracle_pilot.py", "--release", "15.3", "--config", "P", "--pdbdump", PDBDUMP, env=env)
    if "equiv" in todo:
        run(PY, HERE / "rename_equiv.py", "--mapping", final)


if __name__ == "__main__":
    main()
