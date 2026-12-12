#!/bin/bash
# setup_rockchip.sh -- install or check the bridge deployment on the Linux module in the K325T
# carrier's CM4 socket (Radxa CM3 or Luckfox Core3566).  Runs on the PC; talks to the module as root
# over SSH (key login).
#
#   rockchip/deploy/setup_rockchip.sh check   [root@HOST]   read-only: compare the module with the repo
#   rockchip/deploy/setup_rockchip.sh install [root@HOST]   copy, build, install, enable; safe to re-run
#   rockchip/deploy/setup_rockchip.sh stage   DIR [radxa-cm3|luckfox]
#           no SSH: write the files install puts on a module into DIR (DIR/root/m65, DIR/etc/..., ...),
#           for comparisons; nothing is built, enabled or removed
#
# Host: the argument, else root@$M65_HOST; one of them is required.
# install never writes card images, ROM files, NVRAM files or bitstreams, and never replaces
# $DEST/m65d.env: a module without one gets rockchip/m65d.env.example as m65d.env.  In m65d.env it
# changes only the lines asked for:
#   M65_PLUG_HOST=<host:port> install   the PC running scripts/plugd.py (safe power-off); empty: removed
#   M65IO_HZ=<Hz> install               the bridge's requested SPI rate; empty: removed
#   M65_HDMI=own|fpga install            where the module's picture goes (always written, see below)
# Radxa CM3 options: M65_BT656=bt656-576i50 (interlaced picture overlay), M65_SPI_RSD=<ns> (SPI3 receive
# sample delay: 5 for M65IO_HZ=50000000), M65_HDD=1 (Amiga hard disk SPI + m65hdd.service).
# The module's picture (README "HDMI outputs"): M65_HDMI=own = the Radxa's own HDMI port shows Linux,
# nothing goes to the FPGA (the BT.656 overlay is off); M65_HDMI=fpga = the picture goes to the FPGA
# (BT.656 overlay; the Luckfox's BT1120 boot image), the carrier's HDMI output can show it.  install
# takes M65_HDMI from its command line, else from the module's m65d.env, else the board's default
# (Radxa own, Luckfox fpga; the Luckfox has no HDMI port: own is refused), applies it to the boot
# configuration (extlinux.conf is regenerated with u-boot-update after a dated copy
# extlinux.conf.<YYYYmmdd-HHMMSS>) and writes it into m65d.env; check verifies the booted state.
# Reboot after a change.
# The module is detected from /proc/device-tree/model:
#  - Radxa CM3 (Debian 12): Radxa's SPI3 overlay and the BT.656 picture overlay (rockchip/cm3/, compiled
#    with dtc on the PC) in /boot/dtbo (M65_HDMI=own: kept as <name>.dtbo.disabled, not loaded); missing
#    packages via apt (python3-spidev, python3-dev, gcc, kbd,
#    mtools, dosfstools); NetworkManager state and /tmp in RAM;
#    image services a headless module does not need are disabled; heartbeat LEDs off.
#  - Luckfox Core3566 (Debian 10): SPI3 via /boot/config.txt.  Its boot partition (BT1120 DTB) is not
#    written here: rockchip/boot_dtb/README.md.
# JTAG cores (README "Cores loaded over JTAG from the module"): m65jtag.py and m65cores.py come with the
# files; the cable firmware is Xilinx's and never in this repository: M65_JTAG_FW=<xusb_xp2.hex from a
# Vivado installation, data/xicom/> install copies it to $DEST/jtag/xusb_xp2.hex.  No package and no udev
# rule is needed (m65d runs as root; libusb-1.0 is part of the image).  A Digilent (FTDI) cable instead
# needs the openfpgaloader package (apt install openfpgaloader; not installed by this script).  check
# reports the firmware, the cables, openFPGALoader, the back end and cores.conf as info lines: a module
# without a cable still "matches the repo".
# Logs and stats are in RAM (/run/m65, /run/m65io.stats), the journal is volatile.  install restarts
# nothing: reboot afterwards (or sh /root/m65/m65d_restart.sh).
set -u
MODE=${1:-check}
HOST=${2:-${M65_HOST:+root@$M65_HOST}}
case "$MODE" in check|install) [ -n "$HOST" ] || { echo "$MODE: name the module: $0 $MODE root@<module> (or M65_HOST=<module>)"; exit 1; };; esac
TZ=${M65_TZ:-Europe/Bratislava}                    # the MEGA65's RTC is set in local time
HERE=$(cd "$(dirname "$0")/.." && pwd)            # .../rockchip
DEST=/root/m65
# files deployed to /root/m65 (everything the service and the PC-side tools call)
FILES="m65d_restart.sh m65d_stop.sh m65_bootreset.py m65io.c m65d.py m65input.py m65kbdmap.py m65flash.py
       m65jtag.py m65cores.py cores.conf.example
       m65x16.py m65x16card.py x16/x16part.py
       m65zxn.py zxnkeys.py m65zxncard.py m65esp.py m65zxnlib.py m65zxncat.py
       uinput_test.py input_bench.py input_selftest.py linktest.py usbtest.sh
       m65run lxshell/lxcore/__init__.py
       lxshell/lxcore/bus.py lxshell/lxcore/display.py lxshell/lxcore/keys.py lxshell/lxcore/menu.py
       lxshell/lxcore/browser.py lxshell/lxcore/pages.py lxshell/lxcore/settings.py
       lxshell/lxcore/runner.py lxshell/lxcore/fatimg.py lxshell/lxamiga/__init__.py
       lxshell/lxamiga/m2m.py lxshell/lxamiga/shell.py lxshell/lxamiga/machine.py m65d.env.example"
UNITS="m65d.service m65io.service m65-bootreset.service"
# the Amiga shell's screen presets: the AExp project's two ready-made aexp_screen.cfg files, taken from
# the core repo (like hddsrv's sources); used when the Amiga directory holds no aexp_screen.cfg, chosen
# by the menu's HDMI mode (16:9 / 4:3; 5:4 takes 4:3)
AEXP_SRC=${M65_AEXP:-$HOME/projects/mega65/aexp-lx}
PRESETS="aexp_screen.cfg_4_3 aexp_screen.cfg_16_9"
PRESET_DIR=$DEST/lxshell/lxamiga/presets
# the Amiga shell's menu data files, one per menu id (rockchip/lxshell/menus/aexp_<id>.menu = the .menu
# that menu_gen.py writes next to each bitstream; m65d picks the one whose CRC-32 is the FPGA's menu id):
# every one the harness carries is installed to $MENU_DIR, so each Amiga bitstream the harness supports
# finds its menu (E6132EE0 = the Linux-menu builds lx1.., AA719CD5 = + "Fast 68020"); other files there
# (copied by hand) are kept
MENU_DIR=$DEST/menus
MENUS=$(cd "$HERE/lxshell/menus" && ls *.menu)
ENABLE="m65d.service m65-bootreset.service"   # m65io.service comes with m65d (Wants)
# removed from the deployment (install takes them off the board)
GONE_UNITS="m65term.service"
GONE_FILES="m65term.py rk_pins.py /run/m65term.sock /run/m65term.saved"
# MEGA65 assembler IDE (vim + ca65): repo path under rockchip/ -> installed path
IDE="ide/vim/syntax/ca65.vim:/usr/share/vim/vimfiles/syntax/ca65.vim
     ide/vim/ftdetect/ca65.vim:/usr/share/vim/vimfiles/ftdetect/ca65.vim
     ide/vim/ftplugin/ca65.vim:/usr/share/vim/vimfiles/ftplugin/ca65.vim
     ide/vim/ftplugin/c/m65.vim:/usr/share/vim/vimfiles/ftplugin/c/m65.vim
     ide/vim/plugin/m65.vim:/usr/share/vim/vimfiles/plugin/m65.vim
     ide/vimrc.local:/etc/vim/vimrc.local
     ide/45gs02.txt:/usr/local/share/m65ide/45gs02.txt
     ide/mega65_regs.inc:/usr/local/share/m65ide/asminc/mega65_regs.inc
     ide/m65doc:/usr/local/bin/m65doc
     ide/m65new:/usr/local/bin/m65new
     ide/sysctl-console.conf:/etc/sysctl.d/90-m65-console.conf
     ide/ssh-runtime-preserve.conf:/etc/systemd/system/ssh@.service.d/m65-preserve.conf
     m65-safe.shutdown:/lib/systemd/system-shutdown/m65-safe.shutdown
     journald-m65.conf:/etc/systemd/journald.conf.d/m65-volatile.conf
     tmpfiles-m65.conf:/etc/tmpfiles.d/m65-run.conf
     timesyncd-m65.conf:/etc/systemd/timesyncd.conf.d/m65.conf"
# sha256 of the deployed boot image (rockchip/boot_dtb/boot_sd.img.xz unpacked, 24863744 bytes: BT1120
# 720x576@50 for linux_fb), of its 720p60 predecessor (boot_sd_720p.img.xz) and
# of the factory p3 dump (rockchip/boot_dtb/p3_boot_backup.img.xz)
BOOT_LEN=24863744
BOOT_SHA=35f646ee0b55285fe7d680d5a9623155fedf086a833ee4f3e85a3a27aacc8930
BOOT720_SHA=a34f418cacd9a595b6f1876c0fe43b235d6f210ff1268d1c3aace4c96db766b7
FACTORY_SHA=bc8d2529492bab7dbf18632f6b1653acfbcc5e8632fb3da702e6c17fb9ea9531
# Radxa CM3: SPI3 M0 CS0 overlay (pads GPIO4_A6 CS, B0 MISO, B2 MOSI, B3 CLK = BCM8..11)
RADXA_SPI_OVL=rk3568-spi3-m0-cs0-spidev
RADXA_SPI_PINS="134 136 138 139"
# Radxa CM3, SPI3 receive sample delay (explicit, Radxa only): M65_SPI_RSD=<ns> install builds Radxa's own
# SPI3 overlay (rockchip/cm3/$RADXA_SPI_OVL.dts) with rx-sample-delay-ns = <ns> and installs it only if it
# differs from the board's (the board's file is kept once as $DEST/backup/$RADXA_SPI_OVL.dtbo.orig);
# M65_SPI_RSD= (empty) puts Radxa's original back; unset = the file is left as it is.  49.5 MHz on the
# link (M65IO_HZ=50000000) needs 5 on the Radxa rig (2026-11-13: without it every STATUS read failed).
# check names the installed variant and reports a mismatch with M65_SPI_RSD, or a rate above 33 MHz
# without a sample delay.  The kernel reads it at boot: reboot after a change.
RSD_SET=${M65_SPI_RSD+set}
RSD=${M65_SPI_RSD-}
# Radxa CM3, AExp A1200 hard disk (opt-in: M65_HDD=1 install): the second SPI, spi0-m0 CS0 (pads GPIO0_B5
# CLK, B6 MOSI, C5 MISO, C6 CS = BCM3, 2, 6, 13) for hddsrv; the attention line BCM7 = GPIO4_C5 is a plain
# GPIO (gpiochip4 line 21).  Revert: mv the .dtbo back to .dtbo.disabled, u-boot-update, reboot.
RADXA_HDD_OVL=rk3568-spi0-m0-cs0-spidev
# pads that carry the Linux picture to the FPGA (BT.656: GPIO4_B4 clock, GPIO3_C6..D5 data): no
# other function may own them (only the video encoder, once the BT.656 overlay is in)
RADXA_VIDEO_PINS="140 118 119 120 121 122 123 124 125"
# Radxa CM3: the BT.656 overlay (rockchip/cm3/<name>.dts) and its byte clock (VOP dclk = 2x pixel clock)
RADXA_VIDEO_OVL=${M65_BT656:-bt656-576p50}
case "$RADXA_VIDEO_OVL" in bt656-576i50) RADXA_DCLK=27000000;; *) RADXA_DCLK=54000000;; esac
# where the module's picture goes: own | fpga (unset: the module's m65d.env, else the board default)
HDMI_SET=${M65_HDMI:+set}
HDMI_ARG=${M65_HDMI:-}
case "$HDMI_ARG" in ""|own|fpga) ;; *) echo "M65_HDMI=own|fpga"; exit 1;; esac
# Ctrl+Alt+End power-off through plugd on the PC with the smart plug (optional): M65_PLUG_HOST=<host:port>
# install writes it into m65d.env, M65_PLUG_HOST= (empty) removes it; unset = left as it is
PLUG_SET=${M65_PLUG_HOST+set}
PLUG_HOST=${M65_PLUG_HOST-}
# Radxa CM3: heartbeat LEDs off (systemd-tmpfiles)
RADXA_LEDS=tmpfiles-m65-leds.conf
# the bridge's SPI rate for m65io (m65d follows it): M65IO_HZ=<Hz> install writes it into m65d.env,
# M65IO_HZ= (empty) removes it (default 40000000 = 33 MHz on the wire); unset = left as it is
IO_HZ_SET=${M65IO_HZ+set}
IO_HZ=${M65IO_HZ-}
# Radxa CM3: NetworkManager state in RAM (unit, script -> installed path)
RADXA_NMRAM_UNIT=m65-nm-ram.service
RADXA_NMRAM_SH=/usr/local/sbin/m65-nm-ram
# Radxa CM3: /tmp in RAM
RADXA_TMP_UNIT=tmp-m65.mount
# Radxa CM3: units of the (KDE) image that a headless bridge box does not need -- install disables
# them, check warns.  Daily apt/man-db jobs rewrite tens of MB on the eMMC (apt by hand still works);
# radxa-adbd restart-loops every 5 s while the OTG port is in host mode (adb never worked on this
# carrier: no VBUS sense).  Kept: ssh, NetworkManager, timesyncd, haveged, irqbalance, zramswap.
RADXA_OFF="cups.service cups.socket cups.path samba-ad-dc.service avahi-daemon.service avahi-daemon.socket
  rkaiq_3A.service rknpu2.service rockchip-chromium-x11-utils.service accounts-daemon.service
  udisks2.service upower.service rtkit-daemon.service fwupd-refresh.timer radxa-adbd@fcc00000.usb.service
  radxa-adbd@fcc00000.dwc3.service apt-daily.timer apt-daily-upgrade.timer man-db.timer
  bluetooth.service wpa_supplicant.service"

# the board's sshd resets connections now and then: retry, but only when ssh itself failed (exit 255);
# a failing remote command is reported once.  rshf FILE CMD: the same with FILE as stdin on every try
rsh() { local i rc; for i in 1 2 3 4 5; do timeout 300 ssh -o BatchMode=yes -o ConnectTimeout=5 "$HOST" "$@"; rc=$?
        [ $rc = 0 ] && return 0; [ $rc = 255 ] || return $rc; sleep 2; done; return 1; }
rshf() { local f=$1 i rc; shift; for i in 1 2 3 4 5; do timeout 300 ssh -o BatchMode=yes -o ConnectTimeout=5 "$HOST" "$@" < "$f"; rc=$?
        [ $rc = 0 ] && return 0; [ $rc = 255 ] || return $rc; sleep 2; done; return 1; }

md5l() { md5sum "$1" | cut -d' ' -f1; }

# the repo's overlay source compiled on the PC (same dtc for install and check) -> $DTBO_TMP/<name>.dtbo
dtbo_build() {
  DTBO_TMP=$(mktemp -d); trap 'rm -rf "$DTBO_TMP"' EXIT
  dtc -@ -q -I dts -O dtb -o "$DTBO_TMP/$RADXA_VIDEO_OVL.dtbo" "$HERE/cm3/$RADXA_VIDEO_OVL.dts" \
    || { echo "dtc failed on $HERE/cm3/$RADXA_VIDEO_OVL.dts (apt install device-tree-compiler)"; exit 2; }
  spi3_build "" "$DTBO_TMP/spi3-orig.dtbo"
}

# Radxa's SPI3 overlay with rx-sample-delay-ns = $1 (empty: none, = Radxa's original) -> $2
spi3_build() {
  if [ -n "$1" ]; then
    sed "/max-freq = /a\\			rx-sample-delay-ns = <$1>;" "$HERE/cm3/$RADXA_SPI_OVL.dts"
  else cat "$HERE/cm3/$RADXA_SPI_OVL.dts"; fi | dtc -@ -q -I dts -O dtb -o "$2" - \
    || { echo "dtc failed on $HERE/cm3/$RADXA_SPI_OVL.dts"; exit 2; }
}

# the sample delay of an installed SPI3 overlay (base64 of the .dtbo): "none", <ns>, or "unknown"
# (not Radxa's overlay with at most that one property added)
spi3_variant() {
  local f="$DTBO_TMP/spi3-board.dtbo" ns
  echo "$1" | base64 -d > "$f" 2>/dev/null || { echo unknown; return; }
  cmp -s "$f" "$DTBO_TMP/spi3-orig.dtbo" && { echo none; return; }
  ns=$(dtc -q -I dtb -O dts "$f" 2>/dev/null | sed -n 's/.*rx-sample-delay-ns = <0x\([0-9a-f]*\)>;.*/\1/p')
  [ -n "$ns" ] || { echo unknown; return; }
  ns=$((16#$ns))
  spi3_build "$ns" "$DTBO_TMP/spi3-ns.dtbo"
  cmp -s "$f" "$DTBO_TMP/spi3-ns.dtbo" && echo "$ns" || echo unknown
}

# the picture mode for board $1 and the module's m65d.env setting $2: M65_HDMI given > m65d.env > default
hdmi_want() {
  local m=${HDMI_ARG:-$2}
  [ -n "$m" ] || { [ "$1" = radxa-cm3 ] && m=own || m=fpga; }
  echo "$m"
}

# luckfox | radxa-cm3 (anything that is not a Radxa CM3 keeps the Luckfox behaviour)
board() {
  local m; m=$(rsh "tr -d '\\000' < /proc/device-tree/model") || { echo "cannot reach $HOST" >&2; exit 2; }
  case "$m" in *"Radxa CM3"*) echo radxa-cm3;; *) echo luckfox;; esac
}

check() {
  local bad=0 out f B; B=$(board); echo "board $B"
  out=$(rsh "cd $DEST 2>/dev/null; md5sum $(echo $FILES) 2>/dev/null; echo NOTROOT \$(find $(echo $FILES) ! -user root 2>/dev/null | wc -l); echo CFG \$(cat /boot/config.txt 2>/dev/null | md5sum | cut -d' ' -f1);
    for u in $UNITS; do echo UNIT \$u \$(md5sum 2>/dev/null < /etc/systemd/system/\$u | cut -d' ' -f1) \$(stat -c %a /etc/systemd/system/\$u 2>/dev/null) \$(systemctl is-enabled \$u 2>/dev/null) \$(systemctl is-active \$u 2>/dev/null); done;
    echo GOV \$(cat /sys/devices/system/cpu/cpufreq/policy0/scaling_governor);
    if [ -e /dev/block/by-name/boot ]; then echo BOOT \$(head -c $BOOT_LEN /dev/block/by-name/boot | sha256sum | cut -d' ' -f1);
    echo FACT \$(sha256sum < /dev/block/by-name/boot | cut -d' ' -f1); fi;
    echo OVL \$(grep -m1 fdtoverlays /boot/extlinux/extlinux.conf 2>/dev/null);
    echo SPI3OVL \$(base64 -w0 /boot/dtbo/$RADXA_SPI_OVL.dtbo 2>/dev/null);
    for f in /boot/dtbo/bt656*.dtbo; do [ -e \$f ] && echo DTBO \$(md5sum < \$f | cut -d' ' -f1) \$f; done;
    for f in /boot/dtbo/bt656*.dtbo.disabled; do [ -e \$f ] && echo DTBOD \$(md5sum < \$f | cut -d' ' -f1) \$f; done;
    echo DPI \$(cat /sys/class/drm/card*-DPI-1/status 2>/dev/null);
    echo HDMIC \$(ls -d /sys/class/drm/card*-HDMI-A-* 2>/dev/null | wc -l) \$(cat /sys/class/drm/card*-HDMI-A-*/status 2>/dev/null | head -1);
    echo FB0 \$(cat /sys/class/graphics/fb0/virtual_size 2>/dev/null);
    echo EHDMI \$(grep '^M65_HDMI=' $DEST/m65d.env 2>/dev/null | tail -1 | cut -d= -f2);
    echo VP \$(grep -A4 'Video Port2' /sys/kernel/debug/dri/0/summary 2>/dev/null | grep -o -e ACTIVE -e 'bus_format\[[0-9a-f]*\]' -e 'Display mode: [0-9a-z]*' | tr ' ' _);
    echo DCLK \$(awk '\$1==\"dclk_vop2\" {print \$5}' /sys/kernel/debug/clk/clk_summary 2>/dev/null);
    echo ENV \$(grep -m1 '^M65_PLUG_HOST=' $DEST/m65d.env 2>/dev/null);
    echo IOHZ \$(grep -m1 '^M65IO_HZ=' $DEST/m65d.env 2>/dev/null) \$(tr ' ' '\\n' < /run/m65io.stats 2>/dev/null | grep '^spi_hz=');
    echo HDD \$(systemctl is-enabled m65hdd 2>/dev/null || echo not-installed) \$(systemctl is-active m65hdd 2>/dev/null) image \$(ls -s --block-size=M $DEST/hdd/aexp.hdf 2>/dev/null || echo none);
    echo LOADKEYS \$(command -v loadkeys);
    for u in $(echo $RADXA_OFF); do [ \"\$(systemctl is-enabled \$u 2>/dev/null)\" = enabled ] && echo ON \$u; done;
    for p in $RADXA_SPI_PINS $RADXA_VIDEO_PINS; do echo PIN \$(grep \"^pin \$p \" /sys/kernel/debug/pinctrl/pinctrl-rockchip-pinctrl/pinmux-pins 2>/dev/null); done;
    echo STATS \$(readlink $DEST/m65io.stats);
    echo LOGS \$(readlink $DEST/m65io.log) \$(readlink $DEST/m65d.log) \$(ls $DEST/*.log.1 2>/dev/null);
    echo PJOURNAL \$(find /var/log/journal -type f 2>/dev/null | wc -l) \$(journalctl --header 2>/dev/null | grep -c 'File path: /var/log');
    echo DEFTGT \$(systemctl get-default);
    echo SPIDEV \$(ls /dev/spidev3.0 2>/dev/null) \$(python3 -c 'import spidev; print(\"py-ok\")' 2>/dev/null);
    echo GCC \$(command -v gcc);
    echo MTOOLS \$(command -v mcopy);
    echo MKFSFAT \$(command -v mkfs.fat);
    echo PYTHON \$(python3 -c 'import sys; print(\"%d.%d\" % sys.version_info[:2])' 2>/dev/null);
    echo LEDS \$(md5sum 2>/dev/null < /etc/tmpfiles.d/m65-leds.conf | cut -d' ' -f1);
    echo MHUNIT \$(md5sum 2>/dev/null < /etc/systemd/system/m65hdd.service | cut -d' ' -f1);
    echo EFILE \$([ -f $DEST/m65d.env ] && echo present);
    set -a; [ -f $DEST/m65d.env ] && . $DEST/m65d.env; set +a;
    echo EKEYS slot1=\${M65_SLOT1:-c64} card=\${M65_CARD:-image} x16part=\${M65_X16_PART:-none};
    echo CARDDEV \$([ -n \"\${M65_CARD:-}\" ] && [ -b \"\${M65_CARD:-}\" ] && echo present);
    echo X16ROM \$(stat -c %s \"\${M65_X16_ROM:-$DEST/x16/rom.bin}\" 2>/dev/null);
    echo X16PTYPE \$([ -n \"\${M65_X16_PART:-}\" ] && [ -b \"\${M65_CARD:-}\" ] && python3 -c 'import sys; m = open(sys.argv[1], \"rb\").read(512); n = int(sys.argv[2]); print(\"%02x\" % m[446 + 16 * (n - 1) + 4] if m[510:] == bytes((0x55, 0xAA)) else \"nombr\")' \"\$M65_CARD\" \"\$M65_X16_PART\" 2>/dev/null);
    echo KICK \$(stat -L -c %s \"\${M65_AMIGA_DIR:-$DEST/amiga}/kick.rom\" 2>/dev/null);
    echo RUNCORE \$(python3 -c 'import socket; s = socket.create_connection((\"127.0.0.1\", 4511), 3); s.sendall(b\"core\\n\"); print(s.recv(200).decode().strip())' 2>/dev/null | tr ' ' _);
    for f in $(for e in $IDE; do printf '%s ' ${e#*:}; done); do echo IDE \$(md5sum 2>/dev/null < \$f | cut -d' ' -f1) \$f; done;
    echo CA65 \$(ca65 --version 2>&1 | head -1);
    echo LLVMMOS \$(/opt/llvm-mos/bin/clang --version 2>/dev/null | head -1);
    echo TZ \$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone);
    echo CAD \$(systemctl is-enabled ctrl-alt-del.target 2>/dev/null);
    echo NMRAM \$(md5sum 2>/dev/null < /etc/systemd/system/$RADXA_NMRAM_UNIT | cut -d' ' -f1) \$(md5sum 2>/dev/null < $RADXA_NMRAM_SH | cut -d' ' -f1) \$(systemctl is-enabled $RADXA_NMRAM_UNIT 2>/dev/null) \$(systemctl is-active $RADXA_NMRAM_UNIT 2>/dev/null) \$(findmnt -n -o FSTYPE /var/lib/NetworkManager) \$(cmp -s /var/lib/NetworkManager/secret_key /var/lib/m65-nm/secret_key && echo key-same);
    echo TMPFS \$(md5sum 2>/dev/null < /etc/systemd/system/tmp.mount | cut -d' ' -f1) \$(systemctl is-enabled tmp.mount 2>/dev/null) \$(findmnt -n -o FSTYPE /tmp);
    for f in $PRESETS; do echo PRESET \$(md5sum 2>/dev/null < $PRESET_DIR/\$f | cut -d' ' -f1) \$f; done;
    for f in $(echo $MENUS); do echo MENU \$(md5sum 2>/dev/null < $MENU_DIR/\$f | cut -d' ' -f1) \$f; done;
    echo JTAGFW \$(md5sum 2>/dev/null < $DEST/jtag/xusb_xp2.hex | cut -d' ' -f1);
    echo JTAGCABLE \$(cat /sys/bus/usb/devices/*/idVendor 2>/dev/null | grep -c '^03fd\$');
    echo JTAGFTDI \$(cat /sys/bus/usb/devices/*/idVendor 2>/dev/null | grep -c '^0403\$');
    echo OFL \$(command -v openFPGALoader) \$(openFPGALoader -V 2>/dev/null | head -1 | tr ' ' _);
    echo JTAGBE \$(cd $DEST && python3 -B -c 'import m65jtag; print(m65jtag.find_backend()[0])' 2>/dev/null);
    echo LIBUSB \$(ls /usr/lib/*/libusb-1.0.so.0 2>/dev/null | head -1);
    echo CORES \$(cd $DEST && python3 -c 'import m65cores; r = m65cores.Registry(); c = r.refresh(); print(\"%d_jtag_cores,%d_problems\" % (len([k for k in c if k.jtag]), len(r.problems)))' 2>/dev/null);
    echo CARD \$(stat -c %s $DEST/card.img 2>/dev/null)") || { echo "cannot reach $HOST"; exit 2; }
  for f in $FILES; do
    if echo "$out" | grep -q "^$(md5l "$HERE/$f")  $f\$"; then echo "ok    $DEST/$f"; else echo "DIFF  $DEST/$f"; bad=1; fi
  done
  [ "$(echo "$out" | awk '$1=="NOTROOT" {print $2}')" = 0 ] && echo "ok    $DEST files owned by root" \
    || { echo "DIFF  $DEST: files not owned by root (install)"; bad=1; }
  for f in $PRESETS; do
    local pm; pm=$(echo "$out" | awk -v f=$f '$1=="PRESET" && $3==f {print $2}')
    if [ ! -f "$AEXP_SRC/$f" ]; then echo "info  $PRESET_DIR/$f ${pm:+present}${pm:-missing} (no $AEXP_SRC/$f to compare: M65_AEXP=<core repo>)"
    elif [ "$pm" = "$(md5l "$AEXP_SRC/$f")" ]; then echo "ok    $PRESET_DIR/$f"
    else echo "DIFF  $PRESET_DIR/$f (want $AEXP_SRC/$f)"; bad=1; fi
  done
  for f in $MENUS; do
    if [ "$(echo "$out" | awk -v f=$f '$1=="MENU" && $3==f {print $2}')" = "$(md5l "$HERE/lxshell/menus/$f")" ]; then
      echo "ok    $MENU_DIR/$f"; else echo "DIFF  $MENU_DIR/$f"; bad=1; fi
  done
  if [ $B = luckfox ]; then
  [ "$(echo "$out" | awk '/^CFG/{print $2}')" = "$(md5l "$HERE/deploy/config.txt")" ] \
    && echo "ok    /boot/config.txt" || { echo "DIFF  /boot/config.txt"; bad=1; }
  fi
  local u
  for u in $UNITS; do
    set -- $(echo "$out" | awk -v u=$u '$1=="UNIT" && $2==u {print $3, $4, $5, $6}')
    [ "${1:-}" = "$(md5l "$HERE/$u")" ] && echo "ok    $u (mode ${2:-?}, ${3:-?}, ${4:-?})" \
      || { echo "DIFF  $u content"; bad=1; }
    [ "${2:-}" = 644 ] || echo "WARN  $u mode ${2:-missing} (want 644)"
    case " $ENABLE " in *" $u "*) [ "${3:-}" = enabled ] || { echo "DIFF  $u not enabled"; bad=1; };; esac
  done
  [ "$(echo "$out" | awk '/^GOV/{print $2}')" = performance ] && echo "ok    cpufreq governor performance" \
    || echo "WARN  cpufreq governor $(echo "$out" | awk '/^GOV/{print $2}') (m65d.service sets performance)"
  if [ $B = luckfox ]; then
  case "$(echo "$out" | awk '/^EHDMI/{print $2}')" in own) echo "DIFF  m65d.env M65_HDMI=own: the Luckfox has no HDMI port (fpga)"; bad=1;;
    fpga) echo "ok    $DEST/m65d.env M65_HDMI=fpga";; *) echo "DIFF  $DEST/m65d.env has no M65_HDMI (install writes fpga)"; bad=1;; esac
  case "$(echo "$out" | awk '/^BOOT/{print $2}')" in
    $BOOT_SHA) echo "ok    boot partition = boot_sd.img (BT1120 576p50 + sdmmc2 DTB)";;
    $BOOT720_SHA) echo "WARN  boot partition = boot_sd_720p.img (Linux picture cropped to its top-left 720x576)";;
    *) if [ "$(echo "$out" | awk '/^FACT/{print $2}')" = "$FACTORY_SHA" ]; then
         echo "WARN  boot partition = factory image (untested with this deployment, see README)"
       else echo "DIFF  boot partition: unknown image"; bad=1; fi;;
  esac
  else
    local ovl p own; ovl=$(echo "$out" | sed -n 's/^OVL *//p')
    case "$ovl" in *"/$RADXA_SPI_OVL.dtbo"*) echo "ok    overlay $RADXA_SPI_OVL in extlinux.conf";;
      *) echo "DIFF  overlay $RADXA_SPI_OVL not in extlinux.conf ($ovl)"; bad=1;; esac
    case "$ovl" in *"/$RADXA_HDD_OVL.dtbo"*) echo "ok    overlay $RADXA_HDD_OVL in extlinux.conf (AExp hard disk SPI, opt-in)";;
      *) echo "ok    overlay $RADXA_HDD_OVL off (AExp hard disk SPI; M65_HDD=1 install enables it)";; esac
    echo "info  m65hdd.service: $(echo "$out" | sed -n 's/^HDD *//p')"
    # the Linux picture: overlay file = the repo's, enabled, and the display pipeline live
    local dt
    dtbo_build
    local rsd hz; rsd=$(spi3_variant "$(echo "$out" | sed -n 's/^SPI3OVL *//p')")
    hz=$(echo "$out" | sed -n 's/^IOHZ M65IO_HZ=\([0-9]*\).*/\1/p')
    case "$rsd" in none) echo "ok    $RADXA_SPI_OVL.dtbo = Radxa's original (no rx-sample-delay)";;
      unknown) echo "DIFF  $RADXA_SPI_OVL.dtbo is not Radxa's overlay (+ rx-sample-delay-ns)"; bad=1;;
      *) echo "ok    $RADXA_SPI_OVL.dtbo = Radxa's + rx-sample-delay-ns = $rsd";; esac
    if [ -n "$RSD_SET" ]; then
      [ "$rsd" = "${RSD:-none}" ] || { echo "DIFF  SPI3 sample delay '$rsd' (M65_SPI_RSD wants '${RSD:-none}'; install, then reboot)"; bad=1; }
    elif [ "$rsd" = none ] && [ "${hz:-0}" -gt 40000000 ]; then
      echo "DIFF  M65IO_HZ=$hz without an SPI3 sample delay (the Radxa needs M65_SPI_RSD=5 above 33 MHz)"; bad=1
    fi
    dt=$(echo "$out" | awk '$1=="DTBO" {print $3}' | tr '\n' ' ')
    local ehd hd; ehd=$(echo "$out" | awk '/^EHDMI/{print $2}'); hd=$(hdmi_want radxa-cm3 "$ehd")
    echo "info  module picture: $hd (M65_HDMI given: ${HDMI_ARG:-none}; m65d.env: ${ehd:-none}; default own)"
    [ "$ehd" = "$hd" ] && echo "ok    $DEST/m65d.env M65_HDMI=$hd" \
      || { echo "DIFF  $DEST/m65d.env M65_HDMI='$ehd' (want $hd; install writes it)"; bad=1; }
    if [ "$hd" = fpga ]; then
      if [ "$(echo "$out" | awk -v f=/boot/dtbo/$RADXA_VIDEO_OVL.dtbo '$1=="DTBO" && $3==f {print $2}')" = "$(md5l "$DTBO_TMP/$RADXA_VIDEO_OVL.dtbo")" ] \
         && [ "$dt" = "/boot/dtbo/$RADXA_VIDEO_OVL.dtbo " ]; then
        echo "ok    /boot/dtbo/$RADXA_VIDEO_OVL.dtbo = rockchip/cm3/$RADXA_VIDEO_OVL.dts"
      else echo "DIFF  BT.656 overlay files: '${dt:-none}' (want only /boot/dtbo/$RADXA_VIDEO_OVL.dtbo from the repo)"; bad=1; fi
      case "$ovl" in *"/$RADXA_VIDEO_OVL.dtbo"*) echo "ok    overlay $RADXA_VIDEO_OVL in extlinux.conf";;
        *) echo "DIFF  overlay $RADXA_VIDEO_OVL not in extlinux.conf (u-boot-update; no Linux picture)"; bad=1;; esac
      local vp; vp=$(echo "$out" | sed -n 's/^VP *//p')
      if [ "$(echo "$out" | awk '/^DPI/{print $2}')" = connected ] && [ "$(echo "$out" | awk '/^DCLK/{print $2}')" = $RADXA_DCLK ] \
         && echo "$vp" | grep -q 'ACTIVE.*bus_format\[2006\].*Display_mode:_720x576'; then
        echo "ok    DPI-1 connected, VP2 $(echo "$vp" | grep -o 'mode:_[0-9a-z]*' | cut -c7-) BT.656 (UYVY8_2X8), dclk_vop2 $RADXA_DCLK"
      else
        echo "DIFF  Linux picture not live: DPI '$(echo "$out" | awk '/^DPI/{print $2}')', VP2 '$vp', dclk_vop2 '$(echo "$out" | awk '/^DCLK/{print $2}')' (want $RADXA_DCLK; reboot after install?)"; bad=1
      fi
      local vbad=0
      for p in $RADXA_VIDEO_PINS; do
        own=$(echo "$out" | awk -v p=$p '$1=="PIN" && $3==p {print $5}')
        case "$own" in *rgb*) ;; *) echo "DIFF  video pad $p owned by '${own:-?}' (want the BT.656 encoder fdc60000.syscon:rgb)"; bad=1; vbad=1;; esac
      done
      [ $vbad = 0 ] && echo "ok    video pads (GPIO4_B4, GPIO3_C6..D5) owned by the BT.656 encoder"
    else
      # own HDMI: no BT.656 overlay loaded, the module's HDMI connector present, the nine pads plain GPIO
      # inputs (the module drives none of the FPGA's video pins)
      [ -z "$dt" ] && echo "ok    no BT.656 overlay enabled in /boot/dtbo" \
        || { echo "DIFF  BT.656 overlay enabled: '$dt' (M65_HDMI=own: install keeps it as .dtbo.disabled)"; bad=1; }
      case "$ovl" in *"/bt656"*) echo "DIFF  a BT.656 overlay is in extlinux.conf (install + reboot)"; bad=1;;
        *) echo "ok    no BT.656 overlay in extlinux.conf";; esac
      [ "$(echo "$out" | awk -v f=/boot/dtbo/$RADXA_VIDEO_OVL.dtbo.disabled '$1=="DTBOD" && $3==f {print $2}')" = "$(md5l "$DTBO_TMP/$RADXA_VIDEO_OVL.dtbo")" ] \
        && echo "ok    /boot/dtbo/$RADXA_VIDEO_OVL.dtbo.disabled = the repo's (M65_HDMI=fpga install enables it)" \
        || echo "WARN  /boot/dtbo/$RADXA_VIDEO_OVL.dtbo.disabled missing or not the repo's (install puts it there)"
      set -- $(echo "$out" | awk '/^HDMIC/{print $2, $3}')
      if [ "${1:-0}" -ge 1 ] && [ -z "$(echo "$out" | awk '/^DPI/{print $2}')" ]; then
        echo "ok    module HDMI connector present (status ${2:-?}; 'disconnected' = no display attached), no DPI; fb0 $(echo "$out" | awk '/^FB0/{print $2}')"
      else echo "DIFF  module HDMI connector missing or DPI still present: HDMI-A '${1:-0}', DPI '$(echo "$out" | awk '/^DPI/{print $2}')' (reboot after install?)"; bad=1; fi
      local pads; pads=$(rsh "python3 - 2>&1" < "$HERE/cm3/pads.py" | awk '/^PADS/{print $2}')
      [ "$pads" = own-ok ] && echo "ok    video pads (GPIO4_B4, GPIO3_C6..D5): GPIO inputs, nothing driven to the FPGA" \
        || { echo "DIFF  video pads: '${pads:-?}' (want own-ok: ssh <module> python3 - < rockchip/cm3/pads.py)"; bad=1; }
    fi
    for p in $RADXA_SPI_PINS; do
      own=$(echo "$out" | awk -v p=$p '$1=="PIN" && $3==p {print $5}')
      [ "$own" = fe640000.spi ] && echo "ok    pad $p owned by spi3" || { echo "DIFF  pad $p owned by '${own:-?}' (want fe640000.spi, reboot after install?)"; bad=1; }
    done
    local on; on=$(echo "$out" | awk '$1=="ON" {printf "%s ", $2}')
    [ -z "$on" ] && echo "ok    image services not needed here are disabled" || echo "WARN  enabled, not needed: $on(install disables them)"
    set -- $(echo "$out" | awk '$1=="NMRAM" {print $2, $3, $4, $5, $6, $7}')
    if [ "${1:-}" = "$(md5l "$HERE/$RADXA_NMRAM_UNIT")" ] && [ "${2:-}" = "$(md5l "$HERE/m65-nm-ram.sh")" ] \
       && [ "${3:-}" = enabled ] && [ "${4:-}" = active ] && [ "${5:-}" = tmpfs ] && [ "${6:-}" = key-same ]; then
      echo "ok    /var/lib/NetworkManager in RAM ($RADXA_NMRAM_UNIT), secret_key = /var/lib/m65-nm/secret_key"
    else echo "DIFF  NetworkManager state in RAM: unit/script/enabled/active/fstype/key '$*' (install, then reboot)"; bad=1; fi
    set -- $(echo "$out" | awk '$1=="TMPFS" {print $2, $3, $4}')
    if [ "${1:-}" = "$(md5l "$HERE/$RADXA_TMP_UNIT")" ] && [ "${2:-}" = enabled ] && [ "${3:-}" = tmpfs ]; then
      echo "ok    /tmp in RAM (tmp.mount = $RADXA_TMP_UNIT)"
    else echo "DIFF  /tmp in RAM: unit/enabled/fstype '$*' (install, then reboot)"; bad=1; fi
  fi
  echo "$out" | grep -q "^SPIDEV /dev/spidev3.0 py-ok" && echo "ok    /dev/spidev3.0 + python3 spidev" \
    || { echo "DIFF  spidev missing (SPI3 enabled? python3-spidev? reboot after install)"; bad=1; }
  [ "$(echo "$out" | awk '/^STATS/{print $2}')" = /run/m65io.stats ] && echo "ok    $DEST/m65io.stats -> /run/m65io.stats (RAM)" \
    || { echo "DIFF  $DEST/m65io.stats is not a link to /run/m65io.stats"; bad=1; }
  [ "$(echo "$out" | sed -n 's/^LOGS *//p')" = "/run/m65/m65io.log /run/m65/m65d.log" ] \
    && echo "ok    $DEST/m65io.log, m65d.log -> /run/m65 (RAM), no old log files" \
    || { echo "DIFF  logs: '$(echo "$out" | sed -n 's/^LOGS *//p')' (want links to /run/m65/m65io.log, m65d.log only)"; bad=1; }
  [ "$(echo "$out" | sed -n 's/^PJOURNAL *//p')" = "0 0" ] && echo "ok    no persistent journal files (/var/log/journal)" \
    || { echo "DIFF  persistent journal: files, open: $(echo "$out" | sed -n 's/^PJOURNAL *//p') (want 0 0)"; bad=1; }
  case "$(echo "$out" | awk '/^DEFTGT/{print $2}')" in graphical.target) echo "WARN  default target graphical (desktop)";; esac
  echo "$out" | grep -q "^GCC /" && echo "ok    gcc" || { echo "DIFF  gcc missing (apt install gcc)"; bad=1; }
  # m65d x16card (the X16 core's card) writes through mtools
  echo "$out" | grep -q "^MTOOLS /" && echo "ok    mtools" || echo "WARN  mtools missing (apt install mtools; m65d x16card needs it)"
  echo "$out" | grep -q "^MKFSFAT /" && echo "ok    dosfstools" || echo "WARN  mkfs.fat missing (apt install dosfstools; x16part.py format needs it)"
  echo "info  python3 $(echo "$out" | awk '/^PYTHON/{print $2}')"
  if [ $B = radxa-cm3 ]; then
    [ "$(echo "$out" | awk '/^LEDS/{print $2}')" = "$(md5l "$HERE/$RADXA_LEDS")" ] && echo "ok    /etc/tmpfiles.d/m65-leds.conf" \
      || { echo "DIFF  /etc/tmpfiles.d/m65-leds.conf"; bad=1; }
  fi
  local hu; hu=$(echo "$out" | awk '/^MHUNIT/{print $2}')
  if [ -n "$hu" ]; then [ "$hu" = "$(md5l "$HERE/m65hdd.service")" ] && echo "ok    m65hdd.service" \
    || { echo "DIFF  m65hdd.service content"; bad=1; }; fi
  # m65d voids Ctrl+Alt+Insert in the console keymap with loadkeys when the picture goes to Linux
  echo "$out" | grep -q "^LOADKEYS /" && echo "ok    loadkeys" || { echo "DIFF  loadkeys missing (apt install kbd)"; bad=1; }
  echo "info  SPI rate: $(echo "$out" | sed -n 's/^IOHZ *//p') (m65d.env M65IO_HZ / what m65io uses now; m65d follows m65io)"
  local env; env=$(echo "$out" | sed -n 's/^ENV *//p')
  if [ -z "$PLUG_SET" ]; then
    echo "info  power plug hook: ${env:-none} (M65_PLUG_HOST=<host:port> install sets it)"
  elif [ -n "$PLUG_HOST" ]; then
    [ "$env" = "M65_PLUG_HOST=$PLUG_HOST" ] && echo "ok    $DEST/m65d.env $env (plugd)" \
      || { echo "DIFF  $DEST/m65d.env '${env:-no M65_PLUG_HOST}' (want M65_PLUG_HOST=$PLUG_HOST)"; bad=1; }
  else
    [ -z "$env" ] && echo "ok    no plugd (M65_PLUG_HOST empty)" || { echo "DIFF  $DEST/m65d.env has '$env' (want none)"; bad=1; }
  fi
  # m65d.env and the user's own data (never installed by this script)
  [ "$(echo "$out" | awk '/^EFILE/{print $2}')" = present ] && echo "ok    $DEST/m65d.env present" \
    || { echo "DIFF  $DEST/m65d.env missing (install copies m65d.env.example)"; bad=1; }
  local keys slot1 cardk x16p; keys=$(echo "$out" | sed -n 's/^EKEYS *//p')
  slot1=$(echo "$keys" | sed -n 's/.*slot1=\([^ ]*\).*/\1/p'); cardk=$(echo "$keys" | sed -n 's/.*card=\([^ ]*\).*/\1/p')
  x16p=$(echo "$keys" | sed -n 's/.*x16part=\([^ ]*\).*/\1/p')
  echo "info  m65d.env: $keys"
  echo "info  running core: $(echo "$out" | sed -n 's/^RUNCORE *//p' | tr _ ' ')"
  if [ "$cardk" != image ]; then
    [ "$(echo "$out" | awk '/^CARDDEV/{print $2}')" = present ] && echo "ok    M65_CARD $cardk present (user data)" \
      || echo "WARN  M65_CARD $cardk is not a block device: m65io serves $DEST/card.img instead"
  fi
  if [ "$slot1" = x16 ] || [ "$x16p" != none ]; then
    local xr; xr=$(echo "$out" | awk '/^X16ROM/{print $2}')
    [ -n "$xr" ] && echo "ok    X16 ROM file, $xr bytes (user data)" || { echo "DIFF  X16 ROM file missing (M65_X16_ROM, default $DEST/x16/rom.bin; user data)"; bad=1; }
  fi
  if [ "$x16p" != none ]; then
    local pt; pt=$(echo "$out" | awk '/^X16PTYPE/{print $2}')
    [ "$pt" = da ] && echo "ok    card MBR entry $x16p has type da (the X16's card)" \
      || echo "WARN  card MBR entry $x16p: type '${pt:-?}', not da: core 5 gets M65_X16_IMAGE or no card (README: X16 partition)"
  fi
  if [ "$slot1" = amiga ]; then
    [ -n "$(echo "$out" | awk '/^KICK/{print $2}')" ] && echo "ok    Amiga kick.rom (user data)" \
      || echo "WARN  no kick.rom in the Amiga directory (your own Kickstart; user data)"
  fi
  local e
  for e in $IDE; do
    echo "$out" | grep -q "^IDE $(md5l "$HERE/${e%%:*}") ${e#*:}\$" && echo "ok    ${e#*:}" \
      || { echo "DIFF  ${e#*:}"; bad=1; }
  done
  echo "$out" | grep -q "^CA65 ca65 V" && echo "ok    $(echo "$out" | sed -n 's/^CA65 //p')" \
    || echo "WARN  ca65 missing (run deploy/build_tools.sh on the Rockchip)"
  echo "$out" | grep -q "^LLVMMOS clang version" && echo "ok    llvm-mos: $(echo "$out" | sed -n 's/^LLVMMOS //p' | cut -c1-60)" \
    || echo "WARN  llvm-mos missing (README \"C: llvm-mos\")"
  [ "$(echo "$out" | awk '/^TZ /{print $2}')" = "$TZ" ] && echo "ok    timezone $TZ" \
    || { echo "DIFF  timezone $(echo "$out" | awk '/^TZ /{print $2}') (want $TZ)"; bad=1; }
  # Ctrl+Alt+Del is the MEGA65 reset; with the keyboard released to Linux (view linux) it
  # must not reboot the Rockchip
  [ "$(echo "$out" | awk '/^CAD /{print $2}')" = "masked" ] && echo "ok    ctrl-alt-del.target masked" \
    || { echo "DIFF  ctrl-alt-del.target not masked"; bad=1; }
  # JTAG cores: info only (the flash cores work without any of it)
  local jfw jc; jfw=$(echo "$out" | awk '$1=="JTAGFW" {print $2}'); jc=$(echo "$out" | awk '$1=="JTAGCABLE" {print $2}')
  if [ -n "$jfw" ]; then echo "info  JTAG cable firmware: $DEST/jtag/xusb_xp2.hex md5 $jfw"
  else echo "info  JTAG cable firmware: none (M65_JTAG_FW=<xusb_xp2.hex> install; only for JTAG cores)"; fi
  local jf; jf=$(echo "$out" | awk '$1=="JTAGFTDI" {print $2}')
  echo "info  JTAG cable on the module's USB: Xilinx $([ "${jc:-0}" -gt 0 ] 2>/dev/null && echo present || echo absent), FTDI / Digilent $([ "${jf:-0}" -gt 0 ] 2>/dev/null && echo present || echo absent) (JTAG cores need one; flash cores do not)"
  local ofl; ofl=$(echo "$out" | awk '$1=="OFL" && $2 != "" {print $2, $3}')
  if [ -n "$ofl" ]; then echo "info  openFPGALoader: $(echo "$ofl" | awk '{print $2}' | tr _ ' ') ($(echo "$ofl" | awk '{print $1}'); JTAG cores over a Digilent / FTDI cable)"
  else echo "info  openFPGALoader: not installed (only for a Digilent / FTDI cable: apt install openfpgaloader)"; fi
  echo "info  JTAG back end: $(echo "$out" | awk '$1=="JTAGBE" {print $2}' | sed 's/^None$/none/; s/^$/none/')"
  [ -n "$(echo "$out" | awk '$1=="LIBUSB" {print $2}')" ] && echo "ok    libusb-1.0 (m65jtag.py)" || echo "WARN  libusb-1.0 missing: no JTAG cores (apt install libusb-1.0-0)"
  echo "info  cores.conf: $(echo "$out" | awk '$1=="CORES" {print $2}' | tr _ ' ' | sed 's/^$/none (the flash cores only)/')"
  local card; card=$(echo "$out" | awk '$1=="CARD" {print $2}')
  if [ -n "$card" ]; then echo "ok    card.img $((card / 1048576)) MB (user data)"
  elif [ "$(echo "$out" | awk '/^CARDDEV/{print $2}')" = present ]; then echo "ok    no card.img; the card device is served (user data)"
  else echo "DIFF  no MEGA65 card: neither $DEST/card.img nor M65_CARD (user data, README)"; bad=1; fi
  [ $bad = 0 ] && echo "== $HOST matches the repo" || echo "== $HOST differs (see DIFF lines)"
  return $bad
}

install() {
  local B; B=$(board); echo "board $B"
  local HD; HD=$(hdmi_want $B "$(rsh "grep '^M65_HDMI=' $DEST/m65d.env 2>/dev/null | tail -1 | cut -d= -f2")")
  case "$B:$HD" in luckfox:own) echo "M65_HDMI=own: the Luckfox has no HDMI port of its own (fpga only)"; exit 1;; esac
  echo "module picture: M65_HDMI=$HD"
  local spi="if ! cmp -s deploy/config.txt /boot/config.txt; then cp /boot/config.txt /boot/config.txt.pre-m65 &&
           cp deploy/config.txt /boot/config.txt && echo 'config.txt replaced (old: /boot/config.txt.pre-m65)'; fi"
  local vtar=""
  if [ $B = radxa-cm3 ]; then
    dtbo_build; vtar="-C $DTBO_TMP $RADXA_VIDEO_OVL.dtbo"
    # the picture overlay: loaded (fpga) or kept as .dtbo.disabled (own: u-boot-update skips it)
    local video vcheck
    if [ "$HD" = fpga ]; then
      video="{ cmp -s $RADXA_VIDEO_OVL.dtbo /boot/dtbo/$RADXA_VIDEO_OVL.dtbo ||
               { install -m 644 $RADXA_VIDEO_OVL.dtbo /boot/dtbo/$RADXA_VIDEO_OVL.dtbo && echo 'BT.656 overlay $RADXA_VIDEO_OVL installed (reboot; the module HDMI goes off)'; }; } &&
             for f in /boot/dtbo/bt656*.dtbo; do [ \$f = /boot/dtbo/$RADXA_VIDEO_OVL.dtbo ] || rm -f \$f; done && rm $RADXA_VIDEO_OVL.dtbo"
      vcheck="grep -q '/$RADXA_VIDEO_OVL.dtbo' /boot/extlinux/extlinux.conf"
    else
      video="{ cmp -s $RADXA_VIDEO_OVL.dtbo /boot/dtbo/$RADXA_VIDEO_OVL.dtbo.disabled || install -m 644 $RADXA_VIDEO_OVL.dtbo /boot/dtbo/$RADXA_VIDEO_OVL.dtbo.disabled; } &&
             for f in /boot/dtbo/bt656*.dtbo; do [ -e \$f ] || continue; rm -f \$f && echo \"\$f removed (M65_HDMI=own; reboot: the module's HDMI port shows Linux)\"; done && rm $RADXA_VIDEO_OVL.dtbo"
      vcheck="! grep -q '/bt656' /boot/extlinux/extlinux.conf"
    fi
    local rsdi=""
    if [ -n "$RSD_SET" ]; then
      spi3_build "$RSD" "$DTBO_TMP/spi3-new.dtbo"; vtar="$vtar spi3-new.dtbo"
      # only a changed file is written (the board's own copy kept once); the overlay list is unchanged
      rsdi="{ cmp -s spi3-new.dtbo /boot/dtbo/$RADXA_SPI_OVL.dtbo ||
               { mkdir -p $DEST/backup && { [ -e $DEST/backup/$RADXA_SPI_OVL.dtbo.orig ] || cp /boot/dtbo/$RADXA_SPI_OVL.dtbo $DEST/backup/$RADXA_SPI_OVL.dtbo.orig; } &&
                 install -m 644 spi3-new.dtbo /boot/dtbo/$RADXA_SPI_OVL.dtbo && echo 'SPI3 overlay: rx-sample-delay-ns ${RSD:-removed} (reboot)'; }; } && rm spi3-new.dtbo &&"
    fi
    # apt: the package lists are fetched once, before the first package is installed (a freshly
    # written image has none)
    spi="aptin() { [ -n \"\$APTUP\" ] || { apt-get update -q >/dev/null || return 1; APTUP=1; }; DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \"\$@\" >/dev/null; } &&
         { python3 -c 'import spidev' 2>/dev/null || aptin python3-spidev python3-dev gcc libc6-dev make; } &&
         { command -v loadkeys >/dev/null || aptin kbd; } &&
         { command -v mcopy >/dev/null && command -v mkfs.fat >/dev/null || aptin mtools dosfstools; } &&
         { [ -f /boot/dtbo/$RADXA_SPI_OVL.dtbo ] || mv /boot/dtbo/$RADXA_SPI_OVL.dtbo.disabled /boot/dtbo/$RADXA_SPI_OVL.dtbo; } &&
         $rsdi
         { [ '${M65_HDD:-0}' != 1 ] || [ -f /boot/dtbo/$RADXA_HDD_OVL.dtbo ] ||
           { mv /boot/dtbo/$RADXA_HDD_OVL.dtbo.disabled /boot/dtbo/$RADXA_HDD_OVL.dtbo && echo 'hard disk SPI overlay $RADXA_HDD_OVL enabled (reboot)'; }; } &&
         $video &&
         install -m 755 m65-nm-ram.sh $RADXA_NMRAM_SH && install -m 644 $RADXA_NMRAM_UNIT /etc/systemd/system/$RADXA_NMRAM_UNIT &&
         { mountpoint -q /var/lib/NetworkManager || [ -d /var/lib/m65-nm ] ||
           { mkdir -m 700 /var/lib/m65-nm && cp -a /var/lib/NetworkManager/. /var/lib/m65-nm/ && echo 'NetworkManager state seeded to /var/lib/m65-nm (tmpfs after the reboot)'; }; } &&
         install -m 644 $RADXA_TMP_UNIT /etc/systemd/system/tmp.mount &&
         install -m 644 $RADXA_LEDS /etc/tmpfiles.d/m65-leds.conf && { systemd-tmpfiles --create /etc/tmpfiles.d/m65-leds.conf 2>/dev/null; true; } &&
         systemctl daemon-reload && systemctl enable -q $RADXA_NMRAM_UNIT tmp.mount &&
         { [ \"\$(grep -m1 fdtoverlays /boot/extlinux/extlinux.conf | tr ' ' '\\n' | grep '^/boot/dtbo/' | sort)\" = \"\$(ls /boot/dtbo/*.dtbo | sort)\" ] ||
           { x=/boot/extlinux/extlinux.conf.\$(date +%Y%m%d-%H%M%S) && cp -p /boot/extlinux/extlinux.conf \$x &&
             u-boot-update >/dev/null 2>&1 && echo \"extlinux.conf: overlay list updated (the old one: \$x; reboot)\"; }; } &&
         grep -q '/$RADXA_SPI_OVL.dtbo' /boot/extlinux/extlinux.conf && $vcheck &&
         { systemctl disable --now $(echo $RADXA_OFF) >/dev/null 2>&1; true; }"
  fi
  # m65d.env: the template when there is none; then only the lines asked for
  local penv="{ [ -e m65d.env ] || { cp m65d.env.example m65d.env && echo 'm65d.env created from m65d.env.example: edit it'; }; }"
  penv="$penv && { grep -qx 'M65_HDMI=$HD' m65d.env || { { grep -v '^M65_HDMI=' m65d.env; echo 'M65_HDMI=$HD'; } > m65d.env.new && mv m65d.env.new m65d.env && echo 'm65d.env: M65_HDMI=$HD'; }; }"
  [ -z "$PLUG_SET" ] || penv="$penv && { grep -v '^M65_PLUG_HOST=' m65d.env; [ -z '$PLUG_HOST' ] || echo 'M65_PLUG_HOST=$PLUG_HOST'; } > m65d.env.new && mv m65d.env.new m65d.env"
  [ -z "$IO_HZ_SET" ] || penv="$penv && { grep -v '^M65IO_HZ=' m65d.env; [ -z '$IO_HZ' ] || echo 'M65IO_HZ=$IO_HZ'; } > m65d.env.new && mv m65d.env.new m65d.env"
  echo "copying to $HOST:$DEST"
  T=$(mktemp); trap 'rm -f "$T"; [ -z "${DTBO_TMP:-}" ] || rm -rf "$DTBO_TMP"' EXIT
  tar -C "$HERE" -cf "$T" $FILES $UNITS deploy/config.txt ide m65-safe.shutdown journald-m65.conf tmpfiles-m65.conf timesyncd-m65.conf m65-nm-ram.sh $RADXA_NMRAM_UNIT $RADXA_TMP_UNIT $RADXA_LEDS $vtar &&
    rshf "$T" "mkdir -p $DEST && tar -C $DEST --no-same-owner -xf - && cd $DEST && chmod 644 $(echo $FILES) && rm -f /usr/local/bin/m65run && install -m 755 m65run /usr/local/bin/m65run && rm -f m65io &&
         for u in $UNITS; do install -m 644 \$u /etc/systemd/system/\$u && rm \$u || exit 1; done &&
         $spi && $penv &&
         rm -r deploy && gcc -O2 -Wall -o m65io m65io.c &&
         for e in $(echo $IDE); do install -D -m \$(case \${e#*:} in /usr/local/bin/*|*.shutdown) echo 755;; *) echo 644;; esac) \${e%%:*} \${e#*:} || exit 1; done && rm -r ide m65-safe.shutdown journald-m65.conf tmpfiles-m65.conf timesyncd-m65.conf m65-nm-ram.sh $RADXA_NMRAM_UNIT $RADXA_TMP_UNIT && rm -f $RADXA_LEDS &&
         { systemctl try-restart systemd-timesyncd 2>/dev/null; true; } &&
         systemctl restart systemd-journald && rm -rf /var/log/journal/* &&
         systemd-tmpfiles --create /etc/tmpfiles.d/m65-run.conf &&
         for l in m65io m65d; do [ -L \$l.log ] || { [ -f \$l.log ] && cat \$l.log >> /run/m65/\$l.log; }; rm -f \$l.log \$l.log.1 && ln -s /run/m65/\$l.log \$l.log || exit 1; done &&
         rm -f m65io.stats m65io.stats.tmp && ln -s /run/m65io.stats m65io.stats &&
         for u in $GONE_UNITS; do systemctl disable --now \$u 2>/dev/null; rm -f /etc/systemd/system/\$u; done;
         rm -f $GONE_FILES && sysctl -q -p /etc/sysctl.d/90-m65-console.conf &&
         timedatectl set-timezone $TZ && echo $TZ > /etc/timezone &&
         ln -sfn /dev/null /etc/systemd/system/ctrl-alt-del.target &&    # mask (the image links it to reboot.target)
         systemctl daemon-reload && systemctl enable $ENABLE" || { echo "install FAILED"; exit 1; }
  if [ -f "$AEXP_SRC/aexp_screen.cfg_4_3" ] && [ -f "$AEXP_SRC/aexp_screen.cfg_16_9" ]; then
    tar -C "$AEXP_SRC" -cf "$T" $PRESETS && rshf "$T" "mkdir -p $PRESET_DIR && tar -C $PRESET_DIR --no-same-owner -xf - && chmod 644 $PRESET_DIR/*" \
      && echo "Amiga screen presets installed to $PRESET_DIR" || { echo "screen preset install FAILED"; exit 1; }
  else
    echo "WARN  no screen presets in $AEXP_SRC (M65_AEXP=<core repo>): the Amiga picture stays uncropped without aexp_screen.cfg"
  fi
  tar -C "$HERE/lxshell/menus" -cf "$T" $MENUS && rshf "$T" "mkdir -p $MENU_DIR && tar -C $MENU_DIR --no-same-owner -xf - && cd $MENU_DIR && chmod 644 $(echo $MENUS)" \
    && echo "Amiga menu data installed to $MENU_DIR:" $MENUS || { echo "menu install FAILED"; exit 1; }
  if [ "${M65_HDD:-0}" = 1 ] && [ $B = radxa-cm3 ]; then
    # the AExp hard disk service (never on the Luckfox: no hard disk link there): m65hdd.py + the unit
    # from this repo, hddsrv's sources from the core repo (built on the module at the service start)
    local hsrc=${M65_HDDSRV:-$HOME/projects/mega65/aexp-lx/K325T/hddsrv}
    tar -cf "$T" -C "$HERE/hdd" m65hdd.py -C "$HERE" m65hdd.service -C "$hsrc" hddsrv_core.c hddsrv_core.h hddsrv_linux.c &&
      rshf "$T" "mkdir -p $DEST/hdd && tar -C $DEST/hdd --no-same-owner -xf - && install -m 644 $DEST/hdd/m65hdd.service /etc/systemd/system/m65hdd.service &&
           rm $DEST/hdd/m65hdd.service && rm -f $DEST/hdd/hddsrv && systemctl daemon-reload && systemctl enable -q m65hdd.service &&
           echo 'm65hdd.service installed and enabled (it runs once $DEST/hdd/aexp.hdf exists)'" || { echo "hdd install FAILED"; exit 1; }
  fi
  if [ -n "${M65_JTAG_FW:-}" ]; then
    [ -f "$M65_JTAG_FW" ] || { echo "M65_JTAG_FW=$M65_JTAG_FW: no such file"; exit 1; }
    rsh "mkdir -p $DEST/jtag" && scp -q "$M65_JTAG_FW" "$HOST:$DEST/jtag/xusb_xp2.hex" \
      && echo "JTAG cable firmware copied to $DEST/jtag/xusb_xp2.hex" || { echo "firmware copy FAILED"; exit 1; }
  fi
  echo "installed; m65io built.  Reboot the Rockchip (or: ssh ... sh $DEST/m65d_restart.sh), then: $0 check $HOST"
}

# the files install puts on a module, written below $1 (no SSH, nothing built or enabled): the same
# lists as install, for comparisons with a module (README "Replicate")
stage() {
  local R=$1 B=${2:-radxa-cm3} e u
  case "$R" in ""|/*/..*|*/../*) echo "stage DIR [radxa-cm3|luckfox]"; exit 1;; esac
  mkdir -p "$R" && [ "$(cd "$R" && pwd -P)" != / ] || { echo "stage: refusing $R"; exit 1; }
  mkdir -p "$R$DEST" "$R/etc/systemd/system" "$R$MENU_DIR"
  tar -C "$HERE" -cf - $FILES | tar -C "$R$DEST" -xf -
  [ -e "$R$DEST/m65d.env" ] || cp "$HERE/m65d.env.example" "$R$DEST/m65d.env"
  command install -D -m 755 "$HERE/m65run" "$R/usr/local/bin/m65run"
  for u in $UNITS; do command install -m 644 "$HERE/$u" "$R/etc/systemd/system/$u"; done
  for e in $IDE; do command install -D -m 644 "$HERE/${e%%:*}" "$R${e#*:}"; done
  for e in $MENUS; do command install -m 644 "$HERE/lxshell/menus/$e" "$R$MENU_DIR/$e"; done
  if [ "$B" = radxa-cm3 ]; then
    command install -D -m 755 "$HERE/m65-nm-ram.sh" "$R$RADXA_NMRAM_SH"
    command install -m 644 "$HERE/$RADXA_NMRAM_UNIT" "$R/etc/systemd/system/$RADXA_NMRAM_UNIT"
    command install -m 644 "$HERE/$RADXA_TMP_UNIT" "$R/etc/systemd/system/tmp.mount"
    command install -D -m 644 "$HERE/$RADXA_LEDS" "$R/etc/tmpfiles.d/m65-leds.conf"
    dtbo_build; command install -D -m 644 "$DTBO_TMP/$RADXA_VIDEO_OVL.dtbo" \
      "$R/boot/dtbo/$RADXA_VIDEO_OVL.dtbo$([ "$(hdmi_want radxa-cm3 "")" = own ] && echo .disabled)"
    if [ "${M65_HDD:-0}" = 1 ]; then
      command install -D -m 644 "$HERE/hdd/m65hdd.py" "$R$DEST/hdd/m65hdd.py"
      command install -m 644 "$HERE/m65hdd.service" "$R/etc/systemd/system/m65hdd.service"
    fi
  else
    command install -D -m 644 "$HERE/deploy/config.txt" "$R/boot/config.txt"
  fi
  echo "staged for $B in $R ($(find "$R" -type f | wc -l) files)"
}

case "$MODE" in
  check) check;;
  install) install;;
  stage) stage "${2:-}" "${3:-}";;
  *) sed -n '2,10p' "$0"; exit 1;;
esac
