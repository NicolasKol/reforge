"""Neutral claim records and one adapter per tool output.

A claim is what a tool asserts about one binary, in a shape that does not
depend on the tool:

    binary_sha256   SHA-256 of the analysed file (the join key, with address)
    kind            "function"      a function starts at `address`; if the tool
                                    also states its extent, `ranges` holds it
                    "code_range"    the tool names a range of code without
                                    saying it is a function (unwind tables)
    address         integer virtual address
    ranges          list of [start, end) pairs, HALF-OPEN, or null
    value           tool-specific payload that is not a label (e.g. a name)
    tool            "ghidra" | "rea"
    tool_version    version string of the tool
    route           how the tool was asked (command or operation)
    labels          what the tool says about its own claim (dict; may be empty)

Adapters are the only place where a tool's address convention is converted.
"""
from __future__ import annotations

import json
from pathlib import Path


def claim(sha, kind, address, ranges, value, tool, tool_version, route, labels=None) -> dict:
    return {
        "binary_sha256": sha, "kind": kind, "address": int(address),
        "ranges": None if ranges is None else [[int(s), int(e)] for s, e in ranges],
        "value": value, "tool": tool, "tool_version": tool_version,
        "route": route, "labels": labels or {},
    }


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


# ── Ghidra, through the pipeline's export ───────────────────────────────────

def ghidra_from_body_ranges(path: Path, sha: str) -> list[dict]:
    """ExportBodyRanges.java: every body range; ends INCLUSIVE -> +1."""
    rows = _jsonl(path)
    version = next(r["ghidra_version"] for r in rows if r["_type"] == "summary")
    out = []
    for r in rows:
        if r["_type"] != "function":
            continue
        ranges = [(lo, hi + 1) for lo, hi in r["ranges_inclusive"]]
        if sum(e - s for s, e in ranges) != r["total_bytes"]:
            raise ValueError(f"{path}: {r['entry_va']}: inclusive-end reading contradicts total_bytes")
        out.append(claim(sha, "function", r["entry_va"], ranges, {"name": r["name"]},
                         "ghidra", version, "analyzeHeadless+ExportBodyRanges.java", {
                             "symbol_source": r["symbol_source"],
                             "is_external": r["is_external"], "is_thunk": r["is_thunk"],
                             "no_return": r["no_return"], "block": r["block"],
                         }))
    return out


def ghidra_from_pipeline_functions(path: Path, sha: str, version: str) -> list[dict]:
    """The pipeline's functions.jsonl: only min and max of the body are stored.

    body_end_va is INCLUSIVE (ExportDecompJsonl.java: getMaxAddress) -> +1.
    If size_bytes differs from max-min+1 the body is not contiguous and the
    single range over-states it; the label `contiguous` records that.
    """
    out = []
    for r in _jsonl(path):
        if r["body_start_va"] is None:
            ranges, contiguous = None, None
        else:
            ranges = [(r["body_start_va"], r["body_end_va"] + 1)]
            contiguous = r["size_bytes"] == r["body_end_va"] - r["body_start_va"] + 1
        out.append(claim(sha, "function", r["entry_va"], ranges, {"name": r["name"]},
                         "ghidra", version, "pipeline functions.jsonl", {
                             "is_external": r["is_external_block"], "is_thunk": r["is_thunk"],
                             "block": r["section_hint"], "contiguous": contiguous,
                         }))
    return out


# ── REA ─────────────────────────────────────────────────────────────────────

def _default_space_address(text: str) -> int | None:
    """REA writes default-space addresses as 0x…; other spaces as <space>:0x…."""
    return None if ":" in text else int(text, 16)


# Record-level limitation texts are free text. They are sorted into named kinds
# here, by fixed substrings; anything unrecognised is kept under "other" so
# that an unknown statement is counted, never dropped.
GENERIC_LIMITATIONS = (
    "The session serves operations only after Ghidra reports default auto-analysis complete",
    "Ghidra Program checkpoint mode is",
    "Cancelling an active Ghidra request terminates",
    "Default-space addresses use lowercase",
    "Known provider defect ghidra-9996",
    "Known provider defect ghidra-10154",
    "REA saves initial completed analysis",
    "The live project is a temporary working copy",
)


def limitation_kind(text: str) -> str:
    if any(text.startswith(g) for g in GENERIC_LIMITATIONS):
        return "generic"
    if "reports a terminal call" in text:
        if "inferred" in text:
            return "terminal_call_inferred_noreturn"
        if "hasNoReturn=true" in text:
            return "terminal_call_noreturn_flag"
        return "terminal_call_returning_target"
    if "fall-through" in text or "fallthrough" in text:
        return "fallthrough_excluded_statement"
    if "relocation" in text:
        return "unapplied_relocation"
    return "other"


def rea_functions(path: Path, sha: str, version: str) -> tuple[list[dict], dict]:
    """functions.jsonl written by run_rea.py (fields copied from procedure_info
    and analyze_function Evidence). Body range ends are INCLUSIVE -> +1.

    The convention is checked on every record: the converted ranges must add
    up to the total_bytes REA reports itself.
    """
    out, stats = [], {"records": 0, "non_default_space": 0, "body_unavailable": 0,
                      "convention_checked": 0, "other_limitations": {}}
    for f in _jsonl(path):
        stats["records"] += 1
        addr = _default_space_address(f["address"])
        if addr is None:
            stats["non_default_space"] += 1
            continue
        body = f["body"] or {}
        if body.get("available"):
            ranges = [(int(r["start"], 16), int(r["end"], 16) + 1) for r in body["ranges"]]
            if sum(e - s for s, e in ranges) != body["total_bytes"]:
                raise ValueError(f"{path}: {f['address']}: inclusive-end reading contradicts total_bytes")
            stats["convention_checked"] += 1
        else:
            ranges = None
            stats["body_unavailable"] += 1
        kinds: dict[str, int] = {}
        for text in f["info_limitations"] or []:
            k = limitation_kind(text)
            kinds[k] = kinds.get(k, 0) + 1
            if k == "other":
                stats["other_limitations"][text[:160]] = stats["other_limitations"].get(text[:160], 0) + 1
        rc = f["dossier_relationship_coverage"] or {}
        api = f["native_api"] or {}
        params = api.get("parameters") or []
        labels = {
            "confidence": f["info_confidence"],
            "symbol_source": (f["symbol"] or {}).get("source"),
            "is_thunk": (f["classification"] or {}).get("thunk"),
            "is_external": (f["classification"] or {}).get("external"),
            "non_contiguous": body.get("non_contiguous"),
            "coverage_status": rc.get("status"),
            "coverage_limited": "+".join(rc.get("limited_directions") or []) or "none",
            "callers_status": (f["callers_op"]["relationship_coverage"] or {}).get("status"),
            "callees_status": (f["callees_op"]["relationship_coverage"] or {}).get("status"),
            "has_unresolved_calls": bool(f["unresolved_calls"]),
            "terminal_call_returning_target": kinds.get("terminal_call_returning_target", 0) > 0,
            "terminal_call_noreturn_flag": kinds.get("terminal_call_noreturn_flag", 0) > 0,
            "terminal_call_inferred_noreturn": kinds.get("terminal_call_inferred_noreturn", 0) > 0,
            "fallthrough_excluded_statement": kinds.get("fallthrough_excluded_statement", 0) > 0,
            "unapplied_relocation": kinds.get("unapplied_relocation", 0) > 0,
            "other_limitation": kinds.get("other", 0) > 0,
            "api_signature_source": api.get("signature_source"),
            "api_calling_convention": api.get("calling_convention"),
            "api_return_confidence": (api.get("return_type") or {}).get("confidence"),
            "api_param_confidence": "+".join(sorted({p["confidence"] for p in params})) or "no-params",
        }
        out.append(claim(sha, "function", addr, ranges,
                         {"name": f["name"], "callers": f["callers"], "callees": f["callees"],
                          "n_params": len(params)},
                         "rea", version, "mcp:procedure_info+analyze_function (provider ghidra)", labels))
    return out, stats


def rea_unwind(path: Path, sha: str, version: str) -> tuple[list[dict], dict]:
    """Evidence of inspect-elf-unwind-ranges. Here `end` is EXCLUSIVE (unlike
    REA's Ghidra body ranges). Checked on every record against `size`.
    """
    ev = json.loads(path.read_text(encoding="utf-8"))
    n = ev["normalized_result"]
    if n["page"]["next_offset"] is not None:
        raise ValueError(f"{path}: result is paged; more ranges exist")
    out = []
    for r in n["ranges"]:
        s, e = int(r["start"], 16), int(r["end"], 16)
        if e - s != int(r["size"]):
            raise ValueError(f"{path}: {r['start']}: exclusive-end reading contradicts size")
        out.append(claim(sha, "code_range", s, [(s, e)], {"symbol": r["symbol"]},
                         "rea", version, "cli:inspect-elf-unwind-ranges", {
                             "confidence": ev["confidence"],
                             "section": (r["section"] or {}).get("name"),
                             "coverage_status": n["coverage"]["status"],
                             "eh_frame_hdr_agreement": n["coverage"]["eh_frame_hdr_agreement"],
                         }))
    stats = {"records": len(out), "convention_checked": len(out),
             "coverage_status": n["coverage"]["status"], "eh_frame": n["eh_frame"]["status"]}
    return out, stats
