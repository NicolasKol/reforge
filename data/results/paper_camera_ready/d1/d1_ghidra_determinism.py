#!/usr/bin/env python3
"""
D1 - Ghidra decompilation determinism check (Reviewer 2, point 5).

Reviewer 2 asked us to *quantify*, rather than merely cite, how stable Ghidra's
x86-64 decompilation is in practice. This script measures that directly: it
compares the decompiled pseudocode of the SAME stripped binaries across two (or
more) independent Ghidra headless runs and reports the fraction of functions
whose pseudocode is byte-for-byte identical.

There are NO LLM calls here. This is pure decompiler re-execution + text diff.
The outcome is a single sentence for section 3.1 / footnote 1, e.g.:
    "Across two independent Ghidra runs on the same x86-64 stripped binaries,
     99.4% of the N decompiled functions were byte-identical, confirming that
     decompilation variance is negligible for the configuration used here."
or, if variance is non-trivial, a quantified noise figure to report honestly.

--------------------------------------------------------------------------------
TWO WAYS TO USE THIS SCRIPT
--------------------------------------------------------------------------------

MODE A (preferred - reuse the existing pipeline):
  If the Reforge Ghidra worker can be pointed at an output directory, just run
  the decompilation stage of the pipeline TWICE into two different directories
  (run_a/, run_b/) over the SAME stripped binaries, then diff:

      python d1_ghidra_determinism.py compare \
          --run-a out/run_a --run-b out/run_b \
          --field c_raw --key-fields test_case,function_addr

  Each run dir is expected to contain the per-function decompile records the
  pipeline already emits (JSONL/CSV/Parquet), one row per function, carrying at
  least: an identifying key (e.g. test_case + function address/name) and the
  decompiled text field (default: c_raw).

MODE B (standalone - drive Ghidra directly):
  If it is easier to re-decompile outside the pipeline, use the two helper
  subcommands below to (1) generate a tiny Ghidra postscript that dumps each
  function's pseudocode, and (2) run analyzeHeadless twice. Then use `compare`.

      # 1) write the Ghidra dump script (Jython) to disk
      python d1_ghidra_determinism.py emit-ghidra-script > dump_decomp.py

      # 2) run headless twice (adjust GHIDRA_HEADLESS + paths); do this for each binary
      $GHIDRA_HEADLESS proj_a A -import bin.stripped -postScript dump_decomp.py out/run_a
      $GHIDRA_HEADLESS proj_b B -import bin.stripped -postScript dump_decomp.py out/run_b

      # 3) compare
      python d1_ghidra_determinism.py compare --run-a out/run_a --run-b out/run_b

  IMPORTANT determinism hygiene for a fair test:
    * same Ghidra version (the thesis used Ghidra 12.0) and same analysis options
    * single-threaded if possible (-max-cpu 1) to remove scheduling nondeterminism
    * identical import/analysis settings between the two runs
    * compare only functions present in BOTH runs (the script does this)

--------------------------------------------------------------------------------
INTERPRETING THE RESULT
--------------------------------------------------------------------------------
  * ~100% identical  -> report stability; footnote 1 becomes a measured claim.
  * <100% identical   -> report the exact figure as a quantified, honest noise
                         bound; also inspect a few diffs (the script can dump
                         them) to see whether they are cosmetic (whitespace,
                         label numbering) or structural.
  Optionally pass --normalize to ignore cosmetic differences (whitespace and
  Ghidra's auto-generated label/var suffixes) and report BOTH raw and normalized
  identity rates - reviewers appreciate seeing both.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


# ----------------------------------------------------------------------------- 
# loading records
# -----------------------------------------------------------------------------
def load_records(path: Path):
    """Load per-function records from a dir (concatenate files) or a single file."""
    import pandas as pd
    files = []
    if path.is_dir():
        for ext in ("*.jsonl", "*.json", "*.csv", "*.parquet"):
            files.extend(sorted(path.glob(ext)))
        if not files:
            raise SystemExit(f"no data files found under {path}")
    else:
        files = [path]

    frames = []
    for f in files:
        if f.suffix == ".jsonl":
            frames.append(pd.read_json(f, lines=True))
        elif f.suffix == ".json":
            frames.append(pd.read_json(f))
        elif f.suffix == ".parquet":
            frames.append(pd.read_parquet(f))
        elif f.suffix in (".csv", ".tsv"):
            frames.append(pd.read_csv(f, sep="," if f.suffix == ".csv" else "\t"))
    df = pd.concat(frames, ignore_index=True)
    return df


def pick_key(df, key_fields):
    """Build a per-row key from the requested fields, auto-discovering if needed."""
    if key_fields:
        cols = [c.strip() for c in key_fields.split(",")]
        missing = [c for c in cols if c not in df.columns]
        if missing:
            raise SystemExit(f"key fields not found: {missing}; available: {list(df.columns)}")
    else:
        # auto-discover a reasonable composite key
        candidates = []
        for pat in [r"test_?case", r"program|binary|module", r"func.*addr|address|entry", r"func.*name|^name$"]:
            for c in df.columns:
                if re.search(pat, c, re.I):
                    candidates.append(c); break
        cols = list(dict.fromkeys(candidates))
        if not cols:
            raise SystemExit(f"could not auto-discover a key; pass --key-fields; columns: {list(df.columns)}")
        print(f"  auto key fields: {cols}")
    return df[cols].astype(str).agg("\u241f".join, axis=1)


# ----------------------------------------------------------------------------- 
# normalization (optional): strip cosmetic differences
# -----------------------------------------------------------------------------
def normalize(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    # collapse whitespace
    t = re.sub(r"\s+", " ", text).strip()
    # neutralize Ghidra auto-generated numeric suffixes on labels/vars/addresses
    t = re.sub(r"\b(LAB|FUN|DAT|SUB|UNK|loc|local|uVar|iVar|lVar|pVar|uStack|local_)_?[0-9a-fA-F]+", r"\1_X", t)
    t = re.sub(r"0x[0-9a-fA-F]+", "0xX", t)
    return t


def digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()


# ----------------------------------------------------------------------------- 
# compare subcommand
# -----------------------------------------------------------------------------
def cmd_compare(args):
    a = load_records(Path(args.run_a))
    b = load_records(Path(args.run_b))
    field = args.field
    for name, df in (("run-a", a), ("run-b", b)):
        if field not in df.columns:
            raise SystemExit(f"{name}: text field '{field}' not found; columns: {list(df.columns)}")

    a = a.assign(_k=pick_key(a, args.key_fields))
    b = b.assign(_k=pick_key(b, args.key_fields))

    # deduplicate keys (keep first) and align on the intersection
    a = a.drop_duplicates("_k").set_index("_k")
    b = b.drop_duplicates("_k").set_index("_k")
    common = a.index.intersection(b.index)
    only_a, only_b = len(a.index.difference(b.index)), len(b.index.difference(a.index))
    n = len(common)
    if n == 0:
        raise SystemExit("no shared function keys between the two runs - check --key-fields")

    ta = a.loc[common, field].astype(str)
    tb = b.loc[common, field].astype(str)

    raw_identical = (ta.map(digest).values == tb.map(digest).values)
    raw_rate = raw_identical.mean()

    result = {
        "functions_compared": int(n),
        "only_in_run_a": int(only_a),
        "only_in_run_b": int(only_b),
        "raw_identical": int(raw_identical.sum()),
        "raw_identity_rate": round(float(raw_rate), 4),
    }

    if args.normalize:
        na = ta.map(lambda s: digest(normalize(s)))
        nb = tb.map(lambda s: digest(normalize(s)))
        norm_identical = (na.values == nb.values)
        result["normalized_identical"] = int(norm_identical.sum())
        result["normalized_identity_rate"] = round(float(norm_identical.mean()), 4)

    # dump a few differing examples for inspection
    if args.dump_diffs and raw_rate < 1.0:
        import difflib
        diff_keys = [k for k, same in zip(common, raw_identical) if not same][: args.dump_diffs]
        outp = Path("d1_diffs.txt")
        with outp.open("w", encoding="utf-8") as fh:
            for k in diff_keys:
                fh.write(f"===== {k} =====\n")
                d = difflib.unified_diff(
                    str(ta.loc[k]).splitlines(), str(tb.loc[k]).splitlines(),
                    "run_a", "run_b", lineterm="", n=2)
                fh.write("\n".join(list(d)[:60]) + "\n\n")
        print(f"  wrote {len(diff_keys)} example diffs to {outp}")

    print("\n=== D1 Ghidra determinism result ===")
    print(json.dumps(result, indent=2))

    Path("d1_result.json").write_text(json.dumps(result, indent=2))
    print("written: d1_result.json")

    rate = result.get("normalized_identity_rate", result["raw_identity_rate"]) * 100
    kind = "normalized" if args.normalize else "raw"
    print("\nSuggested sentence (verify, then paste into footnote 1 / \u00a73.1):")
    print(f'  "In a direct check, we decompiled the same x86-64 stripped binaries in two '
          f'independent Ghidra runs and found {rate:.1f}% of the {n} functions '
          f'{"identical after normalizing cosmetic labelling" if args.normalize else "byte-identical"}, '
          f'confirming that decompilation variance is negligible for the configuration used here."')
    if rate < 99.0:
        print("  [!] identity rate < 99% - report the exact figure honestly and inspect d1_diffs.txt "
              "to characterize whether differences are cosmetic or structural.")


# ----------------------------------------------------------------------------- 
# emit-ghidra-script subcommand (MODE B helper)
# -----------------------------------------------------------------------------
GHIDRA_DUMP_SCRIPT = r'''# dump_decomp.py  (Ghidra/Jython postScript)
# Emits one JSONL line per function: {"function_name","function_addr","c_raw"}.
# Usage (per binary), run TWICE into different output dirs:
#   $GHIDRA_HEADLESS <projdir> <projname> -import <bin.stripped> \
#       -postScript dump_decomp.py <out_dir> -deleteProject -max-cpu 1
import json, os
from ghidra.app.decompiler import DecompInterface
from ghidra.util.task import ConsoleTaskMonitor

out_dir = getScriptArgs()[0] if getScriptArgs() else "."
if not os.path.isdir(out_dir):
    os.makedirs(out_dir)
prog = getCurrentProgram()
name = prog.getName()
outp = os.path.join(out_dir, name + ".decomp.jsonl")

ifc = DecompInterface()
ifc.openProgram(prog)
mon = ConsoleTaskMonitor()

fm = prog.getFunctionManager()
with open(outp, "w") as fh:
    for f in fm.getFunctions(True):
        if f.isThunk() or f.isExternal():
            continue
        res = ifc.decompileFunction(f, 60, mon)
        c = res.getDecompiledFunction().getC() if res and res.decompileCompleted() else ""
        rec = {"function_name": f.getName(),
               "function_addr": str(f.getEntryPoint()),
               "c_raw": c}
        fh.write(json.dumps(rec) + "\n")
print("wrote " + outp)
'''


def cmd_emit(args):
    sys.stdout.write(GHIDRA_DUMP_SCRIPT)


# ----------------------------------------------------------------------------- 
def main():
    ap = argparse.ArgumentParser(description="D1 Ghidra decompilation determinism check")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("compare", help="diff two decompile runs")
    c.add_argument("--run-a", required=True)
    c.add_argument("--run-b", required=True)
    c.add_argument("--field", default="c_raw", help="text field holding pseudocode (default c_raw)")
    c.add_argument("--key-fields", default=None,
                   help="comma-separated identifying columns (auto-discovered if omitted)")
    c.add_argument("--normalize", action="store_true",
                   help="also report identity after stripping cosmetic whitespace/label differences")
    c.add_argument("--dump-diffs", type=int, default=10,
                   help="write up to N example diffs when not 100%% identical (0 to disable)")
    c.set_defaults(func=cmd_compare)

    e = sub.add_parser("emit-ghidra-script", help="print the Ghidra Jython dump script to stdout")
    e.set_defaults(func=cmd_emit)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
