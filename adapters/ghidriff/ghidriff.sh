#!/bin/bash
# ghidriff 1.0.0 matching on one pair (substitute for Diaphora). See gd_run.py.
# Usage: ghidriff.sh <old build> <new build> <out dir> <time limit seconds>
set -uo pipefail
OLD="$1"; NEW="$2"; OUT="$3"; LIMIT="$4"
mkdir -p /tmp/in "$OUT"
cp "/out/builds/$OLD/program.gzf" "/tmp/in/$OLD.gzf"
cp "/out/builds/$NEW/program.gzf" "/tmp/in/$NEW.gzf"
python3 /s/container/measure.py "$OUT/meta.json" tool=ghidriff old="$OLD" new="$NEW" limit_s="$LIMIT" -- \
  timeout "$LIMIT" /opt/venv/bin/python3 /s/container/gd_run.py "/tmp/in/$OLD.gzf" "/tmp/in/$NEW.gzf" "$OUT"
