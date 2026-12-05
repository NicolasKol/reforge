"""
ts_cpp.py - oracle_ts's core (parse, function index, structural nodes, verdict inputs) on tree-sitter-cpp.

Port rules: every identifier and hash is computed exactly as oracle_ts v0.1.1 computes it
  span_id = tu_path:start_byte:end_byte ; context_hash = oracle_ts.core.normalizer.normalize_and_hash(text)
  ts_func_id = span_id:context_hash ; node_hash_raw = sha256(raw text)
and the normaliser and the structural-node allowlist are imported from this repository (read-only), not copied.

What is new is only what the streaming design needs: one parse of a TU records every candidate node with
enough facts to rebuild oracle_ts's output under the as-written rules AND under each deviation, after the
.i file is gone:
  is_root_child   oracle_ts reads only root.children of type function_definition (as written)
  kind            function_definition | lambda_expression
  name_c          name by oracle_ts's C declarator rules (as written)
  name_cpp        name by C++ declarator rules (qualified_identifier, field_identifier, destructor_name, ...)
  flags for the verdict (deep nesting, anonymous aggregate (C rule), nonstandard extension markers)
  n_parse_errors_in_span, in_error_subtree
"""
from __future__ import annotations

import bisect
import sys
from importlib.metadata import version

import tree_sitter_cpp as tscpp
from tree_sitter import Language, Parser


from oracle_ts.core.normalizer import normalize_and_hash, raw_hash  # noqa: E402  (unchanged)
from oracle_ts.core.node_index import STRUCTURAL_NODE_TYPES  # noqa: E402  (unchanged)
from oracle_ts.policy.verdict import _has_nonstandard_extension  # noqa: E402  (unchanged)

_LANG = Language(tscpp.language())
_PARSER = Parser(_LANG)
DEEP_NESTING_THRESHOLD = 8          # TsProfile.v0().deep_nesting_threshold


def parser_version() -> str:
    return "tree-sitter==%s; tree-sitter-cpp==%s" % (version("tree-sitter"), version("tree-sitter-cpp"))


# ----------------------------------------------------------------------------------------- names
def name_c(node):
    """oracle_ts.core.function_index._extract_function_name, unchanged rules (C declarators only)."""
    d = node.child_by_field_name("declarator")
    return _c_ident(d) if d is not None else None


def _c_ident(node):
    t = node.type
    if t == "identifier":
        return node.text.decode("utf-8", errors="replace")
    if t in ("function_declarator", "pointer_declarator", "array_declarator"):
        inner = node.child_by_field_name("declarator")
        return _c_ident(inner) if inner is not None else None
    if t == "parenthesized_declarator":
        for ch in node.children:
            r = _c_ident(ch)
            if r is not None:
                return r
    return None


_CPP_LEAF = ("identifier", "field_identifier", "qualified_identifier", "destructor_name", "operator_name",
             "operator_cast", "template_function", "template_method", "dependent_name")


def name_cpp(node):
    """C++ declarator rules: the C rules plus qualified/field/destructor/operator/template names and
    reference/attributed declarators.  A lambda has no declarator; it is named '<lambda>'."""
    if node.type == "lambda_expression":
        return "<lambda>"
    d = node.child_by_field_name("declarator")
    if d is None:
        return None
    return _cpp_ident(d)


def _cpp_ident(node):
    t = node.type
    if t in _CPP_LEAF:
        return node.text.decode("utf-8", errors="replace")
    if t in ("function_declarator", "pointer_declarator", "array_declarator", "attributed_declarator"):
        inner = node.child_by_field_name("declarator")
        if inner is not None:
            return _cpp_ident(inner)
    if t in ("parenthesized_declarator", "reference_declarator", "attributed_declarator"):
        for ch in node.named_children:
            r = _cpp_ident(ch)
            if r is not None:
                return r
    return None


# ----------------------------------------------------------------------------------------- facts
def _anon_aggregate(node) -> bool:
    """oracle_ts.policy.verdict._has_anonymous_aggregate, iterative (deep C++ trees exceed recursion)."""
    st = [node]
    while st:
        n = st.pop()
        if n.type in ("struct_specifier", "union_specifier", "enum_specifier"):
            if n.child_by_field_name("name") is None and n.child_by_field_name("body") is not None:
                return True
        st.extend(n.children)
    return False


def _structural(func_node, src: bytes):
    """oracle_ts.core.node_index.index_structural_nodes, iterative; same allowlist, depth and flag."""
    out = []
    st = [(func_node, 0)]
    while st:
        n, d = st.pop()
        if n.type in STRUCTURAL_NODE_TYPES:
            out.append({"node_type": n.type, "start_line": n.start_point[0], "end_line": n.end_point[0],
                        "start_byte": n.start_byte, "end_byte": n.end_byte,
                        "node_hash_raw": raw_hash(src[n.start_byte:n.end_byte]), "depth": d,
                        "uncertainty_flags": ["DEEP_NESTING"] if d >= DEEP_NESTING_THRESHOLD else []})
        for ch in reversed(n.children):
            st.append((ch, d + 1))
    # recursive pre-order in oracle_ts: parent before children, children left to right
    out.sort(key=lambda s: (s["start_byte"], -s["end_byte"], s["depth"]))
    return out


def parse_and_index(src: bytes, tu_path: str):
    """Returns (tu_facts, functions).  tu_facts: parse status, error list, root child count.
    functions: one dict per function_definition (any depth) and lambda_expression."""
    tree = _PARSER.parse(src)
    root = tree.root_node
    errors = []                       # (start_byte, line, column, message)
    funcs_nodes = []
    st = [(root, False)]
    while st:
        n, in_err = st.pop()
        if n.type == "ERROR" or n.is_missing:
            errors.append((n.start_byte, n.start_point[0], n.start_point[1],
                           "MISSING(%s)" % n.type if n.is_missing else "ERROR"))
        if n.type in ("function_definition", "lambda_expression"):
            funcs_nodes.append((n, in_err))
        child_err = in_err or n.type == "ERROR"
        for ch in n.children:
            st.append((ch, child_err))
    errors.sort()
    err_bytes = [e[0] for e in errors]
    funcs = []
    for n, in_err in funcs_nodes:
        sb, eb = n.start_byte, n.end_byte
        text = src[sb:eb]
        ctx = normalize_and_hash(text)
        span_id = "%s:%d:%d" % (tu_path, sb, eb)
        body = n.child_by_field_name("body")
        if body is not None and body.type == "compound_statement":
            sig = (sb, body.start_byte, n.start_point[0], body.start_point[0])
            bod = (body.start_byte, body.end_byte, body.start_point[0], body.end_point[0])
        else:
            sig = (sb, eb, n.start_point[0], n.end_point[0])
            bod = (eb, eb, n.end_point[0], n.end_point[0])
        sn = _structural(n, src)
        funcs.append({
            "kind": n.type, "is_root_child": n.parent is not None and n.parent.id == root.id,
            "in_error_subtree": in_err,
            "name_c": name_c(n) if n.type == "function_definition" else None, "name_cpp": name_cpp(n),
            "start_line": n.start_point[0], "end_line": n.end_point[0], "start_byte": sb, "end_byte": eb,
            "signature_span": sig, "body_span": bod,
            "span_id": span_id, "context_hash": ctx, "ts_func_id": span_id + ":" + ctx, "node_hash_raw": raw_hash(text),
            "structural_nodes": sn,
            "deep_nesting": any(s["uncertainty_flags"] for s in sn),
            "anon_aggregate": _anon_aggregate(n),
            "nonstandard_ext": _has_nonstandard_extension(text),
            "n_parse_errors_in_span": bisect.bisect_left(err_bytes, eb) - bisect.bisect_left(err_bytes, sb),
        })
    funcs.sort(key=lambda f: (f["start_byte"], -f["end_byte"]))
    tu = {"parse_status": "ERROR" if errors else "OK", "root_child_count": root.child_count,
          "parse_errors": [[e[1], e[2], e[3]] for e in errors]}
    return tu, funcs
