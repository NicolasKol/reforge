#!/bin/bash
# Ghidra Auto Version Tracking on one pair, in a fresh project restored from the two gzf files.
# Usage: vt.sh <old build> <new build> <config: default|aggressive> <out dir>
set -euo pipefail
OLD="$1"; NEW="$2"; CFG="$3"; OUT="$4"
mkdir -p /tmp/in /tmp/vt "$OUT"
cp "/out/builds/$OLD/program.gzf" "/tmp/in/old_$OLD.gzf"
cp "/out/builds/$NEW/program.gzf" "/tmp/in/new_$NEW.gzf"
/ghidra/support/analyzeHeadless /tmp/vt P -import "/tmp/in/old_$OLD.gzf" "/tmp/in/new_$NEW.gzf" -noanalysis \
  -log "$OUT/import.log" > "$OUT/import.stdout" 2>&1
ls -la /tmp/vt/P.rep/idata 2>/dev/null | head -3 || true
OPTS=()
if [ "$CFG" = "aggressive" ]; then OPTS=(-postScript SetAggressiveVTOptions.java); fi
python3 /s/container/measure.py "$OUT/meta.json" tool=ghidra-vt config="$CFG" old="$OLD" new="$NEW" -- \
  /ghidra/support/analyzeHeadless /tmp/vt P -process "new_$NEW" -noanalysis \
  -scriptPath /s/ghidra_scripts "${OPTS[@]}" \
  -postScript AutoVersionTrackingScript.java / vt_session "/old_$OLD" \
  -postScript DumpVTSession.java vt_session "$OUT/matches.jsonl" \
  -log "$OUT/ghidra.log" -scriptlog "$OUT/script.log"
test -s "$OUT/matches.jsonl"
