"""Text blocks for prompts: calls, control flow and variables of one function.

Split from data/loader.py; every class, function and assignment is unchanged.
"""

from __future__ import annotations

from typing import Any, Dict, List


def format_calls_for_prompt(calls: List[Dict[str, Any]]) -> str:
    """Format a function's call edges into prompt text.

    Example output::

        This function calls:
        - printf (DIRECT, external)
        - FUN_00401234 (DIRECT)
        - <indirect call> (INDIRECT)
    """
    if not calls:
        return "(no outgoing calls)"
    lines = ["This function calls:"]
    for c in calls:
        name = c.get("callee_name") or "<indirect call>"
        kind = c.get("call_kind", "UNKNOWN")
        ext = ", external" if c.get("is_external_target") else ""
        lines.append(f"  - {name} ({kind}{ext})")
    return "\n".join(lines)


def format_cfg_for_prompt(cfg: Dict[str, Any]) -> str:
    """Format a CFG summary into prompt text.

    Example output::

        Control-flow summary:
        - Basic blocks: 5
        - Edges: 7
        - Cyclomatic complexity: 3
        - Has indirect jumps: no
        - CFG completeness: HIGH
    """
    if not cfg:
        return "(no CFG data)"
    indirect = "yes" if cfg.get("has_indirect_jumps") else "no"
    return (
        "Control-flow summary:\n"
        f"  - Basic blocks: {cfg.get('bb_count', '?')}\n"
        f"  - Edges: {cfg.get('edge_count', '?')}\n"
        f"  - Cyclomatic complexity: {cfg.get('cyclomatic', '?')}\n"
        f"  - Has indirect jumps: {indirect}\n"
        f"  - CFG completeness: {cfg.get('cfg_completeness', '?')}"
    )


def format_variables_for_prompt(variables: List[Dict[str, Any]]) -> str:
    """Format a function's variables into prompt text.

    Example output::

        Variables:
        - __c: int (PARAM, REGISTER)
        - local_10: long (LOCAL, STACK)
    """
    if not variables:
        return "(no variable data)"
    lines = ["Variables:"]
    for v in variables:
        name = v.get("name", "?")
        tstr = v.get("type_str", "?")
        kind = v.get("var_kind", "?")
        storage = v.get("storage_class", "?")
        lines.append(f"  - {name}: {tstr} ({kind}, {storage})")
    return "\n".join(lines)
