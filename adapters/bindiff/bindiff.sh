#!/bin/bash
# BinDiff 8 on one pair of BinExport files, shipped default configuration.
# Usage: bindiff.sh <old build> <new build> <out dir> [noaddrnames]
#   noaddrnames: feed BinDiff copies whose address-derived names are neutralised (neutralize_names.py)
set -euo pipefail
OLD="$1"; NEW="$2"; OUT="$3"; VARIANT="${4:-default}"
mkdir -p "$OUT" /tmp/be
P="/out/builds/$OLD/program.BinExport"; S="/out/builds/$NEW/program.BinExport"
if [ "$VARIANT" = "noaddrnames" ]; then
  python3 /s/container/neutralize_names.py "$P" /tmp/be/old.BinExport "$OUT/neutralize_old.json"
  python3 /s/container/neutralize_names.py "$S" /tmp/be/new.BinExport "$OUT/neutralize_new.json"
  P=/tmp/be/old.BinExport; S=/tmp/be/new.BinExport
fi
python3 /s/container/measure.py "$OUT/meta.json" tool=bindiff variant="$VARIANT" old="$OLD" new="$NEW" -- \
  /opt/bindiff-deb/opt/bindiff/bin/bindiff --config /opt/bindiff-deb/etc/opt/bindiff/bindiff.json \
  --primary "$P" --secondary "$S" --output_dir "$OUT" --output_format bin,log
