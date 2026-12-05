"""
modelset_explain.py - classify the cross-check disagreements that the spike's crosscheck.py leaves
unexplained on the model-written programs.  The spike's checker is not modified; this file re-reads its
crosscheck.json and applies extra rules, each named, each checked against the oracle or the image.

Who calls it: a person, after modelset_build.py.
    .venv\\Scripts\\python.exe modelset_explain.py
Reads:  <controls>/modelset/out/builds/<program>/<cell>/truth/{crosscheck,oracle_functions}.json
Writes: <controls>/modelset/crosscheck_explained.json

Rules (an item is explained only if one applies; everything else stays unexplained):
  B_CATCH_LABEL_IN_FUNCLET  map symbol `__catch$<decorated>$<n>` whose address lies inside a function
                            record of the oracle that is a catch funclet (pdb.funclet_kind) or carries a
                            label at that address.  The map lists the label; the PDB keeps it as a label.
  C_VTORDISP_FIELD          "fields differ" where every layout-only entry is a `(vtordisp for vbase X)`
                            line (the checker's parser reads it as a field named "X)") and the PDB side has
                            nothing extra.  A vtordisp slot is a hidden member, not a declared field.
  C_VTORDISP_THUNK_SLOT     slot whose layout entry is `(vtordisp) C::f` (or `C::{dtor}`) and whose image
                            candidates include the vtordisp thunk of that same C::f: decorated name
                            `?f@C@@$4...` (`??_EC@@$4...` for the deleting destructor).
  C_ELABORATED_KEYWORD      slot whose layout name equals one of the image names after removing the
                            elaborated-type keywords `struct `, `class `, `enum ` and undecorating the
                            image's decorated names with llvm-undname.
  C_PURE_VIA_VTORDISP       slot `(vtordisp) C::f` where the oracle has no function record C::f (no body,
                            i.e. pure) and every image candidate is `_purecall` or a thunk whose first
                            `jmp` (decoded with capstone from the executable) lands on `_purecall`.
                            ICF folds all such thunks of one class into one, so the image names that
                            sit at the slot belong to other pure functions.
  C_VTORDISP_THUNK_FOLDED   slot `(vtordisp) C::f` whose image candidates are vtordisp thunks of other
                            functions (ICF folded identical thunks), and one of them jumps (decoded) to an
                            address where the oracle has a record named C::f.
  (C_ELABORATED_KEYWORD also covers deleting-destructor slots of template classes: the undecorated
   image name, keywords removed, is Class::`vector|scalar deleting destructor'.)
"""
from __future__ import annotations

import collections
import json
import os
import re
import subprocess
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
OUT = CONTROLS / "modelset" / "out"
UNDNAME = next((CONTROLS / "tools" / "llvm").glob("*/bin/llvm-undname.exe"))
CELL = "O2_gl1_ref1_icf1_md"
KW = re.compile(r"\b(struct|class|enum)\s+")
_und_cache: dict[str, str] = {}


def undname(names):
    todo = [n for n in names if n and n.startswith("?") and n not in _und_cache]
    if todo:
        r = subprocess.run([str(UNDNAME)], input="\n".join(todo) + "\n", capture_output=True, text=True)
        # llvm-undname echoes each input line, then the result line
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        res = {}
        i = 0
        while i + 1 < len(lines):
            if lines[i] in todo:
                res[lines[i]] = lines[i + 1]
                i += 2
            else:
                i += 1
        _und_cache.update(res)
    return [_und_cache.get(n, n) for n in names]


def method_of(undec):
    """'(vtordisp) C::f' -> ('C', 'f');  strips a trailing parameter list if present."""
    s = undec.replace("(vtordisp) ", "").strip()
    s = s.split("(")[0].strip()
    if "::" not in s:
        return None
    cls, fn = s.rsplit("::", 1)
    return cls.split()[-1] if " " in cls and "<" not in cls else cls, fn


def rule_b(item, functions):
    if not item.get("name", "").startswith("__catch$"):
        return None
    rva = item["rva"]
    for f in functions:
        for r in f["ranges"]:
            if int(r["low"], 16) <= rva < int(r["high"], 16):
                pdb = f.get("pdb", {})
                labels = pdb.get("labels") or []
                if pdb.get("funclet_kind") or any((l.get("rva") if isinstance(l, dict) else None) == rva for l in labels):
                    return "B_CATCH_LABEL_IN_FUNCLET"
                return None
    return None


def make_ctx(cdir, truth, funcs):
    import capstone
    import pefile
    pubs = json.loads((truth / "oracle_publics.json").read_text(encoding="utf-8"))
    by_name = {p["name"]: p for p in pubs if p.get("rva") is not None}
    by_rva = collections.defaultdict(set)
    for p in pubs:
        if p.get("rva") is not None:
            by_rva[p["rva"]].add(p["name"])
    exe = next(cdir.glob("*.exe"))
    pe = pefile.PE(str(exe), fast_load=True)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    names = {f["name"] for f in funcs}
    rec_at = collections.defaultdict(set)
    for f in funcs:
        for r in f["ranges"]:
            rec_at[int(r["low"], 16)].add(f["name"])
    return {"by_name": by_name, "by_rva": by_rva, "pe": pe, "md": md, "rec_at": rec_at,
            "has_record": lambda q: q in names or KW.sub("", q) in {KW.sub("", n) for n in names}}


def pure_target(image, ctx):
    """True if every image candidate is _purecall, or a thunk whose final jmp lands on _purecall."""
    pe, md = ctx["pe"], ctx["md"]
    if not image:
        return False
    for n in image:
        if n == "_purecall":
            continue
        p = ctx["by_name"].get(n)
        if not p:
            return False
        code = pe.get_data(p["rva"], max(p.get("length") or 16, 16))
        target = None
        for ins in md.disasm(code, p["rva"]):
            if ins.mnemonic == "jmp":
                op = ins.op_str
                target = int(op, 16) if op.startswith("0x") else None
                break
        if target is None or "_purecall" not in ctx["by_rva"].get(target, set()):
            return False
    return True


def thunk_lands_on(image, ctx, qual):
    """True if some image candidate is a thunk whose first jmp lands on an address where the oracle has
    a function record named `qual` (folded records included)."""
    pe, md = ctx["pe"], ctx["md"]
    want = KW.sub("", qual).replace(" ", "")
    for n in image:
        p = ctx["by_name"].get(n)
        if not p:
            continue
        code = pe.get_data(p["rva"], max(p.get("length") or 16, 16))
        for ins in md.disasm(code, p["rva"]):
            if ins.mnemonic == "jmp":
                if ins.op_str.startswith("0x"):
                    t = int(ins.op_str, 16)
                    if want in {KW.sub("", x).replace(" ", "") for x in ctx["rec_at"].get(t, ())}:
                        return True
                break
    return False


def rule_c(item, ctx=None):
    if item.get("what") == "fields differ":
        ol, op = item.get("only_layout", []), item.get("only_pdb", [])
        if ol and not op and all(str(n).endswith(")") for n, _ in ol):
            return "C_VTORDISP_FIELD"
        return None
    layout = item.get("layout") or ""
    image = [n for n in item.get("image", []) if n]
    if layout.startswith("(vtordisp) "):
        m = method_of(layout)
        if m:
            cls, fn = m
            simple = KW.sub("", cls)
            for n in image:
                if fn == "{dtor}" and n.startswith("??_E") and "$4" in n:
                    if KW.sub("", undname([n])[0]).replace(" ", "").find(simple.replace(" ", "") + "::") >= 0 or n.startswith("??_E" + simple + "@@"):
                        return "C_VTORDISP_THUNK_SLOT"
                if n.startswith("?%s@%s@@$4" % (fn, simple)):
                    return "C_VTORDISP_THUNK_SLOT"
            if ctx and fn != "{dtor}" and pure_target(image, ctx) and not ctx["has_record"](simple + "::" + fn):
                return "C_PURE_VIA_VTORDISP"
            if ctx and fn != "{dtor}" and thunk_lands_on(image, ctx, simple + "::" + fn):
                return "C_VTORDISP_THUNK_FOLDED"
        return None
    if layout.endswith("::{dtor}"):
        cls = KW.sub("", layout[:-len("::{dtor}")]).replace(" ", "")
        for u in undname(image):
            u2 = KW.sub("", u).replace(" ", "")
            if (cls + "::`vectordeletingdestructor'") in u2 or (cls + "::`scalardeletingdestructor'") in u2:
                return "C_ELABORATED_KEYWORD"
        return None
    want = KW.sub("", layout).replace(" ", "")
    for u in undname(image):
        u2 = KW.sub("", u)
        # undecorated full signatures: keep the qualified name before the parameter list
        m = re.search(r"([\w:<>,~ ]+::[\w~]+)\(", u2)
        cand = (m.group(1) if m else u2).split(" ")[-1] if m else u2
        if cand.replace(" ", "") == want or u2.replace(" ", "") == want:
            return "C_ELABORATED_KEYWORD"
    return None


def main():
    report = {}
    totals = collections.Counter()
    for cdir in sorted((OUT / "builds").iterdir()):
        truth = cdir / CELL / "truth"
        cc = json.loads((truth / "crosscheck.json").read_text(encoding="utf-8"))
        funcs = json.loads((truth / "oracle_functions.json").read_text(encoding="utf-8"))["functions"]
        rows = {"A": {"unexplained_before": len(cc["A_exception_table"]["unexplained"])}}
        left = {"A": cc["A_exception_table"]["unexplained"], "B": [], "C": []}
        ctx = make_ctx(cdir / CELL, truth, funcs)
        for key, part, rule in (("B", "B_map_file", lambda x: rule_b(x, funcs)), ("C", "C_class_layout", lambda x: rule_c(x, ctx))):
            items = cc[part]["unexplained"]
            by = collections.Counter()
            for it in items:
                r = rule(it)
                if r:
                    by[r] += 1
                else:
                    left[key].append(it)
            rows[key] = {"unexplained_before": len(items), "explained_by_rule": dict(by), "still_unexplained": len(left[key])}
            totals.update(by)
        report[cdir.name] = {"rows": rows, "still_unexplained_items": left}
        print("%-6s A %d | B %d -> %d | C %d -> %d" % (cdir.name, rows["A"]["unexplained_before"], rows["B"]["unexplained_before"],
                                                       rows["B"]["still_unexplained"], rows["C"]["unexplained_before"], rows["C"]["still_unexplained"]))
    print("explained by rule:", dict(totals))
    (CONTROLS / "modelset" / "crosscheck_explained.json").write_text(json.dumps({"rules_applied": dict(totals), "programs": report}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
