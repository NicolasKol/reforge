"""
change_level.py - how different are two builds? Truth-free statistics from the binaries alone, so the same
numbers can be computed for the real target's pair and compared with the lab pairs.

    python change_level.py <analyst dir> OLD:NEW [OLD:NEW ...]

Per pair: functions on each side; share of the newer build's functions (with >= 6 instructions) whose
masked code hash occurs in the older build; share whose mnemonic sequence occurs; share of RTTI vslot
names present on both sides; share of referenced strings present on both sides.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from funcmatch_msvc import extract
from funcmatch_msvc import match
from targets.lab import lab_root

CACHE = lab_root() / "tool_loop" / "cache"


def level(dA, dB):
    A, B = match.Side(dA, "A"), match.Side(dB, "B")
    big = [e for e in B.entries if B.F[e]["n"] >= 6]
    hA, mA = set(A.hmask.values()), set(A.hmn.values())
    vA = {k for v in A.vkey.values() for k in v}
    vB = {k for v in B.vkey.values() for k in v}
    sA = {s for v in A.strs.values() for s in v}
    sB = {s for v in B.strs.values() for s in v}
    return {"old": dA["meta"]["folder"], "new": dB["meta"]["folder"],
            "functions_old": len(A.entries), "functions_new": len(B.entries),
            "masked_hash_shared_pct": round(100 * sum(B.hmask[e] in hA for e in big) / max(len(big), 1), 1),
            "mnemonic_seq_shared_pct": round(100 * sum(B.hmn[e] in mA for e in big) / max(len(big), 1), 1),
            "vslot_names_shared_pct": round(100 * len(vA & vB) / max(len(vB), 1), 1),
            "strings_shared_pct": round(100 * len(sA & sB) / max(len(sB), 1), 1)}


def main(argv):
    an = Path(argv[0])
    out = []
    for spec in argv[1:]:
        a, b = spec.split(":")
        dA = extract.load_or_extract(an / a / "target.exe", CACHE)
        dB = extract.load_or_extract(an / b / "target.exe", CACHE)
        r = level(dA, dB)
        print(json.dumps(r))
        out.append(r)
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
