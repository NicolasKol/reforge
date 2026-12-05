"""
crosscheck_pilot.py - the spike's three cross-checks of the PDB oracle, on the OpenTTD builds.

Who calls it: run_pilot.py (stages "layout" and "crosscheck"), or a person:
    python crosscheck_pilot.py layout --release 15.3          (once per release; flag-only configs share it,
                                                               a config with cmake_defs gets layout-<cfg>)
    python crosscheck_pilot.py check  --release 15.3 --config P
Reads:  <lab>/builds/<rel>/P/compile_commands.json          (layout: the exact compiler command per unit)
        <lab>/truth/<rel>/<cfg>/truth/oracle_*.json, openttd.exe, openttd.map
Writes: <lab>/truth/<rel>/layout/<n>.layout.txt              compiler's class layout report per unit
        <lab>/truth/<rel>/<cfg>/truth/crosscheck.json

check_exception_table, check_map, parse_map, check_layout: the spike's crosscheck.py, imported unchanged.
The layout report is produced with each unit's own command line from compile_commands.json, with the
object-producing switches removed and /Zs /d1reportAllClassLayout added (the spike's switch).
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
import time
from pathlib import Path
from targets.lab import lab_root

HERE = Path(__file__).resolve().parent
from oracle_pdb import crosscheck as spike_cc  # noqa: E402  (unchanged)
from oracle_pdb import pe_min  # noqa: E402
from targets.binary.pe_x64_msvc import build_msvc  # noqa: E402
from targets.binary.pe_x64_msvc.openttd import build_openttd  # noqa: E402
from funcjudge_msvc import grade_pilot  # noqa: E402  (norm_class: one spelling for class names)

LAB = build_openttd.LAB
DROP = ("/Fo", "/Fd", "-c", "/showIncludes", "/GL", "/MP", "/Yu", "/Fp", "/FI", "-Z7", "/Z7", "/FS")


def toolset_of(config):
    """'P-msvc14.44' -> '14.44'; 'P' -> None (the default toolset)."""
    return config.split("-msvc", 1)[1] if "-msvc" in config else None


def layout_variant(config, release=None):
    """A config whose CMake definitions change OpenTTD's preprocessor defines (Pnoassert: no WITH_ASSERT) gets
    its own layout, because class layouts depend on them (Pool::checked, CargoPacket::in_vehicle exist only
    with WITH_ASSERT).  Flag-only configs share the primary build's layout.  Added 2026-12-01 (review E1).
    Configs with the same cmake_defs share one layout: the first such config in CONFIGS order whose build
    folder exists for this release (16.0-RC1 Piltcgnoassert uses layout-Pnoassert); else the config's own."""
    base, _, ts = config.partition("-msvc")
    defs = build_openttd.CONFIGS.get(base, {}).get("cmake_defs")
    if not defs:
        return None
    if release:
        suffix = build_openttd.toolset_suffix(ts or None)
        for name, cfg in build_openttd.CONFIGS.items():
            if cfg.get("cmake_defs") == defs and (LAB / "builds" / release / (name + suffix) / "compile_commands.json").is_file():
                return name
    return base


def layout_dir(release, toolset=None, variant=None):
    return LAB / "truth" / release / ("layout" + ("-" + variant if variant else "") + build_openttd.toolset_suffix(toolset))


def layout(release, jobs=4, toolset=None, variant=None):  # memory cap: at most 4 parallel cl.exe
    """The compiler's class layout report per unit, from that toolset's primary build's compile commands
    (the toolset's own standard library headers), with that toolset's environment.  With a variant, from
    that config's own build's compile commands."""
    bd = LAB / "builds" / release / ((variant or "P") + build_openttd.toolset_suffix(toolset))
    out = layout_dir(release, toolset, variant)
    out.mkdir(parents=True, exist_ok=True)
    saved = os.environ.get("REFORGE_MSVC_DIR")
    if toolset:
        os.environ["REFORGE_MSVC_DIR"] = str(Path(build_msvc.locate_toolchain()["vs_root"]) / "VC" / "Tools" / "MSVC" / build_openttd.TOOLSETS[toolset])
    tc = build_msvc.locate_toolchain()
    if toolset:
        if saved is None:
            os.environ.pop("REFORGE_MSVC_DIR", None)
        else:
            os.environ["REFORGE_MSVC_DIR"] = saved
    env = build_openttd.full_env(tc)
    cc = json.loads((bd / "compile_commands.json").read_text(encoding="utf-8"))

    def one(i_e):
        i, e = i_e
        toks = e["command"].split(" ")
        src = toks[-1]
        toks = [t for t in toks[:-1] if t and not t.startswith(DROP)]
        cmd = " ".join(toks + ["/Zs", "/d1reportAllClassLayout", src])
        dest = out / ("%04d.layout.txt" % i)
        r = subprocess.run(cmd, cwd=e["directory"], env=env, capture_output=True, text=True, errors="replace")
        dest.write_text(r.stdout, encoding="utf-8")
        errs = [ln for ln in r.stdout.splitlines() if ": error C" in ln or ": fatal error C" in ln][:3]
        return {"unit": e["file"], "layout": dest.name, "exit_code": r.returncode, "bytes": len(r.stdout), "errors": errs}
    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        res = list(ex.map(one, enumerate(cc)))
    idx = {"release": release, "compile_commands": str(bd / "compile_commands.json"), "units": len(res), "failed": sum(1 for r in res if r["exit_code"] != 0),
           "seconds": round(time.perf_counter() - t0, 1), "bytes": sum(r["bytes"] for r in res), "switch": "/d1reportAllClassLayout",
           "per_unit": res}
    (out / "layout_index.json").write_text(json.dumps(idx, indent=1), encoding="utf-8")
    print("layout %s: %d units, %d failed, %.0f MB, %.0f s" % (release, idx["units"], idx["failed"], idx["bytes"] / 1e6, idx["seconds"]))
    return idx


def norm_layout(parsed):
    """The spike's parse_layout output, with class names in grade_pilot.norm_class spelling."""
    classes, vftables, conflicts, unparsed, unnamed = parsed
    nc = grade_pilot.norm_class
    c2 = {}
    for name, rec in classes.items():
        rec = dict(rec, name=nc(name), bases=[dict(b, name=nc(b["name"])) for b in rec["bases"]],
                   virtual_bases=[dict(b, name=nc(b["name"])) for b in rec["virtual_bases"]])
        c2[nc(name)] = rec
    v2 = {}
    for (cls, base), slots in vftables.items():
        v2[(nc(cls), nc(base) if base else base)] = [nc(x) for x in slots]
    return c2, v2, [nc(x) for x in conflicts], unparsed, unnamed


def check_layout_normalised(cl, vt, paths, project_dir):
    """Run the spike's check_layout unchanged, with its parse_layout's output and the oracle's class
    names put into one spelling (the spike module is patched for this call only, not edited)."""
    orig = spike_cc.parse_layout
    nc = grade_pilot.norm_class
    cl2 = {"classes": [dict(c, name=nc(c["name"]), bases=[dict(b, name=nc(b["name"])) for b in c["bases"]],
                            virtual_functions=c["virtual_functions"]) for c in cl["classes"]]}
    vt2 = {"vtables": [dict(t, class_name=nc(t["class_name"]), for_base=nc(t["for_base"]) if t["for_base"] else t["for_base"],
                            slots=[dict(s_, function_names=[nc(n) for n in s_["function_names"]],
                                        thunk=nc(s_["thunk"]) if s_["thunk"] else s_["thunk"]) for s_ in t["slots"]])
                       for t in vt["vtables"]]}
    spike_cc.parse_layout = lambda ps: norm_layout(orig(ps))
    try:
        return spike_cc.check_layout(cl2, vt2, paths, project_dir)
    finally:
        spike_cc.parse_layout = orig


ADDR_ARG = re.compile(r"<&.*? (\w+)>")
OPERATOR = re.compile(r"::([^\w\s:`'<>(){}]+)$")


def biased_jump_table(pe, lo, hi):
    """Bytes of [lo, hi): code up to a terminator, then (after padding) a 4-aligned table whose entries
    are RVAs into the code before it, AND an instruction indexing [reg + idx*4 + disp] with disp 1..16
    bytes past the table start (a switch whose lowest case is folded into the displacement).
    Returns evidence dict or None.  The spike's decode_range locates a table only at disp exactly."""
    import capstone
    import struct as st
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    blob = pe.read(lo, hi - lo)
    pos, table = 0, None
    while pos < len(blob):
        i = next(md.disasm(blob[pos:pos + 16], lo + pos), None)
        if i is None:
            break
        pos += i.size
        if i.mnemonic in ("ret", "jmp", "int3", "nop", "call"):
            q = (pos + 3) & ~3
            tail = blob[q:]
            if len(tail) >= 8 and set(blob[pos:q]) <= {0xCC, 0x90, 0}:
                n = len(tail) // 4
                vals = st.unpack_from("<%dI" % n, tail)
                good = sum(1 for v in vals if lo <= v < lo + q)
                if good >= n - 1:
                    table = (lo + q, n, good)
                    break
    if not table:
        return None
    disps = []
    for i in md.disasm(blob[:table[0] - lo], lo):
        for op in i.operands:
            if op.type == 3 and op.mem.index != 0 and op.mem.scale == 4 and table[0] < op.mem.disp <= table[0] + 16:
                disps.append(op.mem.disp - table[0])
    if not disps:
        return None
    return {"table_rva": table[0], "entries": table[1], "entries_pointing_into_the_code": table[2], "displacement_bias_bytes": sorted(set(disps))}


def explain(a, b, c, oracle, cl, conflicts, pe=None):
    """Explanation rules for disagreements the spike's checks leave unexplained.  Each rule looks at
    recorded evidence; whatever no rule covers stays in 'open'."""
    labels = {lb["rva"] for f in oracle["functions"] for lb in f["pdb"].get("labels", [])}
    fields_by_class = collections.defaultdict(dict)
    for k in cl["classes"]:
        for fd in k["fields"]:
            fields_by_class[grade_pilot.norm_class(k["name"])][(fd["name"], fd["offset"])] = fd.get("type") or ""
    conflict_names = {x.split(" ", 1)[1] if " " in x else x for x in conflicts}
    out = collections.Counter()
    open_ = []
    for u in a["unexplained"]:
        ev = biased_jump_table(pe, *u["range"]) if pe is not None and u["what"] in (
            "decode does not account for the range", "no exception entry, but the bytes call, adjust the stack or do not decode") else None
        if ev:
            out["A: range ends in a jump table indexed with a biased displacement (lowest switch case folded into disp); the spike's decoder expects disp == table start"] += 1
            u["evidence"] = ev
        else:
            open_.append(u)
    for u in b["unexplained"]:
        if u["what"] == "map function symbol unknown to the oracle" and u["name"].startswith("__catch$") and u["rva"] in labels:
            out["B: __catch$ map symbol at an address where the PDB has a label of another name (folded catch blocks)"] += 1
        else:
            open_.append(u)
    for u in c["unexplained"]:
        cls = u.get("cls", "")
        if cls in conflict_names:
            out["C: two different classes share this name in different units (layout keeps one)"] += 1
        elif u["what"] == "fields differ" and not u.get("only_layout") and all(
                "<unnamed" in (fields_by_class[cls].get(tuple(x)) or "") for x in u.get("only_pdb", [])):
            out["C: fields only in the PDB whose type is an unnamed struct/union (the layout parser skips those rows)"] += 1
        elif u["what"] == "fields differ" and len(u.get("only_pdb", [])) == len(u.get("only_layout", [])) == 1 \
                and u["only_pdb"][0][1] == u["only_layout"][0][1] and u["only_pdb"][0][0][:-1] == u["only_layout"][0][0][:-1] \
                and {u["only_pdb"][0][0][-1], u["only_layout"][0][0][-1]} == {"A", "W"}:
            out["C: one field named ...A in the PDB and ...W in the layout (Windows ANSI/Unicode macro; the PDB's record comes from a unit compiled without UNICODE)"] += 1
        elif u["what"] == "fields differ" and all(
                ("<lambda" in (fields_by_class[cls].get(tuple(x)) or "")) or "<unnamed" in (fields_by_class[cls].get(tuple(x)) or "")
                for x in u.get("only_pdb", [])) and all(x[0] == ">)" for x in u.get("only_layout", [])):
            out["C: layout rows the spike's parser skips or misreads (members of lambda or unnamed type print as '<...> name'; a '(vtordisp for vbase ...)' row reads as field '>)')"] += 1
        elif u["what"] == "bases differ" and sorted(ADDR_ARG.sub(lambda m: "<&" + m.group(1) + ">", n) for n, _ in u["layout"]) \
                == sorted(n for n, _ in u["pdb"]) and sorted(o for _, o in u["layout"]) == sorted(o for _, o in u["pdb"]):
            out["C: base names equal once the layout's spelling of an address template argument (&Type name) is written as the PDB writes it (&name)"] += 1
        elif u["what"] == "slot function differs" and OPERATOR.search(u["layout"]) and (
                OPERATOR.sub(lambda m: "::operator" + m.group(1), u["layout"]) in u.get("image", []) or u.get("image") == ["_purecall"]):
            out["C: operator member spelled X::++ by the layout and X::operator++ by the PDB (or pure, _purecall in the image)"] += 1
        elif u["what"] == "destructor slot differs" and u["layout"].startswith("(vtordisp) ") and \
                spike_cc._dtor_names(u["layout"][len("(vtordisp) "):]) & set(u.get("image", [])):
            out["C: destructor slot with the layout's '(vtordisp) ' prefix; the deleting destructor of the same class is in the image"] += 1
        elif u["what"] == "thunk slot differs" and u.get("kind") == "thunk" and any(
                n.startswith("??_E" + cls.split("::")[-1] + "@@W") for n in u.get("image", [])):
            out["C: adjustor thunk folded with identical thunks of other classes; this class's thunk is among the names at the address"] += 1
        else:
            open_.append(u)
    return dict(out), open_


LLVM_PDBUTIL = lab_root() / "controls" / "tools" / "llvm" / "clang+llvm-23.1.6-x86_64-pc-windows-msvc" / "bin" / "llvm-pdbutil.exe"
PROC = re.compile(r"\| S_(GPROC32|LPROC32|THUNK32)(?:_ID)? \[size = \d+\] `(.*)`$")
ADDR = re.compile(r"addr = ([0-9A-Fa-f]{4}):(\d+)")
CSIZE = re.compile(r"(?:code size|size) = (\d+)")


def check_second_reader(pe, oracle, pdb):
    """D. A second, independent PDB reader (LLVM's llvm-pdbutil; no DIA): every procedure and thunk
    record it lists against the oracle's function and thunk records, by (rva, length, name)."""
    if not LLVM_PDBUTIL.is_file():
        return {"skipped": "llvm-pdbutil not found at %s" % LLVM_PDBUTIL}
    r = subprocess.run([str(LLVM_PDBUTIL), "dump", "--symbols", str(pdb)], capture_output=True, text=True, errors="replace")
    sec = {s["index"]: s["rva"] for s in pe.sections}
    procs, thunks, pending, unparsed = collections.Counter(), collections.Counter(), None, 0
    for line in r.stdout.splitlines():
        m = PROC.search(line)
        if m:
            pending = (m.group(1), m.group(2))
            continue
        if pending:
            a, s_ = ADDR.search(line), CSIZE.search(line)
            if a and s_:
                rva = sec.get(int(a.group(1), 16), 0) + int(a.group(2))
                key = (rva, int(s_.group(1)), pending[1])
                (thunks if pending[0] == "THUNK32" else procs)[key] += 1
                pending = None
            elif "addr =" in line or "type =" in line:
                unparsed += 1
                pending = None
    ora = collections.Counter((f["pdb"]["rva"], f["pdb"]["length"], f["name"]) for f in oracle["functions"] if f["ranges"])
    ora_rl = collections.Counter((f["pdb"]["rva"], f["pdb"]["length"]) for f in oracle["functions"] if f["ranges"])
    llv_rl = collections.Counter((k[0], k[1]) for k in procs.elements())
    oth = collections.Counter((t["rva"], t["length"], t["name"]) for t in oracle["thunks"])
    only_o, only_l = ora - procs, procs - ora
    return {"tool": str(LLVM_PDBUTIL), "llvm_pdbutil_sha256": sha256(LLVM_PDBUTIL), "exit_code": r.returncode,
            "procedure_records_second_reader": sum(procs.values()), "function_records_oracle": sum(ora.values()),
            "equal_on_rva_length_name": sum((ora & procs).values()),
            "only_in_oracle": sum(only_o.values()), "only_in_second_reader": sum(only_l.values()),
            "equal_on_rva_length_ignoring_name": sum((ora_rl & llv_rl).values()),
            "thunk_records_second_reader": sum(thunks.values()), "thunk_records_oracle": sum(oth.values()),
            "thunks_equal_on_rva_length_name": sum((oth & thunks).values()),
            "records_whose_address_line_was_not_understood": unparsed,
            "examples_only_in_oracle": [list(k) for k in list(only_o)[:10]],
            "examples_only_in_second_reader": [list(k) for k in list(only_l)[:10]]}


def sha256(p):
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def check(release, config):
    tdir = LAB / "truth" / release / config
    truth = tdir / "truth"
    t = {}
    t0 = time.perf_counter()
    oracle = json.loads((truth / "oracle_functions.json").read_text(encoding="utf-8"))
    vt = json.loads((truth / "oracle_vtables.json").read_text(encoding="utf-8"))
    # oracle_pilot caps the per-slot lists at 8; check C needs every name at the slot's address
    names_at = collections.defaultdict(list)
    for f in oracle["functions"]:
        if f["ranges"]:
            names_at[f["pdb"]["rva"]].append(f["name"])
    for t_ in vt["vtables"]:
        for s_ in t_["slots"]:
            s_["function_names"] = names_at.get(s_["target_rva"], [])
    cl = json.loads((truth / "oracle_classes.json").read_text(encoding="utf-8"))
    pubs = json.loads((truth / "oracle_publics.json").read_text(encoding="utf-8"))
    t["load"] = round(time.perf_counter() - t0, 1)
    pe = pe_min.PE(tdir / "openttd.exe")
    t0 = time.perf_counter()
    a = spike_cc.check_exception_table(pe, oracle)
    t["A"] = round(time.perf_counter() - t0, 1)
    t0 = time.perf_counter()
    b = spike_cc.check_map(pe, oracle, pubs, spike_cc.parse_map(tdir / "openttd.map"))
    t["B"] = round(time.perf_counter() - t0, 1)
    t0 = time.perf_counter()
    lay = layout_dir(release, toolset_of(config), layout_variant(config, release))
    if not (lay / "layout_index.json").is_file():
        layout(release, toolset=toolset_of(config), variant=layout_variant(config, release))
    paths = sorted(lay.glob("*.layout.txt"))
    c_raw = spike_cc.check_layout(cl, vt, paths, str(LAB / "src" / ("openttd-" + release) / "src"))
    c = check_layout_normalised(cl, vt, paths, str(LAB / "src" / ("openttd-" + release) / "src"))
    t["C"] = round(time.perf_counter() - t0, 1)
    t0 = time.perf_counter()
    d = check_second_reader(pe, oracle, tdir / "openttd.pdb")
    t["D"] = round(time.perf_counter() - t0, 1)
    expl, open_ = explain(a, b, c, oracle, cl, c["layout_printed_differently_by_two_units"], pe)
    out = {"release": release, "config": config, "binary_sha256": oracle["binary_sha256"], "seconds": t, "layout_dir": str(lay),
           "A_exception_table": a, "B_map_file": b, "C_class_layout": c, "D_second_pdb_reader": d,
           "C_class_layout_raw_spelling": {"counts": c_raw["counts"], "unexplained": len(c_raw["unexplained"])},
           "explained_by_rule": expl, "open": open_, "open_total": len(open_),
           "open_by_what": dict(collections.Counter("%s: %s" % (u["check"], u["what"]) for u in open_)),
           "unexplained_total": len(a["unexplained"]) + len(b["unexplained"]) + len(c["unexplained"]),
           "unexplained_by_check": {"A": len(a["unexplained"]), "B": len(b["unexplained"]), "C": len(c["unexplained"])}}
    (truth / "crosscheck.json").write_text(json.dumps(out, indent=1, default=list), encoding="utf-8")
    print(release, config, "unexplained by the spike's rules:", out["unexplained_by_check"], "explained here:", expl,
          "open:", out["open_by_what"], "seconds:", t)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=("layout", "check"))
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", default="P")
    args = ap.parse_args(argv)
    if args.stage == "layout":
        layout(args.release, variant=layout_variant(args.config, args.release))
    else:
        check(args.release, args.config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
