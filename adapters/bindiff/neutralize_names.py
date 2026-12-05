"""Copy a BinExport file with address-derived function names neutralised (same length, so the
protobuf stays valid): UndefinedFunction_<9 hex> (made by the BinExport Ghidra exporter for code it
promotes to functions) and thunk_FUN_<9 hex> (Ghidra's display name for thunks to unnamed functions).
BinDiff treats both as real names, so its "name hash matching" step would pair functions that merely
sit at the same address. After this, all such names are identical and the step cannot use them.
Usage: neutralize_names.py <in.BinExport> <out.BinExport> <report.json>
"""
import json
import re
import sys

PAT = re.compile(rb"(UndefinedFunction_|thunk_FUN_)[0-9a-fA-F]{9}(?![0-9a-fA-F])")
src, dst, rep = sys.argv[1:4]
data = open(src, "rb").read()
counts = {}


def sub(m):
    counts[m.group(1).decode()] = counts.get(m.group(1).decode(), 0) + 1
    return m.group(1) + b"0" * 9


out = PAT.sub(sub, data)
assert len(out) == len(data)
open(dst, "wb").write(out)
json.dump({"in": src, "replaced": counts}, open(rep, "w"))
print("neutralised", counts)
