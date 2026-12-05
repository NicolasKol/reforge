"""
pipeline_godot.py - the OpenTTD pilot's truth and grading stages on the Godot builds, one command.

    python pipeline_godot.py                                   every Godot build with a SUCCESS receipt
    python pipeline_godot.py --releases 4.7.2 --configs P_editor --stages oracle totals

Stages per build (release, cfgdir), in order:
  oracle      spike pdbdump (OpenTTD lab's compiled copy, unchanged) + oracle_pilot.process derived for Godot
  totals      control_totals.main derived for Godot (stdlib only, independent of the oracle code)
  claims      claims_pilot.run on analyst/<rel>_<cfg>/target.exe (unchanged; analyst copy only)
  layout      compiler class-layout report per unit, once per (release, target)  [check C input]
  crosscheck  crosscheck_pilot.check derived for Godot: A exception table, B map, C class layout,
              D second PDB reader (llvm-pdbutil), explain() rules unchanged
  mutation    mutation_pilot's seeded faults through A and B with the pilot's rules
  grade       grade_pilot.baseline (unchanged) -> truth/<rel>/<cfg>/claims/grades*.json
Then (truth side) pairs_pilot.run derived for Godot for the release pair, per cfgdir present in both.
Writes the derived source of every pilot function used to <lab>/truth/derived_code.json.

What is Godot-specific here (everything else is the pilot's code):
  * GodotOrigins: the project is the SCons build tree (a checkout of the tag, built in place); vendored
    third-party code is anything under a `thirdparty` folder of it; no package manager (no vcpkg class).
  * the raw DIA dump goes to the build tree on C: (it is regenerable and several GB; E: is nearly full).
  * the layout report: Godot's compile commands put the source in the middle (`/c <file>`) and use `/c`,
    not `-c`, so the pilot's layout() (last token = source, drops `-c`) does not apply; godot_layout()
    uses the database's `file` field and drops `/c <file>` and `/Fo...` instead.
"""
from __future__ import annotations

from oracle_pdb.project import godot_compat as gc  # noqa: I001  (must be first: points the pilot modules at the Godot lab)

import argparse
import collections
import ctypes
import hashlib
from ctypes import wintypes
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from oracle_pdb.project import oracle_pilot  # noqa: E402
from oracle_pdb.project import control_totals  # noqa: E402
from bench.lab.openttd import crosscheck_pilot  # noqa: E402
from funcjudge_msvc import grade_pilot  # noqa: E402
from bench.lab.openttd import claims_pilot  # noqa: E402
from bench.lab.openttd import pairs_pilot  # noqa: E402
from oracle_pdb import crosscheck as spike_cc  # noqa: E402
from oracle_pdb import mutation_check  # noqa: E402
from targets.binary.pe_x64_msvc.godot import overlap  # noqa: E402
from oracle_pdb import pe_min  # noqa: E402
from targets.binary.pe_x64_msvc.common import memwatch  # noqa: E402
from targets.binary.pe_x64_msvc.godot import build_godot  # noqa: E402

LAB = gc.LAB
for m in (oracle_pilot, grade_pilot, pairs_pilot, crosscheck_pilot):
    assert Path(m.LAB) == LAB, (m.__name__, m.LAB)
PDBDUMP = LAB.parent / "openttd" / "tools" / "spike_pdbdump" / "tools" / "pdbdump.exe"
DLL = r"C:\Program Files\Microsoft Visual Studio\18\Insiders\DIA SDK\bin\amd64\msdia140.dll"
STAGES = ("oracle", "totals", "claims", "layout", "crosscheck", "mutation", "grade", "pairs")
from targets.binary.pe_x64_msvc.godot import diskgate  # noqa: E402
from oracle_pdb.project import oracle_mem  # noqa: E402
from targets.binary.pe_x64_msvc.godot import cutoff  # noqa: E402
from bench.lab.godot import truth_archive  # noqa: E402
import contextlib  # noqa: E402
STAGE_DISK_MARGIN = 3 * diskgate.GB   # inferred upper bound for one stage's outputs (raw PDB dump, layout reports)
norm = oracle_pilot.norm


def build_tree_of(release, config):
    """The SCons tree the build's objects were compiled in (receipt source.build_dir): its own worktree,
    or for a relink build (Piltcg) the tree of the build whose objects it relinked."""
    r = LAB / "truth" / release / config / "build_receipt.json"
    if r.is_file():
        bd = json.loads(r.read_text(encoding="utf-8")).get("source", {}).get("build_dir")
        if bd:
            return Path(bd)
    return LAB / "builds" / release / config


def drop_incomplete_dump(rawp):
    """oracle_pilot reuses any existing raw dump; one cut off by a stopped stage (2026-12-02 08:14) has no end record
    and made the next oracle fail on its truncated last line. Remove such a dump (regenerable) so the oracle redumps."""
    rawp = Path(rawp)
    if not rawp.is_file():
        return
    with open(rawp, "rb") as f:
        f.seek(max(0, rawp.stat().st_size - (1 << 16)))
        last = f.read().rstrip(b"\r\n").rsplit(b"\n", 1)[-1]
    try:
        complete = json.loads(last).get("k") == "end"
    except ValueError:
        complete = False
    if not complete:
        print("raw dump %s has no end record (%d bytes): removed, the oracle redumps" % (rawp, rawp.stat().st_size), flush=True)
        rawp.unlink()


def raw_dir(release, config):
    d = LAB / "builds" / release / "_reforge_raw" / config
    d.mkdir(parents=True, exist_ok=True)
    return d


def abs_compiland(name, library, tree_prefix):
    """Godot's SCons compiles with relative /Fo (cwd = the build tree), so the PDB names its project compilands
    relatively ("bin\\obj\\core\\...obj") while their library is an absolute path in the tree. The pilot's
    rules test `compiland name starts with the build tree`, which never holds for those (oracle run of
    2026-12-01 06:01: 147,613 records `unknown`, 1,274 `godot`). A relative compiland name whose library lies in
    the build tree is that tree's object: return its absolute form; any other name is returned normalised and
    unchanged (import descriptors such as KERNEL32.dll are relative too, but their library is the SDK's)."""
    n, lib = norm(name), norm(library)
    if n and n != "* linker *" and not re.match(r"^[a-z]:\\|^\\\\", n) and lib.startswith(tree_prefix):
        return tree_prefix + n
    return n


GODOT_ADAPTER = {
    "version": "godot.1",
    "changes": [
        "origin and compiland_is_project_object: relative compiland names whose library is in the build tree are "
        "read as objects of the tree (abs_compiland); result change, hence a new adapter version",
        "vtable slots: public_names capped at 8 like function_ids/function_names, n_public_names gives the full count; "
        "the full lists (only those longer than 8) are in oracle_vtable_publics.json, once per target address, and "
        "load_vtables() puts them back for cross-check C: representation change only, check C sees the same names",
    ],
}
VT_PUBLICS_FILE = "oracle_vtable_publics.json"


def load_vtables(truth):
    """oracle_vtables.json with every slot's full public_names list restored from oracle_vtable_publics.json
    (shared list objects, one per address: no copy per slot)."""
    vt = json.loads((truth / "oracle_vtables.json").read_text(encoding="utf-8"))
    side = truth / VT_PUBLICS_FILE
    if side.is_file():
        full = {int(k): v for k, v in json.loads(side.read_text(encoding="utf-8"))["public_names_by_target_rva"].items()}
        for t_ in vt["vtables"]:
            for s_ in t_["slots"]:
                if s_["target_rva"] in full:
                    s_["public_names"] = full[s_["target_rva"]]
    return vt


class GodotOrigins(oracle_pilot.Origins):
    """oracle_pilot.Origins with Godot's project roots (same signature; src/vcpkg arguments ignored)."""
    def __init__(self, src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root):
        super().__init__(src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root)
        tree = norm(str(build_dir)) + "\\"
        self.src, self.build, self.third = tree, tree, tree + "thirdparty\\"
        self.vcpkg = "\0(no package manager)\\"

    def of(self, f, comp_name, comp_lib, first_file, n_rows):
        if comp_name and comp_name != "* Linker *":
            comp_name = abs_compiland(comp_name, comp_lib, self.build)
        o, ev = super().of(f, comp_name, comp_lib, first_file, n_rows)
        if o == "openttd":
            rest = norm(first_file)[len(self.src):] if norm(first_file).startswith(self.src) else ""
            if "thirdparty\\" in rest:          # e.g. modules/<m>/thirdparty
                return "vendored_3rdparty", "project object, first line under a thirdparty folder of the tree"
            return "godot", "project object, first line in the build tree outside thirdparty (Godot source or generated)"
        if o == "vendored_3rdparty":
            return o, "project object, first line under thirdparty/"
        return o, ev


# --------------------------------------------------------------------------- derived pilot functions
process = gc.derive(oracle_pilot.process, [
    ('exe, pdb = tdir / "openttd.exe", tdir / "openttd.pdb"', 'exe, pdb = tdir / "godot.exe", tdir / "godot.pdb"', 1),
    ('rawp = out / "pdb_raw.jsonl"', 'rawp = raw_dir(release, config) / "pdb_raw.jsonl"', 1),
    ('src_dir = LAB / "src" / ("openttd-" + release)', 'src_dir = build_tree_of(release, config)', 1),
    ('bdir = LAB / "builds" / release / config', 'bdir = build_tree_of(release, config)', 1),
    (r'project_dirs = [norm(str(src_dir)) + "\\src\\", norm(str(bdir)) + "\\"]', r'project_dirs = [norm(str(bdir)) + "\\"]', 1),
    ("orig = Origins(", "orig = GodotOrigins(", 1),
    # adapter godot.1 (see GODOT_ADAPTER): relative compiland names of the tree's objects
    ('compiland_user = {i: norm(c["name"]).startswith(norm(str(bdir)) + "\\\\") for i, c in raw["compilands"].items()}',
     'compiland_user = {i: abs_compiland(c["name"], c.get("library"), norm(str(bdir)) + "\\\\").startswith(norm(str(bdir)) + "\\\\") '
     'for i, c in raw["compilands"].items()}', 1),
    # adapter godot.1: public_names capped like the other slot lists; full lists kept once per address
    ("vtables, vstats = spike_oracle.build_vtables(raw, pe, by_rva, pub_by_rva, thunk_by_rva)",
     "_VT_PUBLICS = {}; vtables, vstats = spike_oracle.build_vtables(raw, pe, by_rva, pub_by_rva, thunk_by_rva)", 1),
    ('s_["function_names"] = s_["function_names"][:8]',
     's_["function_names"] = s_["function_names"][:8]; _VT_PUBLICS.setdefault(s_["target_rva"], s_["public_names"]); '
     's_["n_public_names"] = len(s_["public_names"]); s_["public_names"] = s_["public_names"][:8]', 1),
    ('"schema_version": spike_oracle.SCHEMA_VERSION + "+pilot.0",',
     '"schema_version": spike_oracle.SCHEMA_VERSION + "+pilot.0+" + GODOT_ADAPTER["version"], "godot_adapter": GODOT_ADAPTER,', 1),
    ('(out / "oracle_vtables.json").write_text(json.dumps({**head, "vtables": vtables, "type_descriptors": typedesc}), encoding="utf-8")',
     '(out / "oracle_vtables.json").write_text(json.dumps({**head, "vtables": vtables, "type_descriptors": typedesc}), encoding="utf-8"); '
     '(out / VT_PUBLICS_FILE).write_text(json.dumps({**head, "note": GODOT_ADAPTER["changes"][1], "public_names_by_target_rva": '
     '{str(k): v for k, v in sorted(_VT_PUBLICS.items()) if len(v) > 8}}), encoding="utf-8")', 1),
    # oracle_mem.1 (2026-12-01 18:30): memory management only, outputs byte-identical (see oracle_mem.py)
    oracle_mem.M1, *oracle_mem.M2, *oracle_mem.M2_GODOT,
], {"GodotOrigins": GodotOrigins, "raw_dir": raw_dir, "build_tree_of": build_tree_of, "abs_compiland": abs_compiland,
    "GODOT_ADAPTER": GODOT_ADAPTER, "VT_PUBLICS_FILE": VT_PUBLICS_FILE, **oracle_mem.GLOBALS})

totals = gc.derive(control_totals.main, [
    ('(tdir / "openttd.exe")', '(tdir / "godot.exe")', 1),
    ('(tdir / "openttd.map")', '(tdir / "godot.map")', 1),
])


def target_of(config):
    return "editor" if "_editor" in config else "template_release"


def godot_layout_dir(release, config):
    return LAB / "builds" / release / ("layout_" + build_godot.TARGETS[target_of(config)] + ("-msvc14.51" if "-msvc14.51" in config else ""))


def godot_layout(release, config, jobs=8):
    """/d1reportAllClassLayout per C++ unit of this build's compile database (one per release and target;
    the class layout does not depend on optimisation or LTCG).  Output on C: (several GB), index in truth."""
    out = godot_layout_dir(release, config)
    out.mkdir(parents=True, exist_ok=True)
    cc = json.loads((LAB / "truth" / release / config / "compile_commands.json").read_text(encoding="utf-8"))
    rc = json.loads((LAB / "truth" / release / config / "build_receipt.json").read_text(encoding="utf-8"))
    ts = {v: k for k, v in build_godot.TOOLSETS.items()}.get(rc["job"].get("toolset_requested"), "14.44")
    _, _, settings = build_godot.toolchain(ts)
    env = dict(os.environ, **{k: settings[k] for k in ("PATH", "INCLUDE", "LIB", "LIBPATH")})
    env.pop("REFORGE_MSVC_DIR", None)

    def one(i_e):
        i, e = i_e
        toks = re.findall(r'"[^"]*"|\S+', e["command"])
        f = e["file"]
        keep, skip = [], False
        for t in toks[1:]:
            if skip:
                skip = False
                continue
            if t == "/c":
                skip = True          # "/c <file>": the source is re-added at the end
                continue
            if t.startswith(crosscheck_pilot.DROP) or t.startswith(("/Fo", "/Zi")):
                continue
            keep.append(t)
        if not f.lower().endswith((".cpp", ".cc", ".cxx")):
            return {"unit": f, "skipped": "not C++"}
        cmd = [str(Path(settings["PATH"].split(os.pathsep)[0]) / "cl.exe")] + keep + ["/Zs", "/d1reportAllClassLayout", f]
        dest = out / ("%04d.layout.txt" % i)
        r = subprocess.run(subprocess.list2cmdline(cmd), cwd=e["directory"], env=env, capture_output=True, text=True,
                           errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
        dest.write_text(r.stdout, encoding="utf-8")
        errs = [ln for ln in r.stdout.splitlines() if ": error C" in ln or ": fatal error C" in ln][:3]
        return {"unit": f, "layout": dest.name, "exit_code": r.returncode, "bytes": len(r.stdout), "errors": errs}
    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(jobs, build_godot.JOBS_MAX)) as ex:
        res = list(ex.map(one, enumerate(cc)))
    ran = [r for r in res if "skipped" not in r]
    idx = {"release": release, "from_compile_db_of": config, "units_in_db": len(res), "cpp_units": len(ran),
           "failed": sum(1 for r in ran if r["exit_code"] != 0), "seconds": round(time.perf_counter() - t0, 1),
           "bytes": sum(r["bytes"] for r in ran), "switch": "/d1reportAllClassLayout", "per_unit": res}
    (out / "layout_index.json").write_text(json.dumps(idx, indent=1), encoding="utf-8")
    tl = LAB / "truth" / release / ("layout_" + build_godot.TARGETS[target_of(config)])
    tl.mkdir(parents=True, exist_ok=True)
    (tl / "layout_index.json").write_text(json.dumps(idx, indent=1), encoding="utf-8")
    print("layout %s %s: %d C++ units, %d failed, %.0f MB, %.0f s" % (release, config, idx["cpp_units"], idx["failed"],
                                                                     idx["bytes"] / 1e6, idx["seconds"]), flush=True)
    return idx


# check B, indexed (2026-12-01 15:55, stage version godot-checkmap.1): the spike's check_map finds the oracle record
# of each "PDB function start with no function-flagged map symbol" by a linear next(...) over all records, once per
# start.  On Godot's 484,498 records with the shift-by-16 fault (nearly every start unmatched) that is ~10^10 steps:
# the mutation stage ran 4.6 h on one core without finishing that fault.  The index keeps next()'s semantics exactly
# (the FIRST record in oracle order with ranges at that rva; every rva in known has one).  Performance only: same
# counts, same lists, same unexplained items, so not a new oracle or check version of the results.
CHECK_MAP_VERSION = "godot-checkmap.1"
check_map_indexed = gc.derive(spike_cc.check_map, [
    ('    for rva in sorted(known - fn_rvas):\n        f = next(x for x in oracle["functions"] if x["ranges"] and x["pdb"]["rva"] == rva)',
     '    first_at = {}\n    for x in oracle["functions"]:\n        if x["ranges"]:\n            first_at.setdefault(x["pdb"]["rva"], x)\n'
     '    for rva in sorted(known - fn_rvas):\n        f = first_at[rva]', 1),
])


check = gc.derive(crosscheck_pilot.check, [
    ("b = spike_cc.check_map(", "b = check_map_indexed(", 1),
    ('pe = pe_min.PE(tdir / "openttd.exe")', 'pe = pe_min.PE(tdir / "godot.exe")', 1),
    ('spike_cc.parse_map(tdir / "openttd.map")', 'spike_cc.parse_map(tdir / "godot.map")', 1),
    ('check_second_reader(pe, oracle, tdir / "openttd.pdb")', 'check_second_reader(pe, oracle, tdir / "godot.pdb")', 1),
    ("lay = layout_dir(release, toolset_of(config), layout_variant(config, release))", "lay = godot_layout_dir(release, config)", 1),
    ("layout(release, toolset=toolset_of(config), variant=layout_variant(config, release))", "godot_layout(release, config)", 1),
    ('str(LAB / "src" / ("openttd-" + release) / "src")', 'str(build_tree_of(release, config))', 2),
    ('vt = json.loads((truth / "oracle_vtables.json").read_text(encoding="utf-8"))', 'vt = load_vtables(truth)', 1),
], {"godot_layout_dir": godot_layout_dir, "godot_layout": godot_layout, "build_tree_of": build_tree_of,
    "load_vtables": load_vtables, "check_map_indexed": check_map_indexed})


def mutation(release, config):
    """mutation_pilot.main's loop, with Godot's file names (the pilot's main() parses argv, so it is
    restated here; the faults and the checks are the spike's, the rules the pilot's)."""
    tdir = LAB / "truth" / release / config
    oracle = json.loads((tdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    pubs = json.loads((tdir / "truth" / "oracle_publics.json").read_text(encoding="utf-8"))
    cl = json.loads((tdir / "truth" / "oracle_classes.json").read_text(encoding="utf-8"))
    pe = pe_min.PE(tdir / "godot.exe")
    mp = spike_cc.parse_map(tdir / "godot.map")
    rows = {}
    meta = {"check_map": CHECK_MAP_VERSION, "note": "check B via check_map_indexed (performance only; see pipeline_godot.py)",
            "faults": {}}
    for name, fn in mutation_check.MUTATIONS.items():
        o = mutation_check.mutate(oracle, fn)
        t0 = time.perf_counter()
        a = spike_cc.check_exception_table(pe, o)
        t1 = time.perf_counter()
        b = check_map_indexed(pe, o, pubs, mp)
        t2 = time.perf_counter()
        if name == "none (control)":
            # the control has few unmatched starts, so the spike's own check_map is cheap there: same result required
            b_up = spike_cc.check_map(pe, o, pubs, mp)
            meta["control_equal_to_upstream_check_map"] = json.dumps(b_up, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
            if not meta["control_equal_to_upstream_check_map"]:
                raise RuntimeError("check_map_indexed differs from the spike's check_map on the control")
        meta["faults"][name] = {"seconds_A": round(t1 - t0, 1), "seconds_B": round(t2 - t1, 1)}
        expl, open_ = crosscheck_pilot.explain(a, b, {"unexplained": []}, o, cl, [], pe)
        rows[name] = {"function ranges": len({(f["pdb"]["rva"], f["pdb"]["length"]) for f in o["functions"]}),
                      "check A unexplained (spike rules)": len(a["unexplained"]), "check B unexplained (spike rules)": len(b["unexplained"]),
                      "explained by pilot rules": expl, "open after pilot rules": len(open_)}
        print(release, config, name, rows[name]["check A unexplained (spike rules)"], rows[name]["check B unexplained (spike rules)"],
              rows[name]["open after pilot rules"], flush=True)
    (tdir / "truth" / "mutation_check.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    (tdir / "truth" / "mutation_check.meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return rows


pairs_run = gc.derive(pairs_pilot.run, [
    ('pe_min.PE(LAB / "truth" / old / cfg / "openttd.exe")', 'pe_min.PE(LAB / "truth" / old / cfg / "godot.exe")', 1),
    ('pe_min.PE(LAB / "truth" / new / new_cfg / "openttd.exe")', 'pe_min.PE(LAB / "truth" / new / new_cfg / "godot.exe")', 1),
])


def builds(releases, configs):
    out = []
    for rd in sorted((LAB / "truth").iterdir()):
        if not rd.is_dir() or (releases and rd.name not in releases):
            continue
        for cd in sorted(rd.iterdir()):
            r = cd / "build_receipt.json"
            if r.is_file() and (not configs or cd.name in configs) and json.loads(r.read_text(encoding="utf-8")).get("status") == "SUCCESS":
                out.append((rd.name, cd.name))
    return out


STAGE_CAP_MB = 12288           # coordinator 2026-12-01: one stage's memory under about 12 GB
STAGE_MEM_LOG = LAB / "truth" / "pipeline_stage_memory.jsonl"
PIPE_LOCK = LAB / "truth" / "pipeline_godot.lock"


@contextlib.contextmanager
def pipeline_lock(log=print):
    """One Godot pipeline at a time on this machine (template and editor never in parallel): an exclusive lock on
    a file, waited for."""
    import msvcrt
    PIPE_LOCK.parent.mkdir(parents=True, exist_ok=True)
    f = open(PIPE_LOCK, "a+")
    said = False
    while True:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            if not said:
                log("another pipeline_godot holds %s; waiting" % PIPE_LOCK)
                said = True
            time.sleep(30)
    try:
        yield
    finally:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        f.close()


def measured_peak(stage):
    """Largest job peak measured for this stage on any earlier Godot build (MB), or None."""
    best = None
    if STAGE_MEM_LOG.is_file():
        for ln in STAGE_MEM_LOG.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("stage") == stage and r.get("exit_code") == 0 and r.get("peak_job_commit_mb"):
                best = max(best or 0, r["peak_job_commit_mb"])
    return best


STAGE_CAP_FILE = LAB / "truth" / "stage_cap.json"
STAGE_PEAKS = LAB / "truth" / "stage_peaks.jsonl"


def _mem_records(rel, cfg, st):
    out = []
    if STAGE_MEM_LOG.is_file():
        for ln in STAGE_MEM_LOG.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if (r.get("release"), r.get("config"), r.get("stage")) == (rel, cfg, st):
                out.append(r)
    return out


def _own_peak(rel, cfg, st):
    """Peak working set / private bytes the stage's own interpreter recorded at exit (stage_peaks.jsonl), newest."""
    best = None
    if STAGE_PEAKS.is_file():
        for ln in STAGE_PEAKS.read_text(encoding="utf-8").splitlines():
            r = json.loads(ln)
            if (r.get("release"), r.get("config"), st in (r.get("stages") or [])) == (rel, cfg, True):
                best = r
    return best


def stage_override(rel, cfg, st):
    """coordinator 2026-12-02 ~12:32 (truth/stage_cap.json): per-stage cap and gates for the P_editor oracles.
    Returns (dict or None, refusal or None). A 'derive_from' entry takes the other release's measured peaks:
    cap = peak job commit + 4,096; phys gate = max(12,000, peak working set + stage margin); commit gate = cap + 4,096.
    'no_retry': a stage that already failed at this cap (or above) is not started again."""
    if not STAGE_CAP_FILE.is_file():
        return None, None
    ent = json.loads(STAGE_CAP_FILE.read_text(encoding="utf-8")).get("stages", {}).get("%s/%s" % (cfg, st), {}).get(rel)
    if not ent:
        return None, None
    ov = dict(ent)
    if ov.get("derive_from"):
        src = [r for r in _mem_records(ov["derive_from"], cfg, st) if r.get("exit_code") == 0]
        own = _own_peak(ov["derive_from"], cfg, st)
        if not src or not own:
            return None, "no successful %s %s %s run with recorded peaks to derive from" % (ov["derive_from"], cfg, st)
        pc, ws = src[-1]["peak_job_commit_mb"], own["peak_working_set_mb"]
        margin = overlap.stage_phys_margin(LAB, build_godot.GUARD_MB)
        ov.update({"cap_mb": pc + build_godot.GUARD_COMMIT_MB, "need_phys_mb": max(12000, ws + margin),
                   "derived": {"from": ov["derive_from"], "peak_job_commit_mb": pc, "peak_working_set_mb": ws,
                               "phys_margin_mb": margin}})
        ov["need_commit_mb"] = ov["cap_mb"] + build_godot.GUARD_COMMIT_MB
    if ov.get("phys_from"):            # coordinator ~13:55: physical gate = measured editor peak + margin where one exists
        src = [r for r in _mem_records(ov["phys_from"], cfg, st) if r.get("exit_code") == 0]
        own = _own_peak(ov["phys_from"], cfg, st)
        if src and own:
            margin = overlap.stage_phys_margin(LAB, build_godot.GUARD_MB)
            ov["need_phys_mb"] = max(12000, own["peak_working_set_mb"] + margin)
            ov["phys_derived"] = {"from": ov["phys_from"], "peak_working_set_mb": own["peak_working_set_mb"], "phys_margin_mb": margin}
    if ov.get("no_retry"):
        failed = [r for r in _mem_records(rel, cfg, st) if r.get("exit_code") != 0 and r.get("cap_mb", 0) >= ov["cap_mb"]
                  and r.get("t", "") >= ov.get("failures_counted_from", "")]   # earlier failures: an older oracle version
        if failed:
            return ov, "already failed at cap %s MB (%s); no automatic retry (coordinator)" % (failed[-1]["cap_mb"], failed[-1]["t"])
    return ov, None


def _note(**kw):
    with open(LAB / "truth" / "overnight_godot.log", "a", encoding="utf-8") as f:
        f.write(json.dumps(dict({"t": time.strftime("%Y-%m-%dT%H:%M:%S")}, **kw)) + "\n")


def record_own_peak(rel, cfg, stages):
    """In the stage's interpreter, at exit (also after a MemoryError): its own peak working set and private bytes."""
    import atexit

    def write():
        try:
            from targets.binary.pe_x64_msvc.common import memwatch as mw
            pmc = mw.PMC()
            pmc.cb = ctypes.sizeof(mw.PMC)
            h = ctypes.windll.kernel32.GetCurrentProcess()
            if mw.psapi.GetProcessMemoryInfo(wintypes.HANDLE(h), ctypes.byref(pmc), pmc.cb):
                with open(STAGE_PEAKS, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "release": rel, "config": cfg,
                                        "stages": stages, "peak_working_set_mb": pmc.PeakWorkingSetSize // 2**20,
                                        "peak_private_mb": pmc.PeakPagefileUsage // 2**20}) + "\n")
        except Exception as e:  # noqa: BLE001  (a failed measurement must not change the stage's exit)
            print("peak record failed: %r" % e, flush=True)
    atexit.register(write)


def check_recorded_dump(rel, cfg, rawp):
    """coordinator 2026-12-02 ~12:32: before a recorded dump is reused, its size and sha256 must match the record
    (truth/<rel>/<cfg>/raw_dump_record.json); the check goes into the log. Mismatch -> the stage stops (no redump)."""
    recp = LAB / "truth" / rel / cfg / "raw_dump_record.json"
    if not recp.is_file() or not Path(rawp).is_file():
        return
    rec = json.loads(recp.read_text(encoding="utf-8"))
    size = Path(rawp).stat().st_size
    h = hashlib.sha256()
    with open(rawp, "rb") as f:
        for b in iter(lambda: f.read(1 << 24), b""):
            h.update(b)
    ok = size == rec["bytes"] and h.hexdigest() == rec["sha256"]
    _note(event="raw_dump_check", release=rel, cfgdir=cfg, bytes=size, sha256=h.hexdigest(),
          recorded={"bytes": rec["bytes"], "sha256": rec["sha256"]}, match=ok)
    print("raw dump check %s %s: %s" % (rel, cfg, "match" if ok else "MISMATCH"), flush=True)
    if not ok:
        raise SystemExit("raw dump differs from its record %s; stage stopped, no redump" % recp)


def run_stages_in_children(todo, args):
    """Parent side: every stage in its own capped process (stagerun), gated before it on free physical memory
    (the stage's measured peak + the 6 GB guard, at least --mem-need-mb) and commit headroom (the cap + 4 GB),
    the way builds are gated. Stops at the first failing stage of a build."""
    from bench.lab.godot import stagerun
    plan = [(rel, cfg, st) for rel, cfg in todo for st in STAGES[:7] if st in args.stages]
    if "pairs" in args.stages:
        plan.append((None, None, "pairs"))
    logs = LAB / "truth" / "stage_logs"
    logs.mkdir(parents=True, exist_ok=True)
    for rel, cfg, st in plan:
        peak = measured_peak(st)
        # coordinator 2026-12-02 ~08:10: physical margin above the measured peak from truth/stage_margin.json (3,000 MB)
        margin = overlap.stage_phys_margin(LAB, build_godot.GUARD_MB)
        need_phys = max(args.mem_need_mb, (peak or 0) + margin)
        while overlap.truth_hold(LAB):                 # a stage was stopped for hard paging: wait for the coordinator
            print("truth_hold.json present: stage %s %s %s waits" % (rel, cfg, st), flush=True)
            time.sleep(60)
        # commit: the stage's measured peak x 1.25 (other builds may be larger), the cap while unmeasured; + 4 GB
        need_commit = (min(args.stage_cap_mb, int(peak * 1.25)) if peak else args.stage_cap_mb) + build_godot.GUARD_COMMIT_MB
        cap = args.stage_cap_mb
        ov, refusal = stage_override(rel, cfg, st)
        if refusal:
            print("stage %s %s %s not started: %s" % (rel, cfg, st, refusal), flush=True)
            _note(event="note", what="stage %s %s %s not started: %s" % (rel, cfg, st, refusal))
            return 6
        if ov:
            cap, need_phys, need_commit = ov["cap_mb"], ov["need_phys_mb"], ov["need_commit_mb"]
            _note(event="stage_override", release=rel, cfgdir=cfg, stage=st, cap_mb=cap, need_phys_mb=need_phys,
                  need_commit_mb=need_commit, derived=ov.get("derived"), why=ov.get("why"))
        # a wait longer than 10 min is logged (with the largest holders) so the coordinator can be told what holds it
        ok, waited, m = memwatch.wait_for_memory(need_phys, need_commit, 6 * 3600, log=cutoff.GateWaitLogger(
            LAB / "truth" / "overnight_godot.log", "%s_%s_%s" % (rel or "pairs", cfg or "all", st)))
        if not ok:
            print("not enough memory for %s %s %s after 6 h: %s; stopping" % (rel, cfg, st, m), flush=True)
            return 3
        cmd = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--in-child", "--stages", st]
        if st == "pairs":
            cmd += ["--releases"] + sorted({r for r, _ in todo}) + ["--configs"] + sorted({c for _, c in todo})
        else:
            cmd += ["--releases", rel, "--configs", cfg]
        if args.keep_raw_dump:
            cmd.append("--keep-raw-dump")
        tag = "%s_%s_%s" % (rel or "pairs", cfg or "all", st)
        print("stage %s: start (gate phys %d MB = peak %s + margin %d, commit %d MB, waited %s s; cap %d MB%s)" % (
            tag, need_phys, peak, margin, need_commit, waited, cap, "; override" if ov else ""), flush=True)
        t_run = time.strftime("%Y-%m-%dT%H:%M:%S")
        r = stagerun.run_capped(cmd, cap, logs / (tag + ".log"), cwd=str(Path(__file__).resolve().parent))
        rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "release": rel, "config": cfg, "stage": st, **r,
               "gate": {"need_phys_mb": need_phys, "phys_margin_mb": margin, "need_commit_mb": need_commit, "waited_s": waited,
                        "memory_at_start": m, "override": ov},
               "own_peak": None, "memory_after": memwatch.os_memory()}
        if st != "pairs":
            op = _own_peak(rel, cfg, st)
            rec["own_peak"] = op if op and op.get("t", "") >= t_run else None
        if ov and ov.get("no_retry") and r["exit_code"] != 0:
            (LAB / "truth" / "truth_hold.json").write_text(json.dumps(
                {"t": rec["t"], "why": "%s failed at cap %d MB (exit %s, cap reached %s); no automatic retry" % (tag, cap, r["exit_code"], r["cap_reached"]),
                 "release_by": "delete this file on the coordinator's word"}), encoding="utf-8")
            _note(event="note", what="STAGE %s FAILED AT CAP %d MB (exit %s, cap reached %s): truth_hold.json written, no retry; tell the coordinator"
                  % (tag, cap, r["exit_code"], r["cap_reached"]))
        with open(STAGE_MEM_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        tail = " || ".join((logs / (tag + ".log")).read_text(encoding="utf-8", errors="replace").strip().splitlines()[-4:])
        print("stage %s: exit %s in %.0f s, peak %s MB (job %s MB)%s | %s" % (
            tag, r["exit_code"], r["seconds"], r["peak_process_commit_mb"], r["peak_job_commit_mb"],
            " CAP REACHED" if r["cap_reached"] else "", tail[:800]), flush=True)
        if r["exit_code"] != 0:
            return 6 if r["cap_reached"] else 7
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--releases", nargs="*")
    ap.add_argument("--configs", nargs="*")
    ap.add_argument("--stages", nargs="*", default=list(STAGES))
    ap.add_argument("--mem-need-mb", type=int, default=build_godot.GUARD_MB + 6000,
                    help="before each stage, wait until at least this much physical memory is free")
    ap.add_argument("--stage-cap-mb", type=int, default=STAGE_CAP_MB,
                    help="memory cap of one stage's process (and its children), Windows job object")
    ap.add_argument("--in-child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--keep-raw-dump", action="store_true")
    args = ap.parse_args(argv)
    todo = builds(args.releases, args.configs)
    if not todo and (args.releases or args.configs):
        # coordinator 2026-12-01: a named build without a SUCCESS receipt is an error, not "nothing to do, exit 0"
        print("no SUCCESS build matches releases=%s configs=%s; nothing run" % (args.releases, args.configs), flush=True)
        return 5
    if not args.in_child:
        refused = [cfg for _, cfg in todo if cutoff.truth_refused(LAB, cfg)[0]]
        if refused:   # coordinator ~18:40: optional truth (editor noltcg, Od, Piltcg) is not started after the cutoff
            print("optional truth %s not started: past the cutoff in truth/optional_cutoff.json" % refused, flush=True)
            with open(LAB / "truth" / "overnight_godot.log", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "optional_skipped_after_cutoff",
                                    "what": "truth", "configs": refused}) + "\n")
            return 8
        # coordinator 2026-12-01: one pipeline at a time, each stage in its own capped process, gated on memory
        with pipeline_lock(log=lambda s: print(s, flush=True)):
            return run_stages_in_children(todo, args)
    log = []
    if len(todo) == 1:                              # in the stage's own interpreter: record its peaks at exit
        record_own_peak(todo[0][0], todo[0][1], list(args.stages))
    for rel, cfg in todo:
        for st in [s for s in STAGES[:7] if s in args.stages]:
            # disk: every drive this stage may write to keeps its floor + STAGE_DISK_MARGIN; drives must be approved
            pol = diskgate.policy()
            sdrives = sorted({diskgate.drive_of(p) for p in (LAB / "truth" / rel / cfg, raw_dir(rel, cfg), godot_layout_dir(rel, cfg),
                                                             LAB / "claims")})
            free0 = diskgate.free_all(sdrives)
            bad = {d: round(f / diskgate.GB, 2) for d, f in free0.items()
                   if d not in pol["approved_drives"] or f < pol["floors_gb"].get(d, 20) * diskgate.GB + STAGE_DISK_MARGIN}
            if bad:
                print("disk gate refused %s %s %s: %s (policy %s); stopping" % (rel, cfg, st, bad, pol), flush=True)
                return 4
            t0 = time.perf_counter()
            if st == "oracle":
                drop_incomplete_dump(raw_dir(rel, cfg) / "pdb_raw.jsonl")
                check_recorded_dump(rel, cfg, raw_dir(rel, cfg) / "pdb_raw.jsonl")
                rep = process(rel, cfg, PDBDUMP, DLL)
                if not args.keep_raw_dump:
                    (raw_dir(rel, cfg) / "pdb_raw.jsonl").unlink(missing_ok=True)
                print(rel, cfg, "oracle", rep["verdict"], rep["function_counts"], rep["origin_counts_function_records"], flush=True)
            elif st == "totals":
                totals(LAB / "truth" / rel / cfg)
            elif st == "claims":
                claims_pilot.run(LAB / "analyst" / ("%s_%s" % (rel, cfg)) / "target.exe", LAB / "claims" / ("%s_%s" % (rel, cfg)))
            elif st == "layout":
                if not (godot_layout_dir(rel, cfg) / "layout_index.json").is_file():
                    godot_layout(rel, cfg)
            elif st == "crosscheck":
                check(rel, cfg)
            elif st == "mutation":
                mutation(rel, cfg)
            elif st == "grade":
                # oracle-foldfix 2026-12-02 ~13:10: no Godot grade until its full equivalence suite has passed
                if (LAB / "truth" / "grade_hold.json").is_file():
                    print("grade %s %s held: truth/grade_hold.json present; not graded" % (rel, cfg), flush=True)
                    _note(event="grade_held", release=rel, cfgdir=cfg, what="baseline grade not run: truth/grade_hold.json present")
                    continue
                grade_pilot.baseline(rel, cfg)
            log.append({"release": rel, "config": cfg, "stage": st, "seconds": round(time.perf_counter() - t0, 1),
                        "peak_rss_mb_of_this_process": oracle_pilot.peak_rss_mb(),
                        "disk_free_gb_before": {d: round(f / diskgate.GB, 2) for d, f in free0.items()},
                        "disk_free_gb_after": {d: round(f / diskgate.GB, 2) for d, f in diskgate.free_all(sdrives).items()}})
            print("%s %s %s %.1f s" % (rel, cfg, st, log[-1]["seconds"]), flush=True)
    if "pairs" in args.stages:
        rels = sorted({r for r, _ in todo}, key=lambda s: [int(x) for x in s.split(".")])
        for cfg in sorted({c for _, c in todo}):
            if len(rels) >= 2 and all((r, cfg) in todo for r in rels[:2]):
                # a packed partner is unpacked in place for this stage only (truth_archive.unpacked_in_place)
                need = sum(json.loads((LAB / "truth" / r / cfg / "build_receipt.json").read_text(encoding="utf-8"))
                           .get("truth_archive", {}).get("unpacked_bytes", 0)
                           for r in rels[:2] if truth_archive.is_packed(LAB / "truth" / r / cfg))
                d = diskgate.drive_of(LAB / "truth")
                if need and diskgate.free_bytes(d) - need < diskgate.policy()["floors_gb"].get(d, 20) * diskgate.GB + STAGE_DISK_MARGIN:
                    print("disk gate refused pairs %s %s %s: unpacking needs %.2f GB" % (rels[0], rels[1], cfg, need / diskgate.GB))
                    return 4
                with contextlib.ExitStack() as es:
                    for r in rels[:2]:
                        es.enter_context(truth_archive.unpacked_in_place(r, cfg))
                    pairs_run(rels[0], rels[1], cfg)
    (LAB / "truth" / "derived_code.json").write_text(json.dumps(gc.DERIVED_LOG, indent=1), encoding="utf-8")
    old = json.loads((LAB / "truth" / "pipeline_log.json").read_text(encoding="utf-8")) if (LAB / "truth" / "pipeline_log.json").is_file() else []
    (LAB / "truth" / "pipeline_log.json").write_text(json.dumps(old + log, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
