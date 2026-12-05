#!/bin/bash
# One Ghidra 12.0.3 analysis of one analyst executable, then exports.
# Call 1: import + default analysis (PDB analyzers off) + DiffToolsExport (functions.jsonl = Ghidra's own
#         inventory, program.BinExport). The BinExport exporter promotes undefined code to functions and
#         that change is saved with the program.
# Call 2: ExportGzf (packed saved program) + ListFunctions (functions_final.jsonl = the inventory every
#         tool works on).
# Usage: analyze.sh <build> <exe path inside container>
set -euo pipefail
B="$1"; EXE="$2"; OUT="/out/builds/$B"
mkdir -p /tmp/in /tmp/proj "$OUT"
cp "$EXE" "/tmp/in/$B.exe"
sha256sum "/tmp/in/$B.exe" > "$OUT/input.sha256"
python3 /s/container/measure.py "$OUT/meta.json" tool=ghidra-analyze build="$B" -- \
  /ghidra/support/analyzeHeadless /tmp/proj difftools -import "/tmp/in/$B.exe" \
  -scriptPath /s/ghidra_scripts -preScript DisablePdbAnalyzers.java \
  -postScript DiffToolsExport.java "$OUT" \
  -log "$OUT/ghidra.log" -scriptlog "$OUT/script.log"
/ghidra/support/analyzeHeadless /tmp/proj difftools -process "$B.exe" -noanalysis \
  -scriptPath /s/ghidra_scripts -postScript ExportGzf.java "$OUT/program.gzf" \
  -postScript ListFunctions.java "$OUT/functions_final.jsonl" \
  -log "$OUT/ghidra_gzf.log" -scriptlog "$OUT/script_gzf.log" > "$OUT/gzf.stdout" 2>&1
test -s "$OUT/program.gzf"
test -s "$OUT/functions_final.jsonl"
