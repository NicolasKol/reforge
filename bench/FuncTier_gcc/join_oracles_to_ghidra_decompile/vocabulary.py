"""Frozen vocabulary of the truth-to-decompiler join: match kinds and variable verdicts.

Split from data/enums.py; every class, function and assignment is unchanged.
"""

from __future__ import annotations

from enum import Enum


class GhidraMatchKind(str, Enum):
    """Result of DWARF→Ghidra function mapping by PC-range overlap.

    JOINED_STRONG — ≥ 90 % of DWARF range bytes overlap a single Ghidra func.
    JOINED_WEAK   — 30–89 % overlap.
    MULTI_MATCH   — multiple Ghidra candidates within ε of the best overlap.
    NO_MATCH      — no Ghidra function body overlaps the DWARF range.
    NO_RANGE      — DWARF ranges missing / unusable; join not attempted.
    """

    JOINED_STRONG = "JOINED_STRONG"
    JOINED_WEAK   = "JOINED_WEAK"
    MULTI_MATCH   = "MULTI_MATCH"
    NO_MATCH      = "NO_MATCH"
    NO_RANGE      = "NO_RANGE"


class VarJoinVerdict(str, Enum):
    """Verdict for DWARF→Ghidra variable mapping (future — v1 stub).

    MATCH      — exactly one Ghidra variable shares the same storage identity.
    ALIAS      — multiple Ghidra variables share the same storage identity.
    DISAPPEAR  — DWARF storage identity exists, no Ghidra variable has it.
    UNSCOPED   — DWARF storage identity missing / optimized out.
    """

    MATCH     = "MATCH"
    ALIAS     = "ALIAS"
    DISAPPEAR = "DISAPPEAR"
    UNSCOPED  = "UNSCOPED"
