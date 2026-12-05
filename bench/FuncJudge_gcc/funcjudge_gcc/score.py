"""Tool-agnostic scoring of neutral claims against truth.

Everything here works on half-open integer ranges (see truth.py) and never
looks at which tool produced a claim.
"""
from __future__ import annotations

from funcjudge_gcc.truth import Truth, intersect, merge, size, subtract


def _addr_index(claims: list[dict]) -> dict[int, dict]:
    idx: dict[int, dict] = {}
    for c in claims:
        if c["address"] in idx:
            raise ValueError(f"two claims at address {c['address']:#x}")
        idx[c["address"]] = c
    return idx


def _extent(truth_ranges, tool_ranges, other_truth, padding) -> dict:
    t, b = merge(truth_ranges), merge([tuple(r) for r in tool_ranges])
    inter = size(intersect(t, b))
    extra = subtract(b, t)
    missing_padding = size(intersect(subtract(t, b), padding))
    return {
        "missing_padding": missing_padding,
        "exact_ignoring_padding": size(extra) == 0 and size(t) - inter == missing_padding,
        "tool_bytes": size(b),
        "inter": inter,
        "missing": size(t) - inter,
        "extra": size(extra),
        "extra_in_other_function": size(intersect(extra, other_truth)),
        "exact": t == b,
        "tool_n_ranges": len(b),
    }


def score_functions(truth: Truth, claims: list[dict], padding=()) -> tuple[list[dict], list[dict]]:
    """Claims of kind "function".

    Returns (truth_rows, claim_rows).
      truth_rows  one per truth function: was its entry claimed, and how does
                  the claimed extent compare with the true one, byte by byte
      claim_rows  one per claim: what the claimed start is according to truth
    A truth function is `found` only if a claim sits exactly at its entry.
    """
    idx = _addr_index(claims)
    all_claimed = merge([tuple(r) for c in claims for r in (c["ranges"] or [])])
    truth_rows = []
    for f in truth.functions:
        c = idx.get(f.entry)
        row = {"dwarf_function_id": f.dwarf_function_id, "name": f.name, "entry": f.entry,
               "truth_bytes": f.n_bytes, "truth_n_ranges": len(f.ranges), "found": c is not None,
               "covered_by_any_claim": size(intersect(f.ranges, all_claimed)),
               "has_extent": bool(c and c["ranges"] is not None)}
        if row["has_extent"]:
            others = [r for g in truth.functions if g is not f for r in g.ranges]
            row.update(_extent(f.ranges, c["ranges"], others, list(padding)))
        truth_rows.append(row)
    claim_rows = []
    for c in claims:
        claim_rows.append({"address": c["address"], "class": truth.classify_start(c["address"]),
                           "bytes": size([tuple(r) for r in c["ranges"]]) if c["ranges"] else None,
                           "n_ranges": len(c["ranges"]) if c["ranges"] else None,
                           "name": (c["value"] or {}).get("name"), "labels": c["labels"]})
    return truth_rows, claim_rows


def score_ranges(truth: Truth, claims: list[dict], padding=()) -> tuple[list[dict], list[dict]]:
    """Claims of kind "code_range" (a tool names ranges of code, not functions).

    A truth function is `found` if some claimed range starts exactly at its
    entry. Its claimed extent is the union of all claimed ranges that start
    inside the function, so a function described by two unwind entries (a
    main part and a split-off part) can still be exact.
    """
    idx = _addr_index(claims)
    all_claimed = merge([tuple(r) for c in claims for r in c["ranges"]])
    truth_rows = []
    for f in truth.functions:
        mine = [tuple(r) for c in claims for r in c["ranges"]
                if any(s <= c["address"] < e for s, e in f.ranges)]
        row = {"dwarf_function_id": f.dwarf_function_id, "name": f.name, "entry": f.entry,
               "truth_bytes": f.n_bytes, "truth_n_ranges": len(f.ranges), "found": f.entry in idx,
               "covered_by_any_claim": size(intersect(f.ranges, all_claimed)),
               "has_extent": bool(mine)}
        if mine:
            others = [r for g in truth.functions if g is not f for r in g.ranges]
            row.update(_extent(f.ranges, mine, others, list(padding)))
        truth_rows.append(row)
    claim_rows = [{"address": c["address"], "class": truth.classify_start(c["address"]),
                   "bytes": size([tuple(r) for r in c["ranges"]]), "n_ranges": 1,
                   "name": None, "labels": c["labels"]} for c in claims]
    return truth_rows, claim_rows


def diff_function_claims(a: list[dict], b: list[dict]) -> list[dict]:
    """Function-by-function difference of two tools' claims on one binary."""
    ia, ib = _addr_index(a), _addr_index(b)
    rows = []
    for addr in sorted(set(ia) | set(ib)):
        x, y = ia.get(addr), ib.get(addr)
        if x is None or y is None:
            rows.append({"address": addr, "status": "only_right" if x is None else "only_left",
                         "left": x and x["ranges"], "right": y and y["ranges"]})
            continue
        rx = merge([tuple(r) for r in x["ranges"]]) if x["ranges"] is not None else None
        ry = merge([tuple(r) for r in y["ranges"]]) if y["ranges"] is not None else None
        attrs = [k for k in ("is_thunk", "is_external")
                 if k in x["labels"] and k in y["labels"] and x["labels"][k] != y["labels"][k]]
        name_differs = (x["value"] or {}).get("name") != (y["value"] or {}).get("name")
        rows.append({"address": addr, "status": "same_body" if rx == ry else "different_body",
                     "left": x["ranges"], "right": y["ranges"], "flag_differences": attrs,
                     "name_differs": name_differs,
                     "left_name": (x["value"] or {}).get("name"), "right_name": (y["value"] or {}).get("name")})
    return rows
