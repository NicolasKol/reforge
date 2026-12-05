"""Does this build of Ghidra reproduce the stored pipeline output?

Compares, for every binary in the list, the five files this evaluation wrote
(<results>/<arm>/<program>/<level>/ghidra_decompile/) with the ones stored in
the lab tree (<lab>/<program>/<level>/stripped/ghidra_decompile/).

A file counts as identical when its parsed content is equal. Only two things
are set aside, and both are reported: line endings (the stored tree was
written on Windows in part) and report.json's `timestamp`.

For files that differ, the differing records and fields are listed, so a
difference is never just a count.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from adapters.ghidra_inventory.common import LAB_ROOT, read_binlist, split_rel  # noqa: E402

FILES = ["functions.jsonl", "variables.jsonl", "cfg.jsonl", "calls.jsonl", "report.json"]


def load(path: Path):
    text = path.read_text(encoding="utf-8")
    crlf = "\r\n" in text
    if path.suffix == ".json":
        obj = json.loads(text)
        obj.pop("timestamp", None)
        return obj, crlf
    return [json.loads(l) for l in text.splitlines() if l.strip()], crlf


def diff_fields(a, b) -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    return ["<value>"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--arm", required=True, help="results sub-folder, e.g. /results/ghidra-12.0.3")
    ap.add_argument("--against", help="compare with another results sub-folder instead of the stored lab output "
                                        "(e.g. a second pass: /results/passB/ghidra-12.2)")
    ap.add_argument("--show", type=int, default=3)
    a = ap.parse_args()

    totals = Counter()
    field_counter = Counter()
    for rel in read_binlist(a.list):
        program, level = split_rel(rel)
        mine = Path(a.arm) / program / level / "ghidra_decompile"
        stored = (Path(a.against) / program / level / "ghidra_decompile" if a.against
                  else LAB_ROOT / program / level / "stripped" / "ghidra_decompile")
        for name in FILES:
            totals["files"] += 1
            if not (mine / name).exists():
                totals["missing_mine"] += 1
                print(f"MISSING {program}/{level}/{name}")
                continue
            x, _ = load(mine / name)
            y, crlf = load(stored / name)
            totals["stored_crlf"] += crlf
            if x == y:
                totals["identical"] += 1
                continue
            totals["different"] += 1
            if isinstance(x, list):
                n = 0
                if len(x) != len(y):
                    print(f"DIFF {program}/{level}/{name}: {len(x)} records here, {len(y)} stored")
                for i, (rx, ry) in enumerate(zip(x, y)):
                    if rx != ry:
                        fields = diff_fields(rx, ry)
                        field_counter.update(f"{name}:{f}" for f in fields)
                        if n < a.show:
                            ident = rx.get("entry_hex") or rx.get("function_id") or i
                            print(f"DIFF {program}/{level}/{name} record {ident}: fields {fields}")
                            for f in fields[:2]:
                                print(f"      here  : {json.dumps(rx.get(f))[:300]}")
                                print(f"      stored: {json.dumps(ry.get(f))[:300]}")
                        n += 1
            else:
                fields = diff_fields(x, y)
                field_counter.update(f"{name}:{f}" for f in fields)
                print(f"DIFF {program}/{level}/{name}: fields {fields}")
                for f in fields[:4]:
                    print(f"      here  : {json.dumps(x.get(f))[:300]}")
                    print(f"      stored: {json.dumps(y.get(f))[:300]}")
    print("--- totals ---")
    print(dict(totals))
    if field_counter:
        print("differing fields:", dict(field_counter.most_common()))
    return 0 if totals["different"] == 0 and totals["missing_mine"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
