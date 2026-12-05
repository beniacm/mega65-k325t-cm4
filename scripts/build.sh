#!/usr/bin/env bash
# build.sh — build a MEGA65 bitstream for the QMTech XC7K325T CM4 carrier in ./mega65-core.
#   scripts/build.sh [target]   target: qmtech-k325t-cm4-radxacm3 (Radxa CM3 module) or
#                               qmtech-k325t-cm4 (Luckfox Core3566, the default)
#   -> mega65-core/bin/<target>.bit (+ the timing summary)
# Host quirks handled here:
#   * linuxbrew's pkg-config shadows the system one and cannot see libpng.pc
#   * exomizer comes from Homebrew (brew install exomizer)
#   * Vivado 2025.2.1 at ~/Xilinx (the repo's vivado_wrapper honours VIVADODIR)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${1:-qmtech-k325t-cm4}"
case "$TARGET" in qmtech-k325t-cm4|qmtech-k325t-cm4-radxacm3) ;; *) echo "unknown target $TARGET"; exit 1;; esac
export PKG_CONFIG_PATH=/usr/lib/x86_64-linux-gnu/pkgconfig:/usr/share/pkgconfig
export VIVADODIR="${VIVADODIR:-$HOME/Xilinx/2025.2.1/Vivado}"
command -v exomizer >/dev/null || { echo "exomizer missing: brew install exomizer"; exit 1; }
mkdir -p "$ROOT/logs"
cd "$ROOT/mega65-core"
make "bin/$TARGET.bit" 2>&1 | tee "$ROOT/logs/build_$TARGET.log"
ls -l "bin/$TARGET.bit"
grep -E "WNS|TNS|Timing constraints are" "$TARGET.timing.txt" 2>/dev/null | head -5 || true
