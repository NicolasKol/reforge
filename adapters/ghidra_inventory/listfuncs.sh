#!/bin/bash
# One-off: final function list of an already analysed build, from its gzf.
set -euo pipefail
B="$1"; OUT="/out/builds/$B"
mkdir -p /tmp/in /tmp/lp; cp "$OUT/program.gzf" "/tmp/in/$B.gzf"
/ghidra/support/analyzeHeadless /tmp/lp P -import "/tmp/in/$B.gzf" -noanalysis \
  -scriptPath /s/ghidra_scripts -postScript ListFunctions.java "$OUT/functions_final.jsonl" > "$OUT/listfuncs.stdout" 2>&1
test -s "$OUT/functions_final.jsonl"
