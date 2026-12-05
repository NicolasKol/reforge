"""Seed list for the labelled config seeded-cdlist (2026-12-03), analyst side only (stripped target.exe; no PDB, map,
truth or grader).

    python seed_cdlist.py <build> [...]        -> out/builds/<build>_seeded/seed_starts.txt, seed_summary.json,
                                                  claims_inventory_seed.jsonl
    python seed_cdlist.py --plain <build> [...] -> out/builds/<build>__plain_inventory/claims_inventory_final.jsonl

The seed is the lab matcher's own front-end function list, built exactly as tool_loop/extract.py builds its entries
(cd-toolbox via claims_vslot.run_tool, imported unchanged): every exception-directory row is folded into its chain
root (cdfunc.chain_parents), so a chained .pdata entry is a fragment of its root and never a start of its own; then
cd-toolbox's gap functions whose start is not already a root. Each start carries its source: `pdata_root` or
`gap:<kind>` (lea-jmp, leaf, thunk, import-thunk, undecoded).

claims_inventory_seed.jsonl: one function_start claim per seed start, route = source, for the declared consultation
"how many seeded starts are not true function starts, by origin" (`grade.py <build>_seeded seed inventory_seed`). --plain writes the frozen build's final inventory as function_start claims into a separate folder, so a
plain inventory that was never graded can be graded without touching the frozen build folder.
"""
import collections
import json
import sys
from pathlib import Path

from bench.harness.difftools.run import BUILDS, MOUNTS, OUT
from bench.harness.difftools.to_claims import inventory, sha_of
from bench.harness.difftools.pdata_starts import starts as pdata_starts

from funcmatch_msvc.front import baseline as claims_vslot  # noqa: E402


def seed_list(exe):
    t = claims_vslot.run_tool(exe, claims_vslot.DEFAULT_CD_TOOLBOX)
    rows, parent = t["rows"], t["parent"]
    src = {}
    for i in range(len(rows)):
        src[int(rows[parent[i]][0])] = "pdata_root"
    for s, e, kind, target in t["gap_funcs"]:
        s = int(s)
        if s not in src:
            src[s] = "gap:" + kind
    return src, len(rows)


def seeded(b):
    key, folder = BUILDS[b]
    exe = MOUNTS[key] / folder / "target.exe"
    src, nrows = seed_list(exe)
    pd = pdata_starts(exe)
    chained = set(pd["chained_starts"])
    d = OUT / "builds" / f"{b}_seeded"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "seed_starts.txt", "w", newline="\n") as f:
        f.write(f"# seeded-cdlist seed for {b}: rva_hex source (matcher front end; chained .pdata fragments folded)\n")
        for rva in sorted(src):
            f.write(f"{rva:x} {src[rva]}\n")
    sha = sha_of(b)
    with open(d / "claims_inventory_seed.jsonl", "w", newline="\n") as f:
        for rva in sorted(src):
            f.write(json.dumps({"binary_sha256": sha, "kind": "function_start", "address": rva, "value": None,
                                "route": src[rva], "attrs": {"evidence": src[rva]}}) + "\n")
    have = (OUT / "builds" / b / "functions_final.jsonl").exists()  # smoke builds: no plain inventory to compare
    plain = inventory(b, final=False) if have else {}
    plain_final = inventory(b, final=True) if have else {}
    per = collections.Counter(src.values())
    summ = {"build": b, "exe": str(exe), "exception_rows": nrows, "pdata_primary": len(pd["primary_starts"]),
            "pdata_chained_entries": len(chained), "seed_starts": len(src), "per_source": dict(sorted(per.items())),
            "roots_that_are_chained_pdata_entries": len(set(r for r, s in src.items() if s == "pdata_root") & chained),
            "seeds_not_in_plain_ghidra_analysis": len(set(src) - set(plain)),
            "seeds_not_in_plain_final_inventory": len(set(src) - set(plain_final)),
            "plain_final_not_in_seed": len(set(plain_final) - set(src)),
            "per_source_not_in_plain_final": dict(sorted(collections.Counter(
                s for r, s in src.items() if r not in plain_final).items()))}
    (d / "seed_summary.json").write_text(json.dumps(summ, indent=1), newline="\n")
    print(json.dumps(summ))


def plain(b):
    d = OUT / "builds" / f"{b}__plain_inventory"
    d.mkdir(parents=True, exist_ok=True)
    sha = sha_of(b)
    ghidra, final = inventory(b, final=False), inventory(b, final=True)
    with open(d / "claims_inventory_final.jsonl", "w", newline="\n") as f:  # same claims as inventory_claims.py
        for rva, r in sorted(final.items()):
            route = "ghidra" if rva in ghidra else "binexport_promoted"
            ev = "thunk" if r["thunk"] else "function"
            f.write(json.dumps({"binary_sha256": sha, "kind": "function_start", "address": rva, "value": None,
                                "route": route, "attrs": {"extent_end": rva + r["size"], "evidence": ev}}) + "\n")
    print(b, "plain inventory claims:", len(final))


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--plain":
        for b in args[1:]:
            plain(b)
    else:
        for b in args:
            seeded(b)
