"""Source variants of one function, produced with the tree-sitter C parser (no regex rewriting).

- mutants(): one small semantic change inside the function body per mutant:
    AOR  arithmetic operator replaced   (+ <-> -, * <-> /, % -> *)
    ROR  relational operator replaced   (< <-> <=, > <-> >=, == <-> !=)   [boundary / negation]
    LCR  logical connector replaced     (&& <-> ||)
    BOR  bitwise / shift operator       (& <-> |, ^ -> |, << <-> >>)
    CRP  integer constant off by one    (n -> n+1, and n -> n-1 for n > 0)
- rename_reorder(): parameters and locals renamed to invented identifiers; runs of adjacent local
  declarations whose initialisers are side-effect free and independent are reversed.
Each variant is the whole source tree with one function edited; the caller rebuilds the program.
"""
import random
from pathlib import Path

import tree_sitter_c
from tree_sitter import Language, Parser

LANG = Language(tree_sitter_c.language())
PARSER = Parser(LANG)

SWAPS = {
    "+": ("AOR", ["-"]), "-": ("AOR", ["+"]), "*": ("AOR", ["/"]), "/": ("AOR", ["*"]), "%": ("AOR", ["*"]),
    "<": ("ROR", ["<="]), "<=": ("ROR", ["<"]), ">": ("ROR", [">="]), ">=": ("ROR", [">"]),
    "==": ("ROR", ["!="]), "!=": ("ROR", ["=="]),
    "&&": ("LCR", ["||"]), "||": ("LCR", ["&&"]),
    "&": ("BOR", ["|"]), "|": ("BOR", ["&"]), "^": ("BOR", ["|"]), "<<": ("BOR", [">>"]), ">>": ("BOR", ["<<"]),
}


def walk(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def func_name(fdef):
    d = fdef.child_by_field_name("declarator")
    while d is not None and d.type not in ("function_declarator",):
        d = d.child_by_field_name("declarator")
    if d is None:
        return None
    inner = d.child_by_field_name("declarator")
    while inner is not None and inner.type != "identifier":
        inner = inner.child_by_field_name("declarator")
    return inner.text.decode() if inner is not None else None


def find_function(src: bytes, name: str, decl_line: int):
    tree = PARSER.parse(src)
    best = None
    for n in walk(tree.root_node):
        if n.type == "function_definition" and func_name(n) == name:
            if n.start_point[0] <= decl_line - 1 <= n.end_point[0]:
                return n, tree
            best = best or n
    return best, tree


def mutation_sites(fdef):
    body = fdef.child_by_field_name("body")
    sites = []
    for n in walk(body):
        if n.type == "binary_expression":
            op = n.child_by_field_name("operator")
            if op is not None and op.type in SWAPS:
                cls, repl = SWAPS[op.type]
                for r in repl:
                    sites.append({"op": cls, "start": op.start_byte, "end": op.end_byte, "old": op.type, "new": r,
                                  "line": op.start_point[0] + 1})
        elif n.type == "number_literal":
            t = n.text.decode()
            core = t.rstrip("uUlL")
            suffix = t[len(core):]
            try:
                v = int(core, 0)
            except ValueError:
                continue  # floating literal
            if n.parent is not None and n.parent.type in ("subscript_designator", "array_declarator", "case_statement"):
                # array sizes / designators change types, not behaviour; case labels kept (duplicates break builds)
                continue
            sites.append({"op": "CRP", "start": n.start_byte, "end": n.end_byte, "old": t, "new": f"{v + 1}{suffix}",
                          "line": n.start_point[0] + 1})
            if v > 0:
                sites.append({"op": "CRP", "start": n.start_byte, "end": n.end_byte, "old": t, "new": f"{v - 1}{suffix}",
                              "line": n.start_point[0] + 1})
    return sites


def apply_edit(src: bytes, site):
    return src[:site["start"]] + site["new"].encode() + src[site["end"]:]


def mutants(src: bytes, name: str, decl_line: int, k: int, seed: str):
    fdef, _ = find_function(src, name, decl_line)
    if fdef is None:
        return [], 0
    sites = mutation_sites(fdef)
    rng = random.Random(seed)
    chosen = sites if len(sites) <= k else rng.sample(sites, k)
    return [(s, apply_edit(src, s)) for s in chosen], len(sites)


# ------------------------------------------------------------------ rename + reorder
def _declared_names(decl):
    """Identifiers declared by a declaration / parameter_declaration node."""
    out = []
    for c in decl.children:
        if c.type in ("init_declarator", "identifier", "pointer_declarator", "array_declarator", "function_declarator",
                      "parenthesized_declarator"):
            d = c
            while d is not None and d.type != "identifier":
                d = d.child_by_field_name("declarator")
            if d is not None:
                out.append(d)
    return out


def rename_reorder(src: bytes, name: str, decl_line: int, seed: str):
    fdef, tree = find_function(src, name, decl_line)
    if fdef is None:
        return None, {"error": "function not found"}
    rng = random.Random(seed)
    names = {}
    fdecl = fdef.child_by_field_name("declarator")
    while fdecl is not None and fdecl.type != "function_declarator":
        fdecl = fdecl.child_by_field_name("declarator")
    params = fdecl.child_by_field_name("parameters")
    for p in params.children:
        if p.type == "parameter_declaration":
            for idn in _declared_names(p):
                names[idn.text.decode()] = None
    body = fdef.child_by_field_name("body")
    for n in walk(body):
        if n.type == "declaration":
            for idn in _declared_names(n):
                names[idn.text.decode()] = None
    used = {n.text.decode() for n in walk(tree.root_node) if n.type in ("identifier", "type_identifier", "field_identifier")}
    filescope = set()
    for top in tree.root_node.children:
        if top.type == "declaration":
            filescope.update(i.text.decode() for i in _declared_names(top))
        elif top.type == "function_definition":
            filescope.add(func_name(top))
    for nm in list(names):
        if nm in filescope:   # a local shadowing a file-scope name: renaming could capture the global's uses
            del names[nm]
    mapping = {}
    for i, old in enumerate(names):
        while True:
            new = "zq%s_%d" % ("".join(rng.choice("abcdefghjkmnpqrstuvwxyz") for _ in range(4)), i)
            if new not in used:
                break
        mapping[old] = new
    edits = []
    for n in walk(fdef):
        if n.type == "identifier" and n.text.decode() in mapping and n.start_byte >= params.start_byte:
            edits.append((n.start_byte, n.end_byte, mapping[n.text.decode()].encode()))
    # reorder: runs of adjacent declarations in a compound statement
    reorders = 0
    for n in walk(body):
        if n.type != "compound_statement":
            continue
        run = []
        kids = [c for c in n.children if c.type not in ("{", "}", "comment")]
        for c in kids + [None]:
            if c is not None and c.type == "declaration" and _reorderable(c):
                run.append(c)
                continue
            if len(run) >= 2 and _independent(run):
                edits.append(("reorder", run))
                reorders += 1
            run = []
    # apply: renames inside moved declarations must follow the move, so build text per declaration
    out = _apply(src, edits)
    return out, {"renamed": mapping, "reordered_runs": reorders}


def _reorderable(decl):
    for n in walk(decl):
        if n.type in ("call_expression", "assignment_expression", "update_expression", "compound_literal_expression"):
            return False
    t = decl.child_by_field_name("type")
    if t is not None and t.type in ("struct_specifier", "union_specifier", "enum_specifier") and t.child_by_field_name("body") is not None:
        return False
    if any(c.type == "storage_class_specifier" for c in decl.children):
        return False   # static locals keep their order
    return True


def _independent(run):
    declared = set()
    for d in run:
        for idn in _declared_names(d):
            declared.add(idn.text.decode())
    for d in run:
        own = {i.text.decode() for i in _declared_names(d)}
        for n in walk(d):
            if n.type == "identifier" and n.text.decode() in declared and n.text.decode() not in own:
                # initialiser or array size refers to another declaration of the run
                parent = n.parent
                if parent is not None and parent.type in ("init_declarator", "array_declarator") and parent.child_by_field_name("declarator") == n:
                    continue
                return False
    return True


def _apply(src, edits):
    renames = sorted([e for e in edits if e[0] != "reorder"], key=lambda e: e[0])
    reorders = [e[1] for e in edits if e[0] == "reorder"]

    def text(lo, hi):
        out, pos = b"", lo
        for s, e, new in renames:
            if s >= lo and e <= hi:
                out += src[pos:s] + new
                pos = e
        return out + src[pos:hi]

    # reversed runs: replace span [first.start, last.end] with declarations in reverse order, keeping separators
    spans = []
    for run in reorders:
        pieces = [text(d.start_byte, d.end_byte) for d in run]
        seps = [src[run[i].end_byte:run[i + 1].start_byte] for i in range(len(run) - 1)]
        rev = pieces[::-1]
        new = rev[0]
        for i, sep in enumerate(seps):
            new += sep + rev[i + 1]
        spans.append((run[0].start_byte, run[-1].end_byte, new))
    spans.sort()
    out, pos = b"", 0
    for s, e, new in spans:
        out += text(pos, s) + new
        pos = e
    return out + text(pos, len(src))
