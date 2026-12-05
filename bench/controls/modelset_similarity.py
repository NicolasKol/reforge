"""
modelset_similarity.py - part C: (1) audit that each implementer agent saw only its specification,
(2) measure how alike independent implementations of one specification are.

Who calls it: a person, after modelset_build.py.
    .venv\\Scripts\\python.exe modelset_similarity.py
Reads:  <controls>/modelset/implementers.json, the agents' transcripts (JSONL) named there,
        <controls>/modelset/programs/*/ (sources), <controls>/modelset/out/builds/*/<cell>/truth/oracle_functions.json
Writes: <controls>/modelset/isolation_audit.json, <controls>/modelset/similarity.json

Names are taken with Clang's AST (libclang 23.1.6 from the official LLVM release, bindings from the same
tag), not with patterns: every declaration whose location is inside the program folder.  Binary-side
names are the oracle's project function records (what a naming task would grade).
"""
from __future__ import annotations

import collections
import itertools
import json
import os
import re
import statistics
import sys
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
CONTROLS = lab("controls", env="REFORGE_CONTROLS")
MS = CONTROLS / "modelset"
CELL = "O2_gl1_ref1_icf1_md"
LLVM = next((CONTROLS / "tools" / "llvm").glob("clang+llvm-*"))
sys.path.insert(0, str(CONTROLS / "tools" / "clang-bindings"))
from clang import cindex  # noqa: E402

cindex.Config.set_library_file(str(LLVM / "bin" / "libclang.dll"))
K = cindex.CursorKind
KINDS = {K.CLASS_DECL: "class", K.STRUCT_DECL: "class", K.UNION_DECL: "class", K.CLASS_TEMPLATE: "class",
         K.ENUM_DECL: "enum", K.ENUM_CONSTANT_DECL: "enumerator", K.FIELD_DECL: "field",
         K.FUNCTION_DECL: "function", K.FUNCTION_TEMPLATE: "function", K.CXX_METHOD: "method",
         K.CONSTRUCTOR: None, K.DESTRUCTOR: None, K.NAMESPACE: "namespace", K.VAR_DECL: "variable",
         K.TYPE_ALIAS_DECL: "alias", K.TYPEDEF_DECL: "alias", K.PARM_DECL: "parameter"}


def clang_args():
    from targets.binary.pe_x64_msvc import build_msvc
    tc = build_msvc.locate_toolchain()
    env = build_msvc.make_env(tc)
    inc = [p for p in env["INCLUDE"].split(os.pathsep) if p]
    return ["-x", "c++", "-std=c++20", "--target=x86_64-pc-windows-msvc", "-fms-compatibility", "-fms-extensions",
            "-fdelayed-template-parsing", "-Wno-everything"] + sum([["-isystem", p] for p in inc], [])


# ------------------------------------------------------------------ isolation audit
def audit():
    man = json.loads((MS / "implementers.json").read_text(encoding="utf-8"))
    tdir = Path(man["transcript_dir"])
    spec_dir = (HERE.parents[1] / "targets" / "source" / "model_written").resolve()
    out = {}
    for impl, aid in sorted(man["implementations"].items()):
        spec = impl.split("_")[0]
        allowed_reads = {str(spec_dir / "COMMON.md").lower(), str(next(spec_dir.glob(spec + "_*.md"))).lower()}
        allowed_write = str((MS / "programs" / impl)).lower()
        path = tdir / man.get("transcript_name", "{id}.output").format(id=aid)
        calls = []
        if path.is_file():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                msg = rec.get("message") or {}
                if msg.get("role") != "assistant":
                    continue
                for c in msg.get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_use":
                        calls.append({"tool": c["name"], "path": (c.get("input") or {}).get("file_path")})
        viol = []
        for c in calls:
            p = str(Path(c["path"]).resolve()).lower() if c["path"] else ""
            if c["tool"] == "Read" and (p in allowed_reads or p.startswith(allowed_write + os.sep)):
                continue            # the two specification files, or re-reading its own output
            if c["tool"] in ("Write", "Edit") and p.startswith(allowed_write + os.sep):
                continue
            if c["tool"] == "SubagentHandback":
                continue            # the harness call that returns the final report
            viol.append(c)
        n_reads = sum(1 for c in calls if c["tool"] == "Read")
        n_writes = sum(1 for c in calls if c["tool"] == "Write")
        if not calls or n_writes == 0:
            viol.append({"tool": "(audit)", "path": "no tool calls or no writes found in the transcript - cannot attest isolation"})
        out[impl] = {"agent": aid, "transcript_found": path.is_file(), "tool_calls": len(calls), "reads": n_reads, "writes": n_writes,
                     "by_tool": dict(collections.Counter(c["tool"] for c in calls)),
                     "read_paths": sorted({c["path"] for c in calls if c["tool"] == "Read"}),
                     "violations": viol}
    (MS / "isolation_audit.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    bad = {k: v["violations"] for k, v in out.items() if v["violations"] or not v["transcript_found"]}
    print("isolation audit: %d implementations, %d with a call outside {2 spec reads, own-folder writes} or no transcript" % (len(out), len(bad)))
    return out


# ------------------------------------------------------------------ names from the AST
def ast_names(pdir: Path, args):
    idx = cindex.Index.create()
    seen = {}
    diags = 0
    root = str(pdir.resolve()).lower()
    for src in sorted(pdir.glob("*.cpp")):
        tu = idx.parse(str(src), args=args)
        diags += sum(1 for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error)

        def walk(c):
            for ch in c.get_children():
                loc = ch.location
                f = loc.file.name if loc.file else ""
                if not f.lower().startswith(root):
                    continue
                kind = KINDS.get(ch.kind, "skip")
                if kind not in ("skip", None) and ch.spelling and ch.is_definition() or (kind in ("method", "function") and ch.spelling):
                    if kind not in ("skip", None):
                        key = (kind, ch.spelling, Path(f).name, loc.line)
                        if key not in seen:
                            seen[key] = {"kind": kind, "name": ch.spelling, "qual": qualified(ch), "file": Path(f).name,
                                         "line": loc.line, "virtual": ch.kind == K.CXX_METHOD and ch.is_virtual_method(),
                                         "pure": ch.kind == K.CXX_METHOD and ch.is_pure_virtual_method(),
                                         "bases": [b.type.spelling for b in ch.get_children() if b.kind == K.CXX_BASE_SPECIFIER]
                                         if kind == "class" else []}
                walk(ch)
        walk(tu.cursor)
    return list(seen.values()), diags


def qualified(c):
    parts = []
    while c and c.kind != K.TRANSLATION_UNIT:
        if c.spelling:
            parts.append(c.spelling)
        c = c.semantic_parent
    return "::".join(reversed(parts))


WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def words(name):
    return [w.lower() for w in WORD.findall(name)]


def jacc(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else None


def oracle_names(impl):
    o = json.loads((MS / "out" / "builds" / impl / CELL / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    res = []
    for f in o["functions"]:
        # project-written code only: the dominant source file of the record is in the program folder
        if f["pdb"].get("compiland_is_project_object") and (f.get("dominant_file") or "").lower().startswith(str(MS / "programs" / impl).lower()):
            res.append(f["name"])
    return res, o


def depth(classes):
    base = {c["name"]: [re.sub(r"^(struct|class)\s+", "", b).split("::")[-1].split("<")[0] for b in c["bases"]] for c in classes}

    def d(n, seen=()):
        if n in seen or n not in base or not base[n]:
            return 0
        return 1 + max(d(b, seen + (n,)) for b in base[n])
    return max((d(n) for n in base), default=0)


def main():
    aud = audit()
    args = clang_args()
    progs = sorted(p for p in (MS / "programs").iterdir() if p.is_dir())
    data = {}
    for p in progs:
        decls, diags = ast_names(p, args)
        onames, o = oracle_names(p.name)
        lines = sum(len(f.read_text(encoding="utf-8", errors="replace").splitlines()) for f in p.iterdir() if f.suffix in (".cpp", ".h"))
        proj = [f for f in o["functions"] if f["pdb"].get("compiland_is_project_object")]
        sizes = [int(f["ranges"][0]["high"], 16) - int(f["ranges"][0]["low"], 16) for f in proj]
        classes = [d for d in decls if d["kind"] == "class"]
        data[p.name] = {
            "clang_errors": diags,
            "files": sorted(f.name for f in p.iterdir()),
            "lines": lines,
            "n": dict(collections.Counter(d["kind"] for d in decls)),
            "virtual_methods": sum(1 for d in decls if d["virtual"]),
            "pure_methods": sum(1 for d in decls if d["pure"]),
            "max_inheritance_depth": depth(classes),
            "names": {k: sorted({d["name"] for d in decls if d["kind"] == k}) for k in ("class", "method", "function", "field", "enumerator", "namespace", "variable")},
            "oracle_project_records": len(proj),
            "oracle_project_named": sorted(set(onames)),
            "oracle_size_median": statistics.median(sizes) if sizes else 0,
            "oracle_size_total": sum(sizes),
        }
    specs = sorted({k.split("_")[0] for k in data})
    groups = ("class", "method", "function", "field")
    pair_rows = []
    for a, b in itertools.combinations(sorted(data), 2):
        same = a.split("_")[0] == b.split("_")[0]
        row = {"a": a, "b": b, "same_spec": same}
        for g in groups:
            row["exact_" + g] = jacc(data[a]["names"][g], data[b]["names"][g])
        alln = lambda k: set(sum((data[k]["names"][g] for g in groups), []))
        row["exact_all"] = jacc(alln(a), alln(b))
        row["words_all"] = jacc({w for n in alln(a) for w in words(n)}, {w for n in alln(b) for w in words(n)})
        bin_short = lambda k: {n.split("::")[-1] for n in data[k]["oracle_project_named"]}
        row["exact_binary_function_names"] = jacc(bin_short(a), bin_short(b))
        row["exact_binary_qualified"] = jacc(data[a]["oracle_project_named"], data[b]["oracle_project_named"])
        pair_rows.append(row)
    summary = {}
    for s in specs + ["(across specs)"]:
        rows = [r for r in pair_rows if (r["same_spec"] and r["a"].startswith(s + "_"))] if s != "(across specs)" else [r for r in pair_rows if not r["same_spec"]]
        summary[s] = {}
        for k in rows[0]:
            if k in ("a", "b", "same_spec"):
                continue
            vals = [r[k] for r in rows if r[k] is not None]
            summary[s][k] = round(statistics.mean(vals), 3) if vals else None
        summary[s]["pairs"] = len(rows)
    # names every implementation of a spec chose identically (and how many of them the spec text contains)
    spec_text = {s: (HERE.parents[1] / "targets" / "source" / "model_written" / next((HERE.parents[1] / "targets" / "source" / "model_written").glob(s + "_*.md")).name).read_text(encoding="utf-8").lower() for s in specs}
    shared = {}
    for s in specs:
        ks = [k for k in data if k.startswith(s + "_")]
        common = {}
        for g in groups:
            inter = set.intersection(*(set(data[k]["names"][g]) for k in ks))
            union = set.union(*(set(data[k]["names"][g]) for k in ks))
            common[g] = {"in_all": sorted(inter), "union_size": len(union),
                         "in_all_and_word_in_spec": sorted(n for n in inter if all(w in spec_text[s] for w in words(n)))}
        shared[s] = common
    structure = {k: {kk: v[kk] for kk in ("lines", "files", "n", "virtual_methods", "pure_methods", "max_inheritance_depth",
                                         "oracle_project_records", "oracle_size_median", "oracle_size_total", "clang_errors")} for k, v in data.items()}
    out = {"per_program": data, "pairs": pair_rows, "summary_mean_jaccard": summary, "shared_names": shared, "structure": structure}
    (MS / "similarity.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    for s, v in summary.items():
        print(s, v)


if __name__ == "__main__":
    main()
