#!/usr/bin/env bash
# run_sd_pmod.sh -- GHDL: the MEGA65's two SD buses on the K325T (tb_sd_pmod.vhdl): bus 0 = sd_emu,
# bus 1 = k325t_sd_pmod + an SPI SD card model.  Expects "TB_SD_PMOD_PASS" for the default delays
# and a FAILURE for the control run (card output delay near one SCLK period).
#   sim/run_sd_pmod.sh [core-vhdl-dir]      (default ../mega65-core/src/vhdl)
set -uo pipefail
cd "$(dirname "$0")"
V=${1:-../mega65-core/src/vhdl}
W=sdpmodwork; mkdir -p $W
sed -E 's/(variable byteCnt_v *: *)natural range 0 to ([A-Za-z_0-9]+)/\1integer range -2 to \2/' \
  $V/sdcard.vhdl > $W/sdcard_simcopy.vhdl
G="ghdl -a --std=08 -frelaxed --workdir=$W"
$G $W/sdcard_simcopy.vhdl $V/sd_emu.vhdl $V/k325t_sd_pmod.vhdl tb_sd_pmod.vhdl || exit 1
ghdl -e --std=08 -frelaxed --workdir=$W tb_sd_pmod || exit 1
run() { ghdl -r --std=08 -frelaxed --workdir=$W tb_sd_pmod "$@" --stop-time=500ms 2>&1 | sed 's/.*(report note): //;s/.*(assertion failure): /FAIL: /'; }
echo "== default delays (6 + 14 + 6 ns)"
run
echo "== slow card / long cable (6 + 30 + 6 ns)"
run -gTODLY_PS=30000 | tail -2
echo "== CONTROL, must FAIL: card output delay 45 ns (6 + 45 + 6 > one SCLK period)"
run -gTODLY_PS=45000 | grep -E "FAIL|PASS|error" | head -3
echo "== CONTROL, must FAIL: the old parallel wiring (card on the emulator's bus)"
run -gOLD_PARALLEL=true | grep -E "FAIL|PASS" | head -3
