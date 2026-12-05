"""TRUTH SIDE. Data symbols and class layouts from the PDB, by two independent readers.

Route A: the spike's DIA dumper (pdbdump.exe, Microsoft's DIA SDK) -> raw JSONL -> here.
Route B: llvm-pdbutil 23.1.6 `dump -globals` and `dump -types` (LLVM's own PDB reader).

Output (truth/<build>/): pdbinfo_dia.json, pdbinfo_llvm.json, pdbinfo_crosscheck.json
  globals: [{name, rva, type}]        classes: {name: {length, fields: [[off, name, type, bitpos]], bases: [[off, type]]}}
The analyst side never imports this package.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from targets.lab import lab_root

PDBDUMP = lab_root() / "openttd" / "tools" / "spike_pdbdump" / "tools" / "pdbdump.exe"
MSDIA = r"C:\Program Files\Microsoft Visual Studio\18\Insiders\DIA SDK\bin\amd64\msdia140.dll"
LLVM_PDBUTIL = lab_root() / "controls" / "tools" / "llvm" / "clang+llvm-23.1.6-x86_64-pc-windows-msvc" / "bin" / "llvm-pdbutil.exe"


def from_dia(raw_jsonl: Path) -> dict:
    globals_, udts, children = {}, {}, {}
    with open(raw_jsonl, encoding="utf-8") as f:
        for line in f:
            if '"symTag":7' not in line and '"k":"udt"' not in line:
                continue
            o = json.loads(line)
            k = o.get("k")
            if k in ("global", "sym") and o.get("symTag") == 7 and "relativeVirtualAddress" in o and o.get("locationType") == 1:
                globals_[(o["relativeVirtualAddress"], o.get("name"))] = {
                    "name": o.get("name"), "rva": o["relativeVirtualAddress"], "type": o.get("type_str"),
                    "scope": "global" if k == "global" else "compiland"}
            elif k == "udt":
                udts[o["symIndexId"]] = (o.get("name"), o.get("length", 0))
            elif k == "udt_child" and o.get("symTag") in (7, 18):
                c = children.setdefault(o["udt"], {"fields": [], "bases": []})
                if o["symTag"] == 7 and o.get("locationType") in (4, 6):     # this-relative / bitfield
                    c["fields"].append([o.get("offset", 0), o.get("name"), o.get("type_str"), o.get("bitPosition")])
                elif o["symTag"] == 18:
                    c["bases"].append([o.get("offset", 0), o.get("type_str") or o.get("name")])
    classes = {}
    for uid, (name, length) in udts.items():
        ch = children.get(uid, {"fields": [], "bases": []})
        old = classes.get(name)
        if old is None or length > old["length"] or (length == old["length"] and len(ch["fields"]) > len(old["fields"])):
            classes[name] = {"length": length, "fields": sorted(ch["fields"], key=lambda x: (x[0], x[3] or 0)),
                             "bases": sorted(ch["bases"])}
    return {"route": "dia:pdbdump", "globals": sorted(globals_.values(), key=lambda g: g["rva"]), "classes": classes}


def functions_from_dia(raw_jsonl: Path):
    """Function records (start RVA, all names at that start, longest length) for naming code."""
    fs = {}
    with open(raw_jsonl, encoding="utf-8") as f:
        for line in f:
            if '"symTag":5' not in line or '"k":"global"' not in line:
                continue
            o = json.loads(line)
            r = o.get("relativeVirtualAddress")
            if r is not None:
                fs.setdefault(r, []).append([o.get("name"), o.get("length", 0)])
    return [{"rva": r, "names": [n for n, _ in v][:6], "n": len(v), "len": max(l for _, l in v)} for r, v in sorted(fs.items())]


def _sections(exe: Path):
    from bench.outcome.oside.varmap import PE        # only the PE header reader; no analyst inference involved
    return [s["va"] for s in PE(exe).sections]


def from_llvm(globals_txt: Path, types_txt: Path, exe: Path) -> dict:
    secva = _sections(exe)
    globals_ = []
    lines = Path(globals_txt).read_text(encoding="utf-8", errors="replace").splitlines()
    for i, ln in enumerate(lines):
        if "| S_GDATA32" in ln or "| S_LDATA32" in ln:
            name = ln[ln.index("`") + 1: ln.rindex("`")]
            nxt = lines[i + 1]
            tname = nxt[nxt.index("(") + 1: nxt.index(")")] if "(" in nxt else None
            sec, off = nxt.split("addr = ")[1].strip().split(":")
            sec, off = int(sec), int(off)
            if 1 <= sec <= len(secva):
                globals_.append({"name": name, "rva": secva[sec - 1] + off, "type": tname,
                                 "scope": "global" if "S_GDATA32" in ln else "local"})
    # type records: structures/classes with their field lists
    recs, cur = {}, None
    for ln in Path(types_txt).read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.strip()
        if s.startswith("0x") and " | LF_" in s:
            tid = int(s.split(" |")[0], 16)
            kind = s.split("| ")[1].split(" ")[0]
            name = s[s.index("`") + 1: s.rindex("`")] if "`" in s else None
            cur = recs[tid] = {"kind": kind, "name": name, "lines": []}
        elif cur is not None:
            cur["lines"].append(s)
    classes = {}
    for tid, r in recs.items():
        if r["kind"] not in ("LF_STRUCTURE", "LF_CLASS", "LF_UNION"):
            continue
        body = " ".join(r["lines"])
        if "forward ref" in body or "field list: 0x" not in body:
            continue
        fl = int(body.split("field list: 0x")[1].split(",")[0].split(" ")[0], 16)
        size = int(body.split("sizeof ")[1].split()[0]) if "sizeof " in body else 0
        fields, bases = [], []
        flr = recs.get(fl, {"lines": []})
        L = flr["lines"]
        for j, s in enumerate(L):
            if s.startswith("- LF_MEMBER"):
                nm = s.split("name = `")[1].split("`")[0]
                off = int(s.split("offset = ")[1].split(",")[0])
                fields.append([off, nm])
            elif s.startswith("- LF_BCLASS") and j + 1 < len(L):
                off = int(L[j + 1].split("offset = ")[1].split(",")[0])
                bases.append([off, L[j + 1].split("type = ")[1].split(",")[0]])
        old = classes.get(r["name"])
        if old is None or size > old["length"]:
            classes[r["name"]] = {"length": size, "fields": fields, "bases": bases}
    return {"route": "llvm-pdbutil", "globals": sorted(globals_, key=lambda g: g["rva"]), "classes": classes}


def crosscheck(a: dict, b: dict, data_lo: int, data_hi: int) -> dict:
    """Globals inside the writable section and every class: do both readers agree?"""
    ga = {(g["rva"], g["name"]) for g in a["globals"] if data_lo <= g["rva"] < data_hi}
    gb = {(g["rva"], g["name"]) for g in b["globals"] if data_lo <= g["rva"] < data_hi}
    cls_same = cls_diff = cls_only_a = 0
    diffs = []
    for name, ca in a["classes"].items():
        cb = b["classes"].get(name)
        if cb is None:
            cls_only_a += 1
            continue
        fa = sorted((f[0], f[1]) for f in ca["fields"])
        fb = sorted((f[0], f[1]) for f in cb["fields"])
        if ca["length"] == cb["length"] and fa == fb:
            cls_same += 1
        else:
            cls_diff += 1
            if len(diffs) < 30:
                diffs.append({"class": name, "len": [ca["length"], cb["length"]],
                              "only_dia": sorted(set(fa) - set(fb))[:5], "only_llvm": sorted(set(fb) - set(fa))[:5]})
    return {"globals_in_data": {"dia": len(ga), "llvm": len(gb), "both": len(ga & gb),
                                "only_dia": len(ga - gb), "only_llvm": len(gb - ga),
                                "examples_only_dia": sorted(ga - gb)[:10], "examples_only_llvm": sorted(gb - ga)[:10]},
            "classes": {"same": cls_same, "differ": cls_diff, "only_dia": cls_only_a,
                        "only_llvm": len(set(b["classes"]) - set(a["classes"])), "examples_differ": diffs}}


def build(truth_dir: Path, scratch: Path, keep_raw: bool = False) -> dict:
    truth_dir, scratch = Path(truth_dir), Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    pdb, exe = truth_dir / "openttd.pdb", truth_dir / "openttd.exe"
    raw = scratch / "raw.jsonl"
    if not raw.exists():
        subprocess.run([str(PDBDUMP), str(pdb), str(raw), MSDIA], check=True, capture_output=True)
    gl, ty = scratch / "globals_llvm.txt", scratch / "types_llvm.txt"
    if not gl.exists():
        gl.write_bytes(subprocess.run([str(LLVM_PDBUTIL), "dump", "-globals", str(pdb)], check=True, capture_output=True).stdout)
    if not ty.exists():
        ty.write_bytes(subprocess.run([str(LLVM_PDBUTIL), "dump", "-types", str(pdb)], check=True, capture_output=True).stdout)
    a = from_dia(raw)
    b = from_llvm(gl, ty, exe)
    (truth_dir / "functions.json").write_text(json.dumps(functions_from_dia(raw)))
    from bench.outcome.oside.varmap import PE
    ws = [s for s in PE(exe).sections if s["write"]][0]
    cc = crosscheck(a, b, ws["va"], ws["va"] + max(ws["vsize"], ws["rsize"]))
    (truth_dir / "pdbinfo_dia.json").write_text(json.dumps(a))
    (truth_dir / "pdbinfo_llvm.json").write_text(json.dumps(b))
    (truth_dir / "pdbinfo_crosscheck.json").write_text(json.dumps(cc, indent=1))
    if not keep_raw:
        for p in (raw, gl, ty):
            p.unlink(missing_ok=True)
    return cc


if __name__ == "__main__":
    print(json.dumps(build(Path(sys.argv[1]), Path(sys.argv[2]), keep_raw="--keep-raw" in sys.argv), indent=1))
