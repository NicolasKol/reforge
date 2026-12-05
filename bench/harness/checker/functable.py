"""Function table: stable key -> per-level entry address, prototype, size, constructs.

Stable key = (test, decl_file basename, decl_line, decl_column, lower-cased name), as in the
REFORGE DWARF oracle. Entry address = debug-build symbol table entry of that name whose address
lies inside the oracle's ranges (the first DWARF range is not always the entry). The stripped and
debug builds have byte-identical loadable sections (checked by discover.py), so the address is
used on the stripped binary.
"""
import json
import re
from pathlib import Path

WRITABLE = (".data", ".bss")
SKIP_OBJ = {"completed.0", "__dso_handle", "_IO_stdin_used", "__data_start", "data_start", "__TMC_END__",
            "_GLOBAL_OFFSET_TABLE_", "_DYNAMIC", "__FRAME_END__", "__GNU_EH_FRAME_HDR", "stdout", "stderr", "stdin",
            "__bss_start", "_edata", "_end"}


def base_name(n):
    return re.sub(r"\.\d+$", "", n)


def stable_key(test, f):
    return (test, Path(f["decl_file"] or "").name, f["decl_line"], f["decl_column"], (f["name"] or "").lower())


def key_str(k):
    return "|".join(str(x) for x in k)


def load_discovery(path):
    return json.load(open(path))


def entries(disc, test, level):
    """stable-key string -> {name, addr, size, ranges}"""
    r = disc[test][level]
    funcsyms = [s for s in r["symbols"] if s["type"] == "STT_FUNC" and s["section"] == ".text"]
    out = {}
    for f in r["oracle"]:
        if not f["ranges"] or not f["name"]:
            continue
        rngs = [(int(x["low"], 16), int(x["high"], 16)) for x in f["ranges"]]
        cands = [s for s in funcsyms if s["name"] == f["name"] and any(lo <= s["addr"] < hi for lo, hi in rngs)]
        if len(cands) != 1:
            continue
        s = cands[0]
        out[key_str(stable_key(test, f))] = {"name": f["name"], "addr": s["addr"], "size": s["size"],
                                             "ranges": rngs, "verdict": f["verdict"]}
    return out


def prototype(disc, test, key):
    """Prototype from the O0 debug DWARF (same source for every level)."""
    _, file_, line, col, lname = key.split("|")
    for f in disc[test]["O0"]["dwarf_funcs"]:
        if f["name"].lower() == lname and str(f["decl_line"]) == line and Path(f["decl_file"] or "").name == file_ \
                and str(f["decl_column"]) == col:
            return {"name": f["name"], "params": f["params"], "ret": f["ret"], "variadic": f["variadic"]}
    return None


def proto_sig(p):
    def t(x):
        k = x["k"]
        if k == "ptr":
            return "ptr(" + t(x["to"]) + ")"
        if k in ("base", "enum"):
            return f"{k}{x.get('size')}:{x.get('enc', '')}"
        if k in ("struct", "union"):
            return f"{k}:{x.get('name')}:{x.get('size')}"
        if k == "array":
            return f"arr{x['dims']}({t(x['of'])})"
        return k
    return t(p["ret"]) + "(" + ",".join(t(q["t"]) for q in p["params"]) + (",..." if p["variadic"] else "") + ")"


def side_info(disc, test, level, binary, addr):
    r = disc[test][level]
    objs = [{"name": s["name"], "addr": s["addr"], "size": s["size"], "section": s["section"]}
            for s in r["symbols"] if s["type"] == "STT_OBJECT"]
    streams = {s["name"].split("@")[0]: s["addr"] for s in r["symbols"] if s["type"] == "STT_OBJECT" and s["name"].split("@")[0] in ("stdout", "stderr")}
    funcs = [{"name": s["name"], "addr": s["addr"], "size": s["size"]} for s in r["symbols"] if s["type"] == "STT_FUNC"]
    return {"binary": binary, "addr": addr, "imports": r["imports"], "objects": objs, "streams": streams, "functions": funcs}


def match_globals(disc, test, la, lb, sym_a=None, sym_b=None, vars_level="O0"):
    """Writable data objects present (by base name) in both binaries."""
    def objs(level, syms):
        syms = syms if syms is not None else disc[test][level]["symbols"]
        d = {}
        for s in syms:
            if s["type"] == "STT_OBJECT" and s["section"] in WRITABLE and s["name"].split("@")[0] not in SKIP_OBJ and not s["name"].startswith("_"):
                d.setdefault(base_name(s["name"]), []).append(s)
        return d
    oa, ob = objs(la, sym_a), objs(lb, sym_b)
    ptrinfo, types = {}, {}
    for v in disc[test][vars_level]["dwarf_vars"]:
        ptrinfo.setdefault(v["name"], set()).add(v["has_ptr"])
        types.setdefault(v["name"], v["t"])
    out, ambiguous = [], []
    for n in sorted(set(oa) & set(ob)):
        if len(oa[n]) != 1 or len(ob[n]) != 1:
            ambiguous.append(n)
            continue
        a, b = oa[n][0], ob[n][0]
        if a["size"] != b["size"]:
            ambiguous.append(n)
            continue
        hp = ptrinfo.get(n, {True})
        from funcprove_x64 import abi
        po = sorted(abi.ptr_offsets(types[n])) if n in types and any(hp) else []
        out.append({"name": n, "size": a["size"], "addr": {"A": a["addr"], "B": b["addr"]},
                    "symbolic": not any(hp), "ptr_offsets": po})
    return out, ambiguous
