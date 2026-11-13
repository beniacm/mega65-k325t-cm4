#!/usr/bin/env bash
# vixen_run.sh -- start VIXEN-32 (the K325T port, vixen32-k325t) on the RADXA rig: JTAG load (RAM
# only, nothing written to the flash), then the bootstrap loads /VIXEN-32/BOOT.BIN from the card
# image and EhBASIC comes up.  m65d recognises the core by itself (bridge core id 4: MEGA65 key
# map, Amiga mouse on port 1, first pad on port 2) within ~0.25 s.
#   scripts/vixen_run.sh [b5|b4|b6|b7|bitstream]
# b5 (default): build 5 = v0.76 + parity batch 1 (reset returns to BASIC, TEMP, blitter queue, ...);
# b4: build 4 = the M2 reference, exactly v0.76.  b6 = + parity batch 2 (Trapdoor, Zorro, ICACHE,
# one-burst stores), b7 = + batch 3 (Z buffer, perspective spans, fast Z fills, triangles).  Both under ext/vixen32/logs/buildN/.
# The bitstream is for the Radxa CM3 module only: the script uses that rig's JTAG cable and refuses
# any other target.  Back to the MEGA65 core: Ctrl+Alt+F1 on the USB keyboard, or
#   M65_HOST=192.168.1.215 scripts/m65ctl.py core mega65     (warm boot into flash slot 0)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
case "${1:-}" in
  ""|b5) BIT="$HOME/projects/mega65/ext/vixen32/logs/build5/vixen32_k325t_cm4_radxacm3.bit" ;;  # default
  b4)    BIT="$HOME/projects/mega65/ext/vixen32/logs/build4/vixen32_k325t_cm4_radxacm3.bit" ;;  # v0.76 exact
  b6)    BIT="$HOME/projects/mega65/ext/vixen32/logs/build6/vixen32_k325t_cm4_radxacm3.bit" ;;  # + batch 2
  b7)    BIT="$HOME/projects/mega65/ext/vixen32/logs/build7/vixen32_k325t_cm4_radxacm3.bit" ;;  # + batch 3
  *)     BIT="$(realpath "$1")" ;;
esac
export M65_JTAG="${M65_JTAG:-80802026a94901}"   # Radxa rig's Xilinx cable
export M65_HOST="${M65_HOST:-192.168.1.215}"    # Radxa CM3 module
[ -f "$BIT" ] || { echo "bitstream not found: $BIT" >&2; exit 1; }
out=$("$ROOT/scripts/jtag/run_vivado.sh" program_bit.tcl "$BIT" 2>&1)
echo "$out" | grep -E "^JTAG_TARGET=|^PROGRAMMED=|^ERROR" || true
echo "$out" | grep -q "^JTAG_TARGET=.*80802026a94901" || { echo "not the Radxa rig's cable: stop" >&2; exit 1; }
echo "$out" | grep -q "PROGRAM_BIT_DONE" || { echo "JTAG load failed" >&2; exit 1; }
for i in 1 2 3 4 5 6 7 8 9 10; do
  sleep 1
  c=$(python3 "$ROOT/scripts/m65ctl.py" core 2>/dev/null || true)
  case "$c" in *vixen32*) echo "m65d: $c"; break;; esac
done
echo "VIXEN-32 started: HELP (PrtSc) = menu; BOOT.BIN -> EhBASIC 'Ready' after a few seconds (border colours = boot stages)"
