#!/usr/bin/env bash
# Ghidra (headless) over libMC5.so: one full analysis kept as a project (work/re/ghidra/), then the decompiled C of every function in
# work/re/decomp/<addr>.c with our names (tools/re_names.tsv). Image base 0: addresses = libMC5.so offsets = work/re/libMC5.asm.
# Ghidra 11.0.3 (JDK 17) in ../__shared-third-party__/ghidra. Hours on the first run; then only the export:
#   tools/re_ghidra.sh            analyze (if no project yet) + export
#   tools/re_ghidra.sh export     export only (after new names in tools/re_names.tsv)
set -euo pipefail
cd "$(dirname "$0")/.."
SHARED="${SHARED_3P:-$PWD/../__shared-third-party__}"
GH="$SHARED/ghidra"
LIB="$PWD/work/libs6012/lib/arm64-v8a/libMC5.so"
OUT="$PWD/work/re"
export JAVA_HOME="$SHARED/jdk" MAXMEM="${MAXMEM:-24G}"
mkdir -p "$OUT/ghidra"
POST=(-scriptPath "$PWD/tools/ghidra" -postScript ExportDecompiled.java "$OUT/decomp" "$PWD/tools/re_names.tsv")
if [ "${1:-}" = export ] || [ -e "$OUT/ghidra/libMC5.gpr" ]; then
    "$GH/support/analyzeHeadless" "$OUT/ghidra" libMC5 -process libMC5.so -noanalysis "${POST[@]}"
else
    "$GH/support/analyzeHeadless" "$OUT/ghidra" libMC5 -import "$LIB" -loader ElfLoader -loader-imagebase 0 \
        -max-cpu "$(nproc)" "${POST[@]}"
fi
