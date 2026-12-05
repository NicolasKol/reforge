"""Source-level construct classes of each benchmark function (tree-sitter; deterministic).

loops      a for / while / do statement in the body
ptr_array  a pointer parameter, subscript, unary * or &, or '->' field access
float      a float/double parameter, return type, local, or floating literal
calls      any call expression (split: io = printf-family/puts/putchar/putc/fputs/fwrite)
globals    an identifier that names a variable with static storage (from the DWARF variable list)
"""
from pathlib import Path

from bench.harness.checker import variants

IO = {"printf", "puts", "putchar", "putc", "fputs", "fwrite", "fprintf", "snprintf", "vsnprintf", "sprintf", "fputc"}


def classify(src: bytes, name: str, line: int, proto, global_names):
    fdef, _ = variants.find_function(src, name, line)
    if fdef is None:
        return None
    c = set()
    body = fdef.child_by_field_name("body")
    callees = set()
    for n in variants.walk(body):
        t = n.type
        if t in ("for_statement", "while_statement", "do_statement"):
            c.add("loops")
        elif t in ("subscript_expression",):
            c.add("ptr_array")
        elif t == "pointer_expression":
            c.add("ptr_array")
        elif t == "field_expression" and n.child_by_field_name("operator") is not None and n.child_by_field_name("operator").type == "->":
            c.add("ptr_array")
        elif t == "call_expression":
            c.add("calls")
            fn = n.child_by_field_name("function")
            if fn is not None and fn.type == "identifier":
                callees.add(fn.text.decode())
                if fn.text.decode() in IO:
                    c.add("io")
            else:
                c.add("indirect_call")
        elif t == "number_literal":
            txt = n.text.decode().lower()
            if not txt.startswith("0x") and ("." in txt or "e" in txt):
                c.add("float")
        elif t == "primitive_type" and n.text.decode() in ("float", "double"):
            c.add("float")
        elif t == "identifier" and n.text.decode() in global_names:
            c.add("globals")
        elif t == "goto_statement":
            c.add("goto")
        elif t == "switch_statement":
            c.add("switch")
    for p in proto["params"]:
        if p["t"]["k"] == "ptr":
            c.add("ptr_array")
        if p["t"]["k"] == "base" and p["t"].get("enc") == 4:
            c.add("float")
    if proto["ret"]["k"] == "base" and proto["ret"].get("enc") == 4:
        c.add("float")
    if name in callees:
        c.add("recursion")
    return sorted(c)


def table(disc, art: Path, funcs):
    """key -> constructs list"""
    out = {}
    for f in funcs:
        test = f["test"]
        gnames = {v["name"] for v in disc[test]["O0"]["dwarf_vars"]}
        src = (art / test / "src" / f["file"]).read_bytes()
        from bench.harness.checker import functable as ft
        proto = ft.prototype(disc, test, f["key"])
        out[f["key"]] = classify(src, f["name"], f["line"], proto, gnames)
    return out
