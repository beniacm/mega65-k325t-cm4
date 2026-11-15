#!/usr/bin/env bash
# run.sh [OUT] -- m65io against bridge_sim.c (LD_PRELOAD model of rk_bridge v4 + a card consumer):
# new transfers, old transfers (M65IO_OLDXFER=1), and the negative controls (the bridge model without
# one protection: must FAIL).  Card-only mode: sequential runs, random reads, writes into the stream
# ahead of the reader and write-then-read-back; at the end the card file must equal the model.
# Images are made in OUT (default ./out next to this script); never real ones.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/out}"; mkdir -p "$out"; cd "$out"
gcc -O2 -Wall -o m65io "$here/../m65io.c" || exit 1
gcc -O2 -Wall -shared -fPIC -o bridge_sim.so "$here/bridge_sim.c" -ldl -lpthread || exit 1
[ -f card0.img ] || { head -c $((32768*512)) /dev/urandom > card0.img; dd if=/dev/zero of=card0.img bs=512 count=1 conv=notrunc 2>/dev/null; }
rc=0; port=$((46000 + RANDOM % 4000))   # (another run may hold a fixed port)
one() {   # name expect env...
  local name=$1 expect=$2; shift 2; port=$((port+1))
  cp card0.img card_$name.img
  env "$@" BRIDGE_SIM_CARD=card_$name.img BRIDGE_SIM_REPORT=rep_$name.txt \
      LD_PRELOAD=./bridge_sim.so timeout 600 ./m65io -d /dev/spidev-sim -i card_$name.img -e none \
      -p $port -S stats_$name > log_$name.txt 2>&1
  local r; r=$(grep -o "BRIDGE_SIM [A-Z]*" rep_$name.txt 2>/dev/null | awk '{print $2}')
  [ "$r" = "$expect" ] && v=ok || { v=WRONG; rc=1; }
  printf "%-10s expect %-4s got %-4s %s | %s\n" "$name" "$expect" "${r:-none}" "$v" "$(tr '\n' ' ' < rep_$name.txt | head -c 400)"
}
one new      PASS BRIDGE_SIM_SEED=1
one new2     PASS BRIDGE_SIM_SEED=2 BRIDGE_SIM_OPS=30000
one old      PASS BRIDGE_SIM_SEED=4 M65IO_OLDXFER=1
one neg_winv FAIL BRIDGE_SIM_SEED=5 BRIDGE_SIM_BREAK=nowinval
one neg_busy FAIL BRIDGE_SIM_SEED=6 BRIDGE_SIM_BREAK=nobusy
[ $rc = 0 ] && echo "DISKTEST PASS" || echo "DISKTEST FAIL"
exit $rc
