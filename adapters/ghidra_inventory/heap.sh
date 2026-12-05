#!/bin/bash
# Set Ghidra's headless Java heap, then run one of the other container scripts unchanged.
# analyzeHeadless hard-codes MAXMEM=2G and ignores the environment, so every OpenTTD run had a 2 GB heap.
# Added 2026-12-01 for binaries of Godot's size; the container is --rm, so the edit dies with it.
# Usage: heap.sh <GB> <script> [args...]
set -euo pipefail
G="$1"; shift
sed -i "s/^MAXMEM=2G$/MAXMEM=${G}G/" /ghidra/support/analyzeHeadless
grep -q "^MAXMEM=${G}G$" /ghidra/support/analyzeHeadless
echo "[heap.sh] analyzeHeadless MAXMEM=${G}G"
exec bash "$@"
