"""
rename_collect.py - part B, step 1: decide, from Clang's AST and preprocessor, which identifiers of
OpenTTD 15.3 may be renamed, and write the old -> new mapping for both naming schemes.

Who calls it: a person.
    .venv\\Scripts\\python.exe rename_collect.py [--tag 15.3] [--jobs 12]
Reads:  <controls>/checkouts/openttd-<tag>, the pilot's compile database and generated headers (read only)
Writes: <controls>/renamed/<tag>/decls.json      every declaration spelling with kind and where it is declared
        <controls>/renamed/<tag>/rename_set.json the decision per spelling and the reason it is excluded
        <controls>/renamed/<tag>/mapping_neutral.json  old -> new (neutral scheme)

The renaming is by spelling: one identifier is replaced by one new identifier everywhere in OpenTTD's own
source files.  That keeps overloads, overrides, dependent names in templates, and macro bodies
consistent without resolving each use.  It is safe only for spellings that nothing outside OpenTTD's
own code can refer to.  A spelling is renamed iff all of these hold (each test recorded per spelling):

  P  it is declared in OpenTTD's own source (src/, not src/3rdparty) as a class/struct/union/enum,
     enumerator, field, function, method, constructor/destructor (via the class), function or class
     template, namespace, typedef/alias, or non-local variable;
  X  it does NOT occur as an identifier token in any header outside OpenTTD's own source that some TU
     includes (C++ standard library, Windows SDK, vcpkg dependencies, src/3rdparty, generated headers):
     a superset of the names declared there, so a name a library may reach through ADL, a
     customisation point, a virtual it overrides, or a macro is never renamed;
  M  it is NOT the name of any macro (project, library, or -D on the command line);
  G  it does NOT occur as an identifier token in the build's generated files (those are produced from
     non-C++ inputs - settings .ini tables, the script API generator, language files - which this tool
     does not rewrite);
  S  it does NOT appear (S_macro_arg) inside the arguments of an invocation, in OpenTTD's code, of a macro
     that stringifies (#) or pastes (##), directly or through another macro it invokes - this keeps
     save-game field names (SLE_* macros stringify the member) and pasted names intact; and it is NOT
     (S_literal) the complete content of a string literal written in OpenTTD's code (names a script or
     file format looks up by text);
  D  every declaration of it is written literally at its location (a declaration produced inside a
     macro expansion, e.g. by pasting, would not be renamed while its uses would);
  K  it is not a keyword, `main`/`WinMain`/`wWinMain`, or reserved (`__`, `_X`).
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bench.controls import history_inventory as hi  # noqa: E402  (compile-flag translation, toolchain include path)

CONTROLS = hi.CONTROLS
LAB = hi.LAB
LLVM = hi.LLVM
CLANG = LLVM / "bin" / "clang.exe"

P_KINDS = {"CLASS_DECL", "STRUCT_DECL", "UNION_DECL", "CLASS_TEMPLATE", "CLASS_TEMPLATE_PARTIAL_SPECIALIZATION",
           "ENUM_DECL", "ENUM_CONSTANT_DECL", "FIELD_DECL", "FUNCTION_DECL", "CXX_METHOD", "CONSTRUCTOR", "DESTRUCTOR",
           "FUNCTION_TEMPLATE", "CONVERSION_FUNCTION", "NAMESPACE", "TYPEDEF_DECL", "TYPE_ALIAS_DECL",
           "TYPE_ALIAS_TEMPLATE_DECL", "VAR_DECL"}
FUNC_PARENTS = {"FUNCTION_DECL", "CXX_METHOD", "CONSTRUCTOR", "DESTRUCTOR", "FUNCTION_TEMPLATE", "LAMBDA_EXPR", "CONVERSION_FUNCTION"}
KEYWORDS = set("""alignas alignof and and_eq asm auto bitand bitor bool break case catch char char8_t char16_t char32_t class
compl concept const consteval constexpr constinit const_cast continue co_await co_return co_yield decltype default delete do
double dynamic_cast else enum explicit export extern false float for friend goto if inline int long mutable namespace new
noexcept not not_eq nullptr operator or or_eq private protected public register reinterpret_cast requires return short signed
sizeof static static_assert static_cast struct switch template this thread_local throw true try typedef typeid typename union
unsigned using virtual void volatile wchar_t while xor xor_eq override final import module main WinMain wWinMain DllMain""".split())

import re as _re
IDENT_RE = _re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_lexed_files = set()     # per worker process: project files whose literals were already read


def collect_tu(job):
    path, args, repo, gen = job
    sys.path.insert(0, str(CONTROLS / "tools" / "clang-bindings"))
    from clang import cindex
    if not cindex.Config.loaded:
        try:
            cindex.Config.set_library_file(str(LLVM / "bin" / "libclang.dll"))
        except Exception:
            pass
    K = cindex.CursorKind
    srcroot = (str(Path(repo) / "src") + os.sep).lower()
    third = (str(Path(repo) / "src" / "3rdparty") + os.sep).lower()
    genl = gen.lower()
    idx = cindex.Index.create()
    tu = idx.parse(path, args=args, options=cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD | cindex.TranslationUnit.PARSE_INCOMPLETE)
    errs = [str(d) for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error]
    proj = collections.defaultdict(set)    # spelling -> kinds (declared in project)
    ext = collections.defaultdict(set)     # spelling -> origin classes (declared outside)
    macros = set()

    def where(fn):
        fl = fn.lower()
        if fl.startswith(third):
            return "3rdparty"
        if fl.startswith(srcroot):
            return "project"
        if fl.startswith(genl):
            return "generated"
        return "system"

    macro_bodies = {}          # macro name -> (stringifies_or_pastes, identifiers in body)
    instantiations = []        # (macro name, identifier tokens in the invocation) in project files
    from_macro = set()         # project decl spellings that are not written at their location
    plain_strings = set()      # contents of string literal tokens written in project files
    lines_cache = {}

    def text_at(fn, line, col, n):
        if fn not in lines_cache:
            try:
                lines_cache[fn] = Path(fn).read_bytes().splitlines()
            except OSError:
                lines_cache[fn] = []
        ls = lines_cache[fn]
        if 0 < line <= len(ls):
            return ls[line - 1][col - 1:col - 1 + n].decode("utf-8", "replace")
        return ""

    def walk(c, top=False):
        for ch in c.get_children():
            f = ch.location.file
            fn = os.path.normpath(f.name) if f else ""
            k = ch.kind
            if k == K.MACRO_DEFINITION:
                macros.add(ch.spelling)
                toks = list(ch.get_tokens())
                body = toks[1:]
                strpaste = any(t.spelling in ("#", "##") for t in body)
                macro_bodies[ch.spelling] = (strpaste, {t.spelling for t in body if t.kind == cindex.TokenKind.IDENTIFIER})
                continue
            if k == K.MACRO_INSTANTIATION:
                if fn and where(fn) == "project":
                    instantiations.append((ch.spelling, [t.spelling for t in ch.get_tokens() if t.kind == cindex.TokenKind.IDENTIFIER][1:]))
                continue
            if not fn or where(fn) != "project":
                continue            # external names are taken from the headers' tokens (below)
            if k.is_declaration() and ch.spelling:
                kn = k.name
                if kn == "VAR_DECL" and ch.semantic_parent is not None and ch.semantic_parent.kind.name in FUNC_PARENTS:
                    kn = "LOCAL_VAR"
                proj[ch.spelling].add(kn)
                if kn not in ("CONSTRUCTOR", "DESTRUCTOR", "CONVERSION_FUNCTION") and not ch.spelling.startswith("operator"):
                    loc = ch.location
                    if text_at(fn, loc.line, loc.column, len(ch.spelling)) != ch.spelling:
                        from_macro.add(ch.spelling)
            walk(ch)
    walk(tu.cursor)
    # string literals written in project files: the main file and every project header it includes
    proj_files = [tu.get_file(path)] + [i.include for i in tu.get_includes() if where(os.path.normpath(i.include.name)) == "project"]
    for pf in proj_files:
        key = os.path.normpath(pf.name).lower()
        if key in _lexed_files:
            continue
        _lexed_files.add(key)
        size = os.path.getsize(pf.name)
        rng = cindex.SourceRange.from_locations(cindex.SourceLocation.from_offset(tu, pf, 0), cindex.SourceLocation.from_offset(tu, pf, size))
        for tok in tu.get_tokens(extent=rng):
            if tok.kind == cindex.TokenKind.LITERAL and tok.spelling.endswith('"'):
                sp = tok.spelling
                plain_strings.add(sp[sp.find('"') + 1:-1])
    ext_files = {}
    for inc in tu.get_includes():
        fn = os.path.normpath(inc.include.name)
        w = where(fn)
        if w != "project":
            ext_files[fn] = w
    return path, len(errs), errs[:3], {k: sorted(v) for k, v in proj.items()}, ext_files, sorted(macros),         {k: [v[0], sorted(v[1])] for k, v in macro_bodies.items()}, instantiations, sorted(from_macro), sorted(plain_strings)


def raw_identifiers(path):
    r = subprocess.run([str(CLANG), "-cc1", "-x", "c++", "-std=c++20", "-fms-extensions", "-dump-raw-tokens", str(path)], capture_output=True)
    out = set()
    for ln in r.stderr.decode("utf-8", "replace").splitlines():
        if ln.startswith("raw_identifier "):
            q = ln.find("'")
            out.add(ln[q + 1:ln.find("'", q + 1)])
    return out


def string_literals_tu(job):
    """Every string literal after preprocessing: run Clang's lexer over the preprocessed TU."""
    path, args = job
    drv = [str(CLANG), "-fsyntax-only", "-Xclang", "-dump-tokens"] + [a for a in args if a != "-Wno-everything"] + ["-w", path]
    r = subprocess.run(drv, capture_output=True)
    out = set()
    for ln in r.stderr.decode("utf-8", "replace").splitlines():
        if ln.startswith(("string_literal ", "wide_string_literal ", "utf8_string_literal ")):
            q = ln.find("'")
            body = ln[q + 1:ln.rfind("'")]
            if body.startswith(("L\"", "u8\"", "u\"", "U\"")):
                body = body[body.find('"'):]
            if body.startswith('"') and body.endswith('"'):
                out.add(body[1:-1])
    return path, r.returncode, out


def neutral_name(old, taken):
    h = hashlib.sha256(("reforge-neutral-v1:" + old).encode()).hexdigest()
    i = 0
    while True:
        cand = "q" + h[i:i + 8]
        if cand not in taken:
            return cand
        i += 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="15.3")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    repo = CONTROLS / "checkouts" / ("openttd-" + a.tag)
    bdir = LAB / "builds" / a.tag / "P"
    gen = bdir / "generated"
    cdb = json.loads((bdir / "compile_commands.json").read_text(encoding="utf-8"))
    src_old = str(LAB / "src" / ("openttd-" + a.tag))
    inc = hi.msvc_include()
    jobs, cmdline_macros = [], set()
    for e in cdb:
        rel = os.path.relpath(os.path.normpath(e["file"]), src_old).replace("\\", "/")
        if not rel.startswith("src/"):
            continue
        toks = hi.split_cmd(e["command"])
        for t in toks:
            if t.startswith(("-D", "/D")) and len(t) > 2:
                cmdline_macros.add(t[2:].split("=")[0])
        args = hi.translate(toks, src_old, str(repo), inc)
        # the generated folder keeps its own path (it belongs to the pilot's build tree)
        jobs.append((str(repo / rel), args, str(repo), str(gen)))
    if a.limit:
        jobs = jobs[:a.limit]
    out = CONTROLS / "renamed" / a.tag
    out.mkdir(parents=True, exist_ok=True)
    proj, ext, macros, tu_errors = collections.defaultdict(set), collections.defaultdict(set), set(cmdline_macros), {}
    ext_headers = {}
    macro_bodies, instantiations, from_macro, strings = {}, [], set(), set()
    with concurrent.futures.ProcessPoolExecutor(max_workers=a.jobs) as ex:
        for i, (path, nerr, errs, p, x, m, mb, inst, fm, ps) in enumerate(ex.map(collect_tu, jobs, chunksize=4)):
            for k, v in mb.items():
                if k not in macro_bodies or v[0]:
                    macro_bodies[k] = v
            instantiations.extend(inst)
            from_macro.update(fm)
            strings.update(ps)
            if nerr:
                tu_errors[path] = errs
            for k, v in p.items():
                proj[k].update(v)
            for fn, w in x.items():
                ext_headers[fn] = w
            macros.update(m)
            if (i + 1) % 100 == 0:
                print("  AST %d/%d: %d project spellings" % (i + 1, len(jobs), len(proj)), flush=True)
    # X: every identifier token in every non-project header any TU includes (Clang raw lexer).  This is a
    # superset of the names declared there (it also holds local names and macro parameters), so it can
    # only make the rename set smaller.
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as ex:
        for (fn, w), ids in zip(ext_headers.items(), ex.map(raw_identifiers, list(ext_headers))):
            for t in ids:
                ext[t].add(w)
    print("  external headers lexed: %d, identifiers: %d" % (len(ext_headers), len(ext)), flush=True)
    gen_ids = set()
    for g in gen.rglob("*"):
        if g.is_file() and g.suffix.lower() in (".h", ".hpp", ".cpp", ".inc", ".rc", ".hxx"):
            gen_ids |= raw_identifiers(g)
    # macros that stringify or paste, directly or through a macro they invoke (fixed point)
    sp_macros = {k for k, v in macro_bodies.items() if v[0]}
    changed = True
    while changed:
        changed = False
        for k, v in macro_bodies.items():
            if k not in sp_macros and any(t in sp_macros for t in v[1]):
                sp_macros.add(k)
                changed = True
    in_sp_args = set()
    for name, ids in instantiations:
        if name in sp_macros:
            in_sp_args.update(ids)
    print("  stringifying/pasting macros: %d, identifiers in their invocations: %d" % (len(sp_macros), len(in_sp_args)), flush=True)
    # T: identifiers written in src/3rdparty files, which are not rewritten (vendored code may call OpenTTD
    # helpers, e.g. md5.cpp uses TO_LE32)
    third_ids = set()
    for g in (repo / "src" / "3rdparty").rglob("*"):
        if g.is_file() and g.suffix.lower() in (".h", ".hpp", ".cpp", ".c", ".inc", ".hxx"):
            third_ids |= raw_identifiers(g)
    decide = {}
    for sp, kinds in proj.items():
        real = kinds - {"LOCAL_VAR"}
        if not real:
            continue
        reasons = []
        if sp in ext:
            reasons.append("X:" + ",".join(sorted(ext[sp])))
        if sp in macros:
            reasons.append("M")
        if sp in third_ids:
            reasons.append("T_3RDPARTY")
        if sp in gen_ids:
            reasons.append("G")
        if sp in strings:
            reasons.append("S_literal")
        if sp in in_sp_args:
            reasons.append("S_macro_arg")
        if sp in from_macro:
            reasons.append("D")
        if not IDENT_RE.match(sp):
            reasons.append("NOT_AN_IDENTIFIER_TOKEN")      # operator[], ~Foo: the class/operator is not a token
        if sp in KEYWORDS or sp.startswith("__") or (len(sp) > 1 and sp[0] == "_" and sp[1].isupper()):
            reasons.append("K")
        decide[sp] = {"kinds": sorted(real), "rename": not reasons, "excluded_by": reasons}
    (out / "decls.json").write_text(json.dumps({"project": {k: sorted(v) for k, v in proj.items()},
                                                "external_count": len(ext), "macros": len(macros),
                                                "generated_identifiers": len(gen_ids), "string_literals": len(strings),
                                                "stringifying_macros": sorted(sp_macros), "declared_via_macro": sorted(from_macro),
                                                "tu_errors": tu_errors}, indent=0), encoding="utf-8")
    (out / "rename_set.json").write_text(json.dumps(decide, indent=0), encoding="utf-8")
    taken = set(proj) | set(ext) | macros | gen_ids | KEYWORDS
    mapping = {}
    for sp in sorted(s for s, d in decide.items() if d["rename"]):
        mapping[sp] = neutral_name(sp, taken)
        taken.add(mapping[sp])
    (out / "mapping_neutral.json").write_text(json.dumps(mapping, indent=0, sort_keys=True), encoding="utf-8")
    c = collections.Counter()
    for d in decide.values():
        c["rename" if d["rename"] else "keep"] += 1
        for r in d["excluded_by"]:
            c["excluded_by " + r.split(":")[0]] += 1
    print(dict(c), "TUs with errors:", len(tu_errors))


if __name__ == "__main__":
    main()
