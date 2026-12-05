"""
history_inventory.py - part A, step 1: every function defined in OpenTTD's own source at one release tag,
taken from Clang's AST with the compile flags of the pilot's Windows build.

Who calls it: a person, or run_strata.py.
    .venv\\Scripts\\python.exe history_inventory.py --tag 15.3 [--compdb-tag 15.3] [--jobs 12]
Reads:  <controls>/checkouts/openttd-<tag>/                 checkout of the tag (git worktree of my clone)
        <lab>/builds/<compdb-tag>/P/compile_commands.json   the pilot's compile database (read only)
        <lab>/builds/<compdb-tag>/P/generated/              generated headers of that build (read only)
Writes: <controls>/strata/<tag>/functions.jsonl             one record per function definition
        <controls>/strata/<tag>/inventory_report.json        TUs parsed, Clang errors per TU, counts

Identity of a function at the tag: (path relative to the repo, first line, last line, qualified name).
The Clang USR is kept as well; it identifies overloads and template specialisations but changes with
any change of the signature, so it is not used across history (history uses lines, see history_blame.py).

The MSVC command line is translated to Clang's: -D/-I kept, -external:I -> -isystem, /FI -> -include,
-std:c++20 -> -std=c++20, MSVC's own INCLUDE path as -isystem, MSVC compatibility on, template bodies
parsed eagerly.  Precompiled-header flags are dropped (the header is included as text instead).
For a tag without its own compile database (the newest one), the database of --compdb-tag is used by
relative path; a .cpp new in the tag gets the flags of a typical TU, and only if its folder has a TU in
that database (folders not built on Windows are skipped and counted).
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import sys
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
CONTROLS = lab("controls", env="REFORGE_CONTROLS")
LAB = lab("openttd")
LLVM = next((CONTROLS / "tools" / "llvm").glob("clang+llvm-*"))

FUNC_KINDS = ("FUNCTION_DECL", "CXX_METHOD", "CONSTRUCTOR", "DESTRUCTOR", "FUNCTION_TEMPLATE", "CONVERSION_FUNCTION")


def split_cmd(cmd: str) -> list[str]:
    """Split a Windows command line as CMake wrote it (no shell quoting except \\" inside -D values)."""
    out, cur, q = [], [], False
    i = 0
    while i < len(cmd):
        ch = cmd[i]
        if ch == '"' and (i == 0 or cmd[i - 1] != "\\"):
            q = not q
        elif ch == " " and not q:
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
        i += 1
    if cur:
        out.append("".join(cur))
    return out


def translate(tokens: list[str], src_old: str, src_new: str, msvc_include: list[str]) -> list[str]:
    args = ["-x", "c++", "--target=x86_64-pc-windows-msvc", "-fms-compatibility", "-fms-extensions",
            "-fms-compatibility-version=19.51", "-fno-delayed-template-parsing", "-Wno-everything", "-std=c++20",
            "-resource-dir", str(next((LLVM / "lib" / "clang").iterdir()))]
    fix = lambda p: p.replace(src_old, src_new).replace(src_old.replace("\\", "/"), src_new)
    i = 1
    while i < len(tokens):
        t = tokens[i]
        low = t.lower()
        if t.startswith(("-D", "/D")) and len(t) > 2:
            args.append("-D" + t[2:].replace('\\"', '"'))
        elif t.startswith(("-I", "/I")) and len(t) > 2:
            args.append("-I" + fix(t[2:]))
        elif low.startswith("-external:i") or low.startswith("/external:i"):
            args += ["-isystem", fix(t[len("-external:I"):])]
        elif t.startswith(("/FI", "-FI")):
            pch = Path(t[3:])
            if pch.name == "cmake_pch.hxx" and pch.is_file():
                # CMake's precompiled-header stub names the pilot's checkout by absolute path; include the
                # same headers from the checkout being parsed instead
                for ln in pch.read_text(encoding="utf-8").splitlines():
                    if ln.startswith("#include \""):
                        args += ["-include", fix(ln.split('"')[1].replace("/", os.sep))]
            else:
                args += ["-include", fix(t[3:])]
        i += 1
    for p in msvc_include:
        args += ["-isystem", p]
    return args


def qualified(c):
    from clang.cindex import CursorKind as K
    parts = []
    while c is not None and c.kind != K.TRANSLATION_UNIT:
        if c.spelling:
            parts.append(c.spelling)
        elif c.kind == K.NAMESPACE:
            parts.append("`anonymous namespace'")
        c = c.semantic_parent
    return "::".join(reversed(parts))


def parse_tu(job):
    """Runs in a worker process: parse one TU, return its function definitions inside the repo's src/."""
    path, args, repo = job
    sys.path.insert(0, str(CONTROLS / "tools" / "clang-bindings"))
    from clang import cindex
    if not cindex.Config.loaded:
        try:
            cindex.Config.set_library_file(str(LLVM / "bin" / "libclang.dll"))
        except Exception:
            pass
    K = cindex.CursorKind
    kinds = {getattr(K, k) for k in FUNC_KINDS}
    idx = cindex.Index.create()
    srcroot = (str(Path(repo) / "src") + os.sep).lower()
    third = (str(Path(repo) / "src" / "3rdparty") + os.sep).lower()
    try:
        tu = idx.parse(path, args=args, options=cindex.TranslationUnit.PARSE_INCOMPLETE)
    except cindex.TranslationUnitLoadError as e:
        return path, None, [str(e)], []
    errs = [str(d) for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error]
    found = []
    visited_files = set()

    def walk(c):
        for ch in c.get_children():
            f = ch.location.file
            if f is None:
                continue
            fn = os.path.normpath(f.name)
            fl = fn.lower()
            if not fl.startswith(srcroot) or fl.startswith(third):
                # still descend into namespaces declared in our files only
                continue
            visited_files.add(fn)
            if ch.kind in kinds and ch.is_definition():
                ext = ch.extent
                parent = ch.semantic_parent
                found.append({
                    "file": os.path.relpath(fn, repo).replace("\\", "/"),
                    "start": ext.start.line, "end": ext.end.line,
                    "name_line": ch.location.line,
                    "qual": qualified(ch),
                    "name": ch.spelling,
                    "display": ch.displayname,
                    "kind": ch.kind.name,
                    "usr": ch.get_usr(),
                    "class": qualified(parent) if parent is not None and parent.kind in (K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE, K.UNION_DECL, K.CLASS_TEMPLATE_PARTIAL_SPECIALIZATION) else None,
                    "is_template": ch.kind == K.FUNCTION_TEMPLATE or (parent is not None and parent.kind in (K.CLASS_TEMPLATE, K.CLASS_TEMPLATE_PARTIAL_SPECIALIZATION)),
                    "virtual": ch.kind == K.CXX_METHOD and ch.is_virtual_method(),
                    "static_storage": ch.storage_class == cindex.StorageClass.STATIC if ch.kind == K.FUNCTION_DECL else None,
                    "in_header": not fn.lower().endswith((".cpp", ".cc")),
                    "macro_expanded": ext.start.file is not None and os.path.normpath(ext.start.file.name) != fn,
                })
            if ch.kind in (K.NAMESPACE, K.CLASS_DECL, K.STRUCT_DECL, K.CLASS_TEMPLATE, K.UNION_DECL,
                           K.CLASS_TEMPLATE_PARTIAL_SPECIALIZATION, K.LINKAGE_SPEC, K.UNEXPOSED_DECL):
                walk(ch)
    walk(tu.cursor)
    return path, len(errs), errs[:5], found


def msvc_include():
    from targets.binary.pe_x64_msvc import build_msvc
    tc = build_msvc.locate_toolchain()
    inc = [p for p in build_msvc.make_env(tc)["INCLUDE"].split(os.pathsep) if p]
    # as the pilot's build environment does (build_openttd.full_env): the SDK's winrt and cppwinrt folders
    sdk_inc = Path(tc["windows_sdk_root"]) / "Include" / tc["windows_sdk_version"]
    return inc + [str(sdk_inc / d) for d in ("winrt", "cppwinrt") if (sdk_inc / d).is_dir()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--compdb-tag", default=None)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="parse only the first N TUs (testing)")
    a = ap.parse_args(argv)
    cdb_tag = a.compdb_tag or a.tag
    repo = CONTROLS / "checkouts" / ("openttd-" + a.tag)
    cdb = json.loads((LAB / "builds" / cdb_tag / "P" / "compile_commands.json").read_text(encoding="utf-8"))
    src_old = str(LAB / "src" / ("openttd-" + cdb_tag))
    inc = msvc_include()
    by_rel = {}
    for e in cdb:
        rel = os.path.relpath(os.path.normpath(e["file"]), src_old).replace("\\", "/")
        by_rel[rel] = e
    jobs, skipped_new, new_files = [], [], set()
    template = next(e for r, e in by_rel.items() if r.startswith("src/") and "3rdparty" not in r and "script/api" not in r)
    built_dirs = {os.path.dirname(r) for r in by_rel}
    # folders where the compile database's tag has .cpp files that the Windows build does not compile
    ref_repo = LAB / "src" / ("openttd-" + cdb_tag)
    partial_dirs = {os.path.dirname(p.relative_to(ref_repo).as_posix()) for p in (ref_repo / "src").rglob("*.cpp")
                    if p.relative_to(ref_repo).as_posix() not in by_rel}
    for p in sorted((repo / "src").rglob("*.cpp")):
        rel = p.relative_to(repo).as_posix()
        if rel.startswith("src/3rdparty/"):
            continue
        e = by_rel.get(rel)
        if e is None:
            if cdb_tag == a.tag or os.path.dirname(rel) not in built_dirs:
                skipped_new.append(rel)
                continue
            # a .cpp new in this tag: parsed with a typical TU's flags; if Clang cannot find one of its
            # headers (a platform library the Windows build does not have), it is treated as not built
            new_files.add(str(p))
            e = template
        jobs.append((str(p), translate(split_cmd(e["command"]), src_old, str(repo), inc), str(repo)))
    if a.limit:
        jobs = jobs[:a.limit]
    out_dir = CONTROLS / "strata" / a.tag
    out_dir.mkdir(parents=True, exist_ok=True)
    funcs = {}
    tu_report = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=a.jobs) as ex:
        for i, (path, nerr, errs, found) in enumerate(ex.map(parse_tu, jobs, chunksize=2)):
            rel_tu = os.path.relpath(path, repo).replace("\\", "/")
            if path in new_files and any("file not found" in e for e in errs):
                skipped_new.append(rel_tu + " (new; fatal: header not found)")
                found = [f for f in found if f["file"] != rel_tu]
            tu_report.append({"tu": rel_tu, "errors": nerr, "first_errors": errs, "functions": len(found), "new_in_tag": path in new_files})
            for f in found:
                key = (f["file"], f["start"], f["end"], f["qual"], f["usr"])
                if key not in funcs:
                    funcs[key] = f
                    f["seen_in_tus"] = 1
                else:
                    funcs[key]["seen_in_tus"] += 1
            if (i + 1) % 50 == 0:
                print("  %d/%d TUs, %d functions" % (i + 1, len(jobs), len(funcs)), flush=True)
    with open(out_dir / "functions.jsonl", "w", encoding="utf-8") as fh:
        for f in sorted(funcs.values(), key=lambda f: (f["file"], f["start"], f["qual"])):
            fh.write(json.dumps(f) + "\n")
    rep = {"tag": a.tag, "compdb_tag": cdb_tag, "repo": str(repo), "tus_parsed": len(jobs),
           "tus_with_errors": sum(1 for t in tu_report if t["errors"]), "tus_failed": sum(1 for t in tu_report if t["errors"] is None),
           "cpp_not_parsed": skipped_new, "functions": len(funcs),
           "by_kind": dict(collections.Counter(f["kind"] for f in funcs.values())),
           "error_kinds": dict(collections.Counter(e.split(":")[-1].strip()[:80] for t in tu_report for e in t["first_errors"]).most_common(30)),
           "tus": tu_report}
    (out_dir / "inventory_report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print("%s: %d TUs (%d with Clang errors), %d function definitions" % (a.tag, len(jobs), rep["tus_with_errors"], len(funcs)))


if __name__ == "__main__":
    main()
