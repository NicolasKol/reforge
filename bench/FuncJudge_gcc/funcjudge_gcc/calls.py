"""Direct call edges of the debug build, from GNU objdump.

This is a second, tool-independent view of who calls whom, used only to ask
whether REA's caller/callee coverage labels separate right from wrong lists.
It is NOT part of the function-boundary truth.

Source: `objdump -d` of the DEBUG binary (linear sweep with symbols, AT&T
syntax). Every instruction line whose mnemonic is a call or a jump is
classified; a line that is a call or jump but fits no known operand shape is
counted in `unparsed`, so coverage of the parser is measured, not assumed.

Edges are reported per truth function:
  calls       targets of direct `call` instructions inside the function
  tail_jumps  targets of direct jumps that leave the function and land on
              the start of another function or PLT stub (tail calls)
  indirect    number of indirect calls and jumps (targets unknown)
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from funcjudge_gcc.truth import Truth, contains

JUMPS = {"jmp", "jmpq", "ja", "jae", "jb", "jbe", "jc", "je", "jg", "jge", "jl", "jle", "jna", "jnae",
         "jnb", "jnbe", "jnc", "jne", "jng", "jnge", "jnl", "jnle", "jno", "jnp", "jns", "jnz", "jo",
         "jp", "jpe", "jpo", "js", "jz", "jrcxz", "jecxz", "bnd jmp", "notrack jmp"}
CALLS = {"call", "callq", "bnd call", "notrack call"}


@dataclass
class Edges:
    calls: set[int] = field(default_factory=set)
    tail_jumps: set[int] = field(default_factory=set)
    indirect_calls: int = 0
    indirect_jumps: int = 0


@dataclass
class CallOracle:
    per_function: dict[int, Edges]          # truth entry -> edges
    callers: dict[int, set[int]]            # callee address -> entries of truth functions calling it
    outside_callers: dict[int, int]         # callee address -> number of call sites outside any truth function
    padding: list                           # half-open ranges of padding instructions (multi-byte no-ops)
    stats: dict


def _instructions(debug_binary: Path):
    out = subprocess.run(["objdump", "-d", "--no-show-raw-insn", str(debug_binary)],
                         capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        # instruction lines are "  401136:\tmnemonic operands"
        head, sep, rest = line.partition(":\t")
        if not sep:
            continue
        try:
            addr = int(head.strip(), 16)
        except ValueError:
            continue
        yield addr, rest.strip()


SEGMENT_PREFIXES = {"data16", "cs", "ds", "es", "ss", "fs", "gs"}


def is_padding(text: str) -> bool:
    """A no-op instruction as compilers emit for alignment (nop, nopw, nopl,
    with operand-size or segment prefixes, and the two-byte xchg %ax,%ax)."""
    toks = [t for t in text.split() if t not in SEGMENT_PREFIXES]
    if not toks:
        return True          # a line of prefixes only: part of a long no-op objdump split in two
    return toks[0] in ("nop", "nopw", "nopl") or toks[:2] == ["xchg", "%ax,%ax"]


def _split(text: str) -> tuple[str, str]:
    for prefix in ("bnd ", "notrack "):
        if text.startswith(prefix):
            m, _, ops = text[len(prefix):].partition(" ")
            return prefix + m, ops.strip()
    m, _, ops = text.partition(" ")
    return m, ops.strip()


def build(truth: Truth, debug_binary: Path) -> CallOracle:
    entries = {f.entry for f in truth.functions}
    starts = set(entries) | set(truth.func_symbols)
    stats = {"instructions": 0, "direct_calls": 0, "indirect_calls": 0, "direct_jumps": 0,
             "indirect_jumps": 0, "unparsed": 0, "unparsed_examples": []}
    per = {f.entry: Edges() for f in truth.functions}
    callers: dict[int, set[int]] = {}
    outside: dict[int, int] = {}

    def owner(addr: int):
        for f in truth.functions:
            if contains(f.ranges, addr):
                return f
        return None

    insns = list(_instructions(debug_binary))
    padding = []
    stats["padding_instructions"] = 0
    for i, (addr, text) in enumerate(insns):
        if "nop" in text and not is_padding(text):
            stats["nop_like_not_counted_as_padding"] = stats.get("nop_like_not_counted_as_padding", 0) + 1
        if is_padding(text):
            kind = " ".join(t for t in text.split()[:3] if not t.startswith("0x"))
            stats.setdefault("padding_kinds", {})
            stats["padding_kinds"][kind] = stats["padding_kinds"].get(kind, 0) + 1
            nxt = insns[i + 1][0] if i + 1 < len(insns) else addr + 1
            if 0 < nxt - addr <= 15:          # x86 instructions are at most 15 bytes; larger means a section gap
                padding.append((addr, nxt))
                stats["padding_instructions"] += 1

    for addr, text in insns:
        stats["instructions"] += 1
        mnem, ops = _split(text)
        is_call, is_jump = mnem in CALLS, mnem in JUMPS
        if not (is_call or is_jump):
            if mnem.startswith(("call", "jmp")) or (mnem.startswith("j") and len(mnem) <= 5):
                stats["unparsed"] += 1
                stats["unparsed_examples"].append(text[:60])
            continue
        target = None
        if ops.startswith("*"):
            stats["indirect_calls" if is_call else "indirect_jumps"] += 1
        else:
            tok = ops.split(" ")[0]
            try:
                target = int(tok, 16)
            except ValueError:
                stats["unparsed"] += 1
                stats["unparsed_examples"].append(text[:60])
                continue
            stats["direct_calls" if is_call else "direct_jumps"] += 1
        f = owner(addr)
        if f is None:
            if is_call and target is not None:
                outside[target] = outside.get(target, 0) + 1
            continue
        e = per[f.entry]
        if target is None:
            if is_call:
                e.indirect_calls += 1
            else:
                e.indirect_jumps += 1
        elif is_call:
            e.calls.add(target)
            callers.setdefault(target, set()).add(f.entry)
        elif not contains(f.ranges, target):
            sec = truth.section_of(target)
            if target in starts or (sec and sec[0].startswith(".plt")):
                e.tail_jumps.add(target)
                callers.setdefault(target, set()).add(f.entry)
    stats["unparsed_examples"] = stats["unparsed_examples"][:5]
    return CallOracle(per, callers, outside, padding, stats)
