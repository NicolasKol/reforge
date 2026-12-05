"""
dump_all.py - build pdbdump.exe from pdbdump.cpp and run it on every PDB of a build tree.

Who calls it: run_slice.py (stage "dump"), or a person:  python oracle_pdb/dump_all.py --out <dir>
Reads:  <out>/builds_index.json, <out>/builds/<program>/<cell>/truth/<program>.pdb, the DIA SDK's dia2.h
Writes: <out>/tools/pdbdump.exe (+ generated dia_*_props.inc), <out>/builds/<program>/<cell>/truth/pdb_raw.jsonl

The property lists that pdbdump.cpp includes are generated here from dia2.h: every getter of the form
`HRESULT get_<name>(<simple type> *pRetVal)` of IDiaSymbol, IDiaSectionContrib, IDiaSegment and
IDiaFrameData.  That is how "discover what the PDB contains" is done without a hand-picked list.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc import build_msvc  # noqa: E402

GETTER = re.compile(r"HRESULT STDMETHODCALLTYPE get_(\w+)\(\s*/\* \[retval\]\[out\] \*/ ([\w ]+?) (\*+)pRetVal\) = 0;")
MACRO = {("BOOL", "*"): "P_BOOL", ("DWORD", "*"): "P_DWORD", ("ULONGLONG", "*"): "P_ULL", ("LONG", "*"): "P_LONG",
         ("LONGLONG", "*"): "P_LL", ("BSTR", "*"): "P_BSTR", ("GUID", "*"): "P_GUID", ("IDiaSymbol", "**"): "P_SYM",
         ("VARIANT", "*"): "P_VARIANT"}
INTERFACES = {"IDiaSymbol": "dia_symbol_props.inc", "IDiaSectionContrib": "dia_contrib_props.inc",
              "IDiaSegment": "dia_segment_props.inc", "IDiaFrameData": "dia_framedata_props.inc"}
MIN_GETTERS = {"IDiaSymbol": 150, "IDiaSectionContrib": 15, "IDiaSegment": 8, "IDiaFrameData": 10}


def generate_props(dia2_h: Path, dest: Path) -> dict:
    text = dia2_h.read_text(encoding="utf-8", errors="replace")
    report = {}
    for iface, fname in INTERFACES.items():
        start = text.find("\n    %s : public IUnknown\n" % iface)
        if start < 0:
            raise SystemExit("dia2.h: interface %s not found" % iface)
        end = text.find("\n    };", start)
        block = text[start:end]
        lines, skipped = [], []
        declared = len(re.findall(r"STDMETHODCALLTYPE get_\w+\(", block))
        for m in GETTER.finditer(block):
            macro = MACRO.get((m.group(2).strip(), m.group(3)))
            if macro:
                lines.append("%s(%s)" % (macro, m.group(1)))
            else:
                skipped.append("%s:%s%s" % (m.group(1), m.group(2).strip(), m.group(3)))
        if len(lines) < MIN_GETTERS[iface]:
            raise SystemExit("dia2.h: only %d simple getters parsed for %s (expected at least %d); the header "
                             "format is not what this generator assumes" % (len(lines), iface, MIN_GETTERS[iface]))
        (dest / fname).write_text("\n".join(lines) + "\n", encoding="utf-8")
        report[iface] = {"getters_declared": declared, "getters_called": len(lines), "typed_but_not_called": skipped,
                         "declared_with_another_signature": declared - len(lines) - len(skipped)}
    return report


def build_tool(out_root: Path) -> tuple[Path, Path, dict]:
    tc = build_msvc.locate_toolchain()
    if not tc.get("dia_sdk_dir"):
        raise SystemExit("DIA SDK not found next to the toolset")
    env = build_msvc.make_env(tc)
    tools = out_root / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    dia = Path(tc["dia_sdk_dir"])
    report = generate_props(dia / "include" / "dia2.h", tools)
    exe = tools / "pdbdump.exe"
    cmd = [str(Path(tc["bin_dir"]) / "cl.exe"), "/nologo", "/std:c++20", "/EHsc", "/W3", "/O2", "/MT",
           "/I" + str(tools), "/Fo" + str(tools) + "\\", "/Fe" + str(exe), str(HERE / "pdbdump.cpp"),
           "/link", "diaguids.lib", "ole32.lib", "oleaut32.lib", "advapi32.lib"]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, errors="replace")
    (tools / "pdbdump_build.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    if r.returncode != 0 or not exe.is_file():
        print(r.stdout + r.stderr)
        raise SystemExit("pdbdump.exe did not build")
    dll = dia / "bin" / "amd64" / "msdia140.dll"
    report["pdbdump_sha256"] = build_msvc.sha256_file(exe)
    report["msdia140_sha256"] = build_msvc.sha256_file(dll)
    (tools / "pdbdump_build.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return exe, dll, report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args(argv)
    out_root = Path(args.out).resolve()
    exe, dll, report = build_tool(out_root)
    for iface, r in report.items():
        if isinstance(r, dict):
            print("%s: %d getters declared, %d called" % (iface, r["getters_declared"], r["getters_called"]))
    index = json.loads((out_root / "builds_index.json").read_text(encoding="utf-8"))

    def one(b):
        cdir = out_root / b["dir"]
        pdb = cdir / "truth" / (b["program"] + ".pdb")
        dest = cdir / "truth" / "pdb_raw.jsonl"
        r = subprocess.run([str(exe), str(pdb), str(dest), str(dll)], capture_output=True, text=True, errors="replace")
        return b, r.returncode, r.stderr.strip(), dest.stat().st_size if dest.is_file() else 0

    failed = 0
    total = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for b, rc, err, size in ex.map(one, [b for b in index["builds"] if b["status"] == "SUCCESS"]):
            total += size
            if rc != 0:
                failed += 1
                print("FAILED %s %s rc=%d %s" % (b["program"], b["cell"], rc, err))
    print("dumped %d PDBs, %d failed, %.1f MB of raw records" % (len(index["builds"]), failed, total / 1e6))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
