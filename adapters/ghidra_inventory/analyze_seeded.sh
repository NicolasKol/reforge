#!/bin/bash
# Labelled config seeded-cdlist (2026-12-03): analyze.sh's two calls unchanged, plus one pre-script that creates the
# seed file's functions before auto-analysis (SeedFunctionStarts.java). analyze.sh itself stays as frozen.
# Usage: analyze_seeded.sh <build> <exe path inside container> <seed file inside container>
set -euo pipefail
B="$1"; EXE="$2"; SEED="$3"; OUT="/out/builds/$B"
test -s "$SEED"
mkdir -p /tmp/in /tmp/proj "$OUT"
cp "$EXE" "/tmp/in/$B.exe"
sha256sum "/tmp/in/$B.exe" > "$OUT/input.sha256"
python3 /s/container/measure.py "$OUT/meta.json" tool=ghidra-analyze build="$B" config=seeded-cdlist -- \
  /ghidra/support/analyzeHeadless /tmp/proj difftools -import "/tmp/in/$B.exe" \
  -scriptPath /s/ghidra_scripts -preScript DisablePdbAnalyzers.java \
  -preScript SeedFunctionStarts.java "$SEED" "$OUT/seed_result.json" \
  -postScript DiffToolsExport.java "$OUT" \
  -log "$OUT/ghidra.log" -scriptlog "$OUT/script.log"
test -s "$OUT/seed_result.json"
/ghidra/support/analyzeHeadless /tmp/proj difftools -process "$B.exe" -noanalysis \
  -scriptPath /s/ghidra_scripts -postScript ExportGzf.java "$OUT/program.gzf" \
  -postScript ListFunctions.java "$OUT/functions_final.jsonl" \
  -log "$OUT/ghidra_gzf.log" -scriptlog "$OUT/script_gzf.log" > "$OUT/gzf.stdout" 2>&1
test -s "$OUT/program.gzf"
test -s "$OUT/functions_final.jsonl"
