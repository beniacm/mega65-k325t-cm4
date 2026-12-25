# MEGA65 and other cores on the QMTech XC7K325T CM4 carrier

FPGA cores for the **QMTech XC7K325T "CM4" carrier** with a Linux module in its CM4 socket: the
[MEGA65](https://mega65.org) core, the [C64MEGA65](https://github.com/MJoergen/C64MEGA65) core, an
Amiga port, an X16-compatible core and a Next-compatible core.  The module (a **Radxa CM3**; a Luckfox Core3566 also works)
replaces the peripherals the carrier lacks: over one SPI link it serves the SD card, the USB keyboard,
gamepads and mouse, the serial monitor, Ethernet and the real-time clock, writes the FPGA's
configuration flash and switches cores.

This repository holds the module's daemons and set-up script, the PC tools, simulation testbenches and
the documentation.  The cores live in their own repositories.  Not an official MEGA65 product; not
affiliated with the MEGA e.V., the C64MEGA65 authors, the X16 project or the Next project.

## Repositories and the known-good set

| repository | content |
|---|---|
| [`beniacm/mega65-k325t-cm4`](https://github.com/beniacm/mega65-k325t-cm4) | this repository |
| [`beniacm/mega65-core-k325t-cm4`](https://github.com/beniacm/mega65-core-k325t-cm4) | MEGA65 core fork with the `qmtech-k325t-cm4` and `qmtech-k325t-cm4-radxacm3` targets |
| [`beniacm/c64mega65-k325t-cm4`](https://github.com/beniacm/c64mega65-k325t-cm4) | C64MEGA65 V5.2 fork with the `K325T/` port |
| [`beniacm/x16-k325t`](https://github.com/beniacm/x16-k325t) | X16-compatible core for this carrier |
| [`beniacm/next-k325t`](https://github.com/beniacm/next-k325t) | Next-compatible core for this carrier (loaded over JTAG) |
| [`beniacm/2RX16`](https://github.com/beniacm/2RX16) | fork of Second Reality X16 with the port to the MEGA65 core's VERA-compatible extension |
| [`beniacm/anotherx16`](https://github.com/beniacm/anotherx16) | fork of AnotherX16 (Another World, X16 version) with the port to the MEGA65 core's VERA-compatible extension |

The combination running on the reference rig (Radxa CM3), tested together:

| part | version |
|---|---|
| this repository | tag `rig-2026-12-25` (this table only: slot 0 and slot 1 builds of 2026-12-25; files as in `rig-2026-12-16`); `rig-2026-12-16` (adds: the X16 core's CPU speed / CPU select controls, Ctrl+Alt+F3 .. F8 for JTAG cores, the viewer's mouse on the Next-compatible core and power control, the ESP modem's multi-connection, UDP, server and passive receive modes, the Next-compatible core's library for `zxdb-dl`, `scripts/m65filehost.py`; daemons below); `rig-2026-12-12b` (this table only: slot 0 build with the reset fix; files as in `rig-2026-12-12a`); `rig-2026-12-12a` (adds the Next-compatible core's network modem `m65esp.py`, m65d starting it, `zxn esp on\|off`; daemons below); `rig-2026-12-12` (adds the 54 / 81 MHz freezer patch; daemons as in `rig-2026-12-11b`); `rig-2026-12-11b` (adds the Next-compatible core and JTAG loads through a Digilent cable; `rig-2026-12-11a` fixed the switch from the MEGA65 to flash slot 1, which tag `rig-2026-12-11` cannot do with this slot 0 build) |
| MEGA65 core, flash slot 0 | `mega65-core-k325t-cm4` tag `rig-2026-12-25` (built at commit `f4ffcd450` with the pinned command in that repository's README, section "81 MHz turbo"), target `qmtech-k325t-cm4-radxacm3` with the 40.5 / 81 MHz CPU clock switch, an overclock that fails static timing at 81 MHz (this build ran on one board, no guarantee on others), and with six fixes taken ahead of upstream (unfreeze, abandoned DMA job, audio synchroniser, HDMI data island bit, audio rate 48,000 Hz, back-to-back accesses to the VERA-compatible extension; that repository's README, section "Taken ahead of upstream", says how each was checked and what was not); configuration data 7,530,344 bytes as `m65flash.py` counts, md5 4394e79add54d138fbaf2775c1af6db8; in flash slot 0 of one board since 2026-12-25. Before it: tag `rig-2026-12-12a` (built at commit `db3bff373`; the same clock switch, tested on two boards, with the fix for a machine reset during traffic to the VERA-compatible extension; configuration data 7,860,276 bytes, md5 2c71c326d48472cca328e98d2c9e0c1b, read back from flash slot 0 of both boards). The builds before that, all without the reset fix: tag `rig-2026-12-12` (the first 40.5 / 81 MHz build, at commit `191cac6d2`, md5 a1ce6ac65b0ef5f2c1c0c1e059e16559), tag `rig-2026-12-11` (40.5 / 54 MHz, meets timing, the choice for a board not tested at 81 MHz; built at commit `5ba87f7cf`; without the module picture, with the VERA-compatible extension and its turbo access mode, both off by default; md5 0321529f85efb33da51f398d729342ab), tag `rig-2026-12-10` (the extension without the turbo access mode, md5 fdc3e79fbead5c88e371069e8aff479f), tag `rig-2026-12-09` (without the extension, md5 5237d38eaaa010c16e8a27d713164bb7) |
| MEGA65 freezer | `FREEZER.M65` with the 54 / 81 MHz entry (for both slot 0 builds), `patches/freezer/` (md5 ddcde5b73b564334cd6c93d1adf35ad2; the 54 MHz-only one before: e13de3bdda774c422dcc94b6aaf8cf4a) |
| Second Reality X16 for the MEGA65 (`2RX16M65.D81`, `REALITY.M65`) | [`beniacm/2RX16`](https://github.com/beniacm/2RX16) tag `rig-2026-12-10`, built with `make blob TARGET=m65 GIT_REV=e70f262c` (`REALITY.M65` sha256 489536e2..., loader `SECOND.M65` sha256 70d1806e...) |
| Another World for the MEGA65 (`AW65.D81`; data file `ANOTHER.M65` built from your own copy of the MS-DOS version) | [`beniacm/anotherx16`](https://github.com/beniacm/anotherx16) commit `b2ae508`, built with `make TARGET=m65 d81`; the native version for the stock MEGA65 core (no extension needed): release `m65-native-v0.1` of the same repository |
| X16 core, flash slot 1 | [`beniacm/x16-k325t`](https://github.com/beniacm/x16-k325t) tag `rig-2026-12-25`: both CPUs (65C02 / 65C816, chosen from the module, in effect at a reset) and CPU speed 8 / 16 / 24 / 32 MHz in one bitstream, built with `X16_CPU816=1 X16_TURBO=1 X16_TURBO_K=4`, with the fix for back-to-back bus accesses to VERA (65C816 16-bit loads and stores acted on the wrong register; VERA pull request 41); configuration data md5 c44b3761c5b60dae2bf8f772572cef76, X16 interface version 6; starts as 65C02 at 8 MHz; in flash slot 1 of one board since 2026-12-25.  Before it: tag `rig-2026-12-16` (the same without that fix; configuration data md5 2fb66f46745fe7ec916b6e05d452aa6f; in flash slot 1 of both boards since 2026-12-16), tag `rig-2026-12-09` (bitstream "t4b": 1 MB banked RAM, no module picture, no speed / CPU option; configuration data md5 d5f293f85196e603fff9ada848a8cd85) |
| Next-compatible core, loaded over JTAG | [`beniacm/next-k325t`](https://github.com/beniacm/next-k325t) tag `rig-2026-12-12`, network build (`ZXN_NET_ESP=1`, machine id 0x1A; configuration data md5 c8d5388207bef4f97d530fe57308f8b5; boots 3 of 3; the same design with machine id 0x0A boots 10 of 10 and fetched files with `.http` byte-exact).  Without the network option: tag `rig-2026-12-11` (machine id 0x1A; configuration data md5 6931c6ea3dd29daaf4328200735a504e; boots 10 of 10 under two placements).  With a real microSD card in J12 (`ZXN_SD_J12=1`): see that repository.  Tag `rig-2026-12-16` of that repository: the default build unchanged; build options for the modem's receive flow control and UART rate following and for 2 MB of RAM ("Next-compatible core", Network).  The boards run 2 MB + network + flow control + rate following, built with the official machine id as a build option: `ZXN_MACHINE_ID=0x0A ZXN_RAM_KB=2048 ZXN_NET_ESP=1 ZXN_PLACE_DIRECTIVE=ExtraTimingOpt k325t/build.sh` (timing met: WNS +0.125 ns, WHS +0.098 ns; configuration data md5 c8177ef6ec145aed03cc05bd5749f098); the same configuration with the default machine id 0x1A was not built |
| C64 core (optional, slot 1 instead of the X16) | `c64mega65-k325t-cm4` branch `qmtech-k325t-cm4`, commit `88c11ff`, `K325T/build.sh radxacm3` |
| module OS | Radxa Debian 12 image `radxa-cm3-rpi-cm4-io_bookworm_kde_r2`, kernel 6.1.84-18-rk2410-nocsf |
| daemons (md5 prefixes, tag `rig-2026-12-16`) | `m65d.py` 352b4111, `m65input.py` e7e4bb7f, `m65io.c` 7796b9d8, `m65kbdmap.py` 113372a6, `m65x16.py` a1e1e8c7, `m65x16card.py` decb1927, `x16/x16part.py` a354bfd8, `m65jtag.py` 801b9298, `m65cores.py` 00351810, `m65zxn.py` 6dd217d1, `zxnkeys.py` 51468a18, `m65zxncard.py` 6474f1f7, `m65esp.py` 1b2ddf73, `m65zxnlib.py` 4a0c5bd8, `m65zxncat.py` 8cdbf600 |

## Not in this repository

| what | where it comes from |
|---|---|
| MEGA65 ROM (`MEGA65.ROM`, BASIC 65) | built by `scripts/make_rom.sh` from your own copy of the C65 ROM 910828 and the public Filehost "Kernal ROM diff files - Stable" (920413); see "MEGA65 ROM" |
| Next system distribution (firmware, system files, ROMs) | your own copy of the official distribution, on a card image you build with `next-k325t`'s card tool ("Next-compatible core") |
| X16 ROM (`rom.bin`, 256 KB) | the open X16 ROM project, [X16Community/x16-rom](https://github.com/X16Community/x16-rom); the rig runs release R49 |
| Amiga Kickstart ROMs | your own dumps |
| bitstreams | built from the core repositories above (Vivado; the builds here used 2025.2.1) |
| JTAG cable firmware (`xusb_xp2.hex`) | a Vivado installation (`data/xicom/`), copied to the module by `setup_rockchip.sh` (`M65_JTAG_FW=`) |
| card contents (games, disks, demos) | yours |
| MEGA65 host tools `m65`, `mega65_ftp`, `etherload` | [MEGA65/mega65-tools](https://github.com/MEGA65/mega65-tools), built by you |

Card images, ROMs, bitstreams and NVRAM files are never committed (`.gitignore`).

Licence: GPL-3.0 (`LICENSE`).  The PS/2 key table in `rockchip/m65x16.py` comes from the X16 SMC
firmware (BSD-2-Clause, `LICENSES/x16-smc-BSD-2-Clause.txt`).

## Hardware

- QMTech XC7K325T CM4 carrier (XC7K325T-FFG676, 256 MB DDR3, 16 MB S25FL128L configuration flash)
- Radxa CM3 (RK3566) in the CM4 socket, eMMC; or a Luckfox Core3566
- Sipeed DVI Pmod on J11: the HDMI output (576p50)
- Optional: a second display on the Radxa's own HDMI port for the Linux console ("HDMI outputs")
- JTAG cable for the first bitstream: Xilinx Platform Cable USB on the PC (Digilent cables work with
  Vivado too), or a Digilent cable on the carrier, loaded from the module (step 5 of "Replicate")
- USB keyboard, optional USB gamepads and mouse on the carrier's USB-A ports
- A Linux PC on the same LAN; optional: an HDMI capture dongle (MS2130 type, UVC + USB audio) for the
  browser viewer, a smart plug for power-off

**The four USB-A ports work only with no cable in the carrier's mini-USB port** (`USBOTG_ID` switches
the module's single USB pair between the PC and the carrier's hub).  Use ssh while they are needed.

| connector | use |
|---|---|
| J11 (bank 15) | Sipeed DVI Pmod: TMDS 576p50, green and clock pairs inverted in RTL (board P/N swap) |
| CM4 socket | SPI link to the module (Radxa: BCM8-11; Luckfox: BCM18-21) and, in the FPGA-picture mode, the module's picture ("HDMI outputs") |
| J12 (bank 14) | optional microSD Pmod (Sipeed TF card, Digilent order) = the MEGA65's SD bus 1 |
| J13 (bank 14) | optional Sipeed DS2x2 Pmod: pad 1 → port 2, pad 2 → port 1 |
| SW3 / SW2 | CPU reset / RESTORE |
| LED2/3/4 | heartbeat / SYSCTL `$D61A.4` / SPI or SD request |

### The 28 CM4 lines

| BCM | FPGA | Radxa CM3 pad | Radxa CM3 use | Luckfox pad | Luckfox use |
|---:|---|---|---|---|---|
| 0 | C12 | GPIO4_B4 | video clock | GPIO3_B6 | video data 12 |
| 1 | B11 | GPIO4_B5 | free | GPIO3_B5 | video data 11 |
| 2 | C18 | GPIO0_B6 | Amiga hard disk SPI MOSI (opt.) | GPIO3_B4 | video data 10 |
| 3 | D18 | GPIO0_B5 | Amiga hard disk SPI CLK (opt.) | GPIO3_B3 | video data 9 |
| 4 | E18 | GPIO3_D5 | video data 7 | GPIO3_B7 | free |
| 5 | C11 | GPIO4_B1 | free | GPIO3_C0 | free |
| 6 | D10 | GPIO0_C5 | Amiga hard disk SPI MISO (opt.) | GPIO4_C4 | free |
| 7 | B12 | GPIO4_C5 | Amiga hard disk attention (opt.) | GPIO3_A5 | video data 4 |
| 8 | A12 | GPIO4_A6 | **SPI CS** | GPIO3_A4 | video data 3 |
| 9 | D14 | GPIO4_B0 | **SPI MISO** | GPIO3_C2 | video data 14 |
| 10 | C13 | GPIO4_B2 | **SPI MOSI** | GPIO3_C1 | video data 13 |
| 11 | D13 | GPIO4_B3 | **SPI CLK** | GPIO3_C3 | video data 15 |
| 12 | A10 | GPIO4_C0 | free | GPIO3_B2 | video data 8 |
| 13 | E10 | GPIO0_C6 | Amiga hard disk SPI CS (opt.) | GPIO3_B1 | video data 7 |
| 14 | C17 | GPIO0_D1 | debug console TX | GPIO0_D1 | debug console TX |
| 15 | A15 | GPIO0_D0 | debug console RX | GPIO0_D0 | debug console RX |
| 16 | B10 | GPIO4_A7 | free | GPIO3_A6 | video clock |
| 17 | D16 | GPIO0_C7 | free | GPIO3_B0 | video data 6 |
| 18 | B15 | GPIO3_C7 | video data 1 | GPIO4_C6 | **SPI CS** |
| 19 | B9 | GPIO3_D0 | video data 2 | GPIO4_C5 | **SPI MISO** |
| 20 | A9 | GPIO3_D2 | video data 4 | GPIO4_C3 | **SPI MOSI** |
| 21 | A8 | GPIO3_D1 | video data 3 | GPIO4_C2 | **SPI CLK** |
| 22 | C14 | GPIO0_C3 | free | GPIO3_C5 | free |
| 23 | A14 | GPIO3_D4 | video data 6 | GPIO3_A1 | video data 0 |
| 24 | B14 | GPIO3_D3 | video data 5 | GPIO3_A2 | video data 1 |
| 25 | A13 | GPIO3_C6 | video data 0 | GPIO3_A3 | video data 2 |
| 26 | C9 | GPIO0_C2 | free | GPIO3_A7 | video data 5 |
| 27 | D15 | GPIO0_B7 | free | GPIO3_C4 | free |

- SPI: Radxa `spi3` M0, Luckfox `spi3` M1; both appear as `/dev/spidev3.0`.
- Picture (FPGA-picture mode only, "HDMI outputs"): Radxa 8-bit BT.656 (`rockchip/cm3/`), Luckfox 16-bit
  BT1120 (`rockchip/boot_dtb/`).  With the Radxa's own HDMI port in use the nine video pads are plain
  GPIO inputs: the module drives none of those FPGA pins.
- All pads are 3.3 V.  BCM14/15 are the module's debug console; the FPGA never drives them.
- **Each module needs its own bitstreams** (`radxacm3` builds for the Radxa): a bitstream for the
  other module drives SPI MISO on a line that is a module output.

### Bridge SPI protocol (`rk_bridge`, mode 0, MSB first)

| cmd | frame | meaning |
|---|---|---|
| `01` | cmd, dummy, status bytes | 'M' 'e' ver flags seq lba[4] rxcnt[2] txfree[2] sdcmds lastcmd ctrl ...; byte 51 = core capabilities (b7 = 1 valid, b0 = 1 the Linux picture receiver; 0 in older bitstreams); byte 52 = core id (1 MEGA65, 2 C64, 3 Amiga, 4 VIXEN-32, 5 X16) |
| `10` | cmd, 512 bytes | data for the pending SD read |
| `11` | cmd, dummy, 512 bytes | captured SD write block |
| `12` | cmd | write consumed: release card busy |
| `13` | cmd | pending read past the end of the card: data-error token (out of range) |
| `14` / `15` | prefetch slot, count, LBA, data / invalidate | SD read cache (16 slots in the FPGA) |
| `16` | cmd | refuse the pending write (X16 interface version 4 and later) |
| `20` | cmd, N bytes | to the MEGA65 serial monitor |
| `21` | cmd, dummy, N bytes | from the monitor's TX FIFO (16 KiB) |
| `30` | cmd, ctrl, joyA, joyB, col0..8 [, 4 POT bytes] | ctrl b0 reset, b1 RESTORE, b2 CAPS, b4/b5 cursor up/left, b6 hide the J12 card, b7 Ethernet remote control |
| `40` / `41` | frame out / in | Ethernet (MEGA65 MAC ↔ module) |
| `50` | cmd, len_hi, len_lo, data, 2 pads | configuration flash pass-through (MEGA65, C64 and X16 cores; X16 builds before "t3g": not) |
| `60` | cmd, addr[4], `A5` | reboot the FPGA into the bitstream at that flash address |
| `70` | cmd, sel | VIDEO: b0 the module's picture instead of the core's, b1 capture edge |
| `90` | cmd, len_hi, len_lo, payload | X16 core mailbox (ROM, keys, mouse, RTC, pads, NVRAM, RAM write, peek) |

The link runs at up to 49.5 MHz on the Radxa (`M65IO_HZ=50000000` with the 5 ns receive sample delay)
and 33 MHz on the Luckfox.  m65io tests the link at start and steps down to the fastest clean rate.

## Replicate on a new Radxa module

`<module>` is the module's address.  Commands marked "(module)" run there as root; the rest on the PC.

1. **PC.**  Linux with git, python3 with Pillow (`python3-pil`, for `scripts/m65shot.py`), ssh, `dtc`
   (device-tree-compiler), `rkdeveloptool`, Vivado 2025.2.1, exomizer and libpng headers (for the
   MEGA65 build), and for the browser viewer `ffmpeg` and `arecord`.
   ```
   git clone https://github.com/beniacm/mega65-k325t-cm4.git mega65 && cd mega65
   git clone -b radxacm3 https://github.com/beniacm/mega65-core-k325t-cm4.git mega65-core
   git clone https://github.com/beniacm/x16-k325t.git x16-k325t
   ```
   Check out the commits of the known-good set.  `mega65-core/` and `x16-k325t/` are separate
   repositories inside this one's directory (git-ignored here).
2. **Bitstreams.**  MEGA65, slot 0 build with the 54 MHz CPU mode (meets timing):
   ```
   K325T_CPU_HZ=54000000 K325T_CLKSW=1 K325T_IMPL=extratiming K325T_PLACE=ExtraPostPlacementOpt \
     K325T_THREADS=4 scripts/build.sh qmtech-k325t-cm4-radxacm3
   ```
   → `mega65-core/bin/qmtech-k325t-cm4-radxacm3.bit`; without the variables the build has the 40.5 MHz
   clock only.  `K325T_CPU_HZ=81000000` instead gives the 81 MHz CPU mode of the known-good set, an
   overclock that fails static timing at 81 MHz (the core fork's README, "81 MHz turbo").  The Radxa build has no module picture (`K325T_LINUXFB=1` puts it back, for
   `M65_HDMI=fpga`); the core fork's README gives the pinned commands of the slot 0 bitstreams (the
   54 MHz one is repeated bit for bit).  Check the timing summary: the 54 MHz clock (`cpu54`) has little slack; if a build
   misses it, try another `K325T_PLACE` (the core fork's README); at 81 MHz only `cpu81` fails.  The card's 13 system files, in
   `mega65-core`: `make freezer_files sdcard-files/BANNER.M65 sdcard-files/ONBOARD.M65`
   (→ `mega65-core/sdcard-files/*.M65`); then build the patched freezer as in
   `patches/freezer/README.md` and copy it over `sdcard-files/FREEZER.M65`.  X16: as described
   in the x16-k325t repository.  Optional C64: `K325T/build.sh radxacm3` in `c64mega65-k325t-cm4`.
3. **Module OS.**  Radxa's Debian 12 image `radxa-cm3-rpi-cm4-io_bookworm_kde_r2`: check the
   download `radxa-cm3-rpi-cm4-io_bookworm_kde_r2.output_512.img.xz` against Radxa's `r2.sha512sum`
   (it covers the `.xz`), unpack it fresh (`xz -dk`), and write it to the eMMC with the module in
   maskrom on the carrier's mini-USB port (USB 2207:350a); rkdeveloptool needs root:
   ```
   sudo rkdeveloptool db rk356x_spl_loader_ddr1056_v1.10.111.bin
   sudo rkdeveloptool wl 0 radxa-cm3-rpi-cm4-io_bookworm_kde_r2.output_512.img
   sudo rkdeveloptool rd
   ```
   Then unplug the mini-USB cable: the carrier's USB-A ports work only without it.  The way in is
   the wired LAN (`end1`, DHCP: the address is in the router's client list; give the module a fixed
   lease there).  adb does not work on
   this carrier; a module on WiFi only is not supported.  First boot: ssh as `radxa` (password
   `radxa`; the image starts ssh when no display is connected), `sudo -i`, then:
   ```
   mkdir -p -m 700 /root/.ssh && cat >> /root/.ssh/authorized_keys   # paste the PC's public key
   hostnamectl set-hostname <name>      # one name per module (the image's name is the same on all)
   systemctl enable ssh && systemctl set-default multi-user.target
   nmcli radio wifi off
   ```
   Once `ssh root@<module>` works with the key: `passwd -l radxa; passwd -l rock` (module).
4. **Set-up script.**  Accept the module's host key once (`ssh root@<module> true`; the script runs
   ssh in batch mode), then:
   ```
   M65_SPI_RSD=5 M65IO_HZ=50000000 rockchip/deploy/setup_rockchip.sh install root@<module>
   ```
   Add `M65_PLUG_HOST=<PC>:4530` for the smart-plug power-off (see "Power-off"), and `M65_HDMI=fpga`
   for the one-HDMI setup ("HDMI outputs"; default: the module's own HDMI port shows Linux).  It
   installs the overlays, packages, daemons, units, the IDE files and `/root/m65/m65d.env` (from
   `rockchip/m65d.env.example`, only if there is none); the module needs internet access for the
   packages.  m65io starts only with a card: with an SD card in the module's slot set `M65_CARD` now
   (step 8), without one create an empty card image (module: `truncate -s 8G /root/m65/card.img`;
   step 8 formats it).  Reboot the module.  Re-running `install` is safe; it
   never touches card images, ROMs, NVRAM or bitstreams, and in an existing m65d.env it changes only
   the lines named here.
5. **First bitstream over JTAG** (volatile).  Copy the bitstreams to `/root/m65/bit/` first (module:
   `mkdir -p /root/m65/bit`).
   - Xilinx cable on the PC: `scripts/jtag/setup_jtag_udev.sh` once, then
     `scripts/program.sh mega65-core/bin/qmtech-k325t-cm4-radxacm3.bit`.
   - Xilinx cable on a carrier USB-A port, loaded from the module: `install` with
     `M65_JTAG_FW=<Vivado>/data/xicom/xusb_xp2.hex` (Xilinx's cable firmware, not in this repository),
     then (module) `python3 /root/m65/m65jtag.py load /root/m65/bit/qmtech-k325t-cm4-radxacm3.bit`
     ("Cores loaded over JTAG from the module").
   - Digilent (FT2232) cable on a carrier USB-A port, loaded from the module: (module) `apt install
     openfpgaloader`, then the same `python3 /root/m65/m65jtag.py load ...` (it runs `openFPGALoader -c
     digilent`); by hand: `openFPGALoader -c digilent --detect` (idcode 0x3651093, xc7k325t), then
     `openFPGALoader -c digilent /root/m65/bit/qmtech-k325t-cm4-radxacm3.bit`.
   Then `M65_HOST=<module> scripts/m65ctl.py status`: `link_verified=1`.  `linktest.py` (module, m65d
   stopped) proves the four SPI lines BCM8-11 at each rate; the other CM4 lines are not tested by it.
6. **Flash** (module), while the MEGA65 or the X16 core runs (both pass the flash through; X16
   builds before "t3g" did not).
   ```
   python3 /root/m65/m65flash.py backup /root/m65/backup/flash_orig.bin
   python3 /root/m65/m65flash.py write 0 /root/m65/bit/qmtech-k325t-cm4-radxacm3.bit
   python3 /root/m65/m65flash.py write 1 /root/m65/bit/x16_k325t_radxacm3.bit
   ```
   `write` erases only the 64 KB sectors it programs: old bytes behind a shorter image stay (they are
   never loaded).  Then `M65_SLOT1=x16` in `/root/m65/m65d.env`.  From now on the module and the
   flash are enough; power-on loads the MEGA65 from slot 0.
7. **ROM files** (module): `/root/m65/x16/rom.bin` = `rom.bin` of the X16 ROM release R49 (262,144
   bytes, md5 c3b8d740e5d0260ebc35ff9f28d81cd0).  The MEGA65 ROM goes onto the
   card (next step); build it on the PC with `scripts/make_rom.sh` ("MEGA65 ROM").
8. **SD card** in the module's slot: `M65_CARD=/dev/disk/by-path/platform-fe2b0000.mmc` in m65d.env,
   `sh /root/m65/m65d_restart.sh` (module).  Partition it with the MEGA65's FDISK (this erases the
   whole card, an X16 partition included), fill it, then add the X16 partition: see "SD card".
   Without an SD card: format the image from step 4 (at least 4 GiB) with FDISK and fill it on the
   PC; read the screen between the steps (`scripts/m65shot.py --text`):
   ```
   M65_HOST=<module> scripts/m65ctl.py utilmenu
   M65_HOST=<module> scripts/m65ctl.py type 2                      # FDISK: card 0 with the image's size
   M65_HOST=<module> scripts/m65ctl.py type 0
   M65_HOST=<module> scripts/m65ctl.py typecase 'DELETE EVERYTHING\n'
   ssh root@<module> sh /root/m65/m65d_stop.sh
   ssh root@<module> tar -C /root/m65 -Scf - card.img | tar -xSf -
   scripts/sd_populate.sh card.img
   tar -Scf - card.img | ssh root@<module> 'tar -C /root/m65 --no-same-owner -xSf - && sh /root/m65/m65d_restart.sh'
   M65_HOST=<module> scripts/m65ctl.py reset                       # BASIC 65
   ```
   Make each module's card this way: a copied card also copies the MEGA65's settings (card LBA 1,
   with its Ethernet MAC address).
9. **First start checks.**  Reboot the module, then:
   ```
   rockchip/deploy/setup_rockchip.sh check root@<module>     # "matches the repo"; info lines for your data
   M65_HOST=<module> scripts/m65ctl.py status                 # bridge magic, img=, spi_hz=
   M65_HOST=<module> scripts/m65ctl.py core                   # core=mega65 slot1=x16
   M65_HOST=<module> scripts/m65ctl.py core slot1             # the X16 starts (ROM loaded by m65d)
   M65_HOST=<module> scripts/m65ctl.py x16state               # input = at the READY prompt
   M65_HOST=<module> scripts/m65ctl.py core mega65
   ```
   After a cold power-on the BASIC banner can show `NO-RTC-2000`: m65d sets the clock once NTP has
   synchronised, which can be after the boot reset; `DT$` and `TI$` are right from then on.
10. **Browser viewer** on the PC with the capture dongle: `scripts/m65web.py --bind <PC>:8770 --m65
    <module> [--x16-rom FILE]` ("Browser viewer").

Optional on the module: `apt install evtest ethtool xxd wget libdrm-tests`; cc65 with
`rockchip/deploy/build_tools.sh` (run on the module); llvm-mos ("Cross-development").

## Module software

| file (rockchip/) | role |
|---|---|
| `m65io.c` | C daemon: SD sectors (card device or image), serial monitor on TCP 4510, Ethernet bridge, SPI rate; built on the module by `m65io.service` |
| `m65d.py` | control daemon: USB input, scripted input, cores, picture, RTC, power-off, X16 ROM / NVRAM / card; control on TCP 4511 |
| `m65input.py` | USB keyboards, pads and mice (evdev, hot-plug, exclusive grab); imported by m65d |
| `m65kbdmap.py` | the keyboard map picture (Ctrl+Alt+K); `--out FILE.png` works on a PC |
| `cm3/pads.py` | read-only state of the nine BT.656 pads (function, direction, bias); used by `check` |
| `m65x16.py`, `m65x16card.py`, `x16/x16part.py` | X16 core: bridge mailbox, card file operations, partition tool |
| `m65zxn.py`, `zxnkeys.py`, `m65zxncard.py` | Next-compatible core: m65d's commands and frames, PS/2 key / mouse / pad translation, card image file operations |
| `m65esp.py` | Next-compatible core, network builds: the ESP8266 AT modem on m65io's monitor pipe (started by m65d) |
| `m65zxnlib.py`, `m65zxncat.py` | the modem's library: a folder of game files and online catalogues, served to the Next's `zxdb-dl` app |
| `lxshell/` | the Amiga core's menu, run on the module for Linux-menu bitstreams |
| `m65flash.py` | configuration flash: `id`, `read`, `backup`, `write`, `verify`, `boot` |
| `m65jtag.py`, `m65cores.py`, `cores.conf.example` | JTAG cores: SRAM loader for the cable on the module's USB port; the core registry (`/root/m65/cores.conf`) |
| `m65_bootreset.py` | once per boot: reset the core when the card is served |
| `m65d_restart.sh`, `m65d_stop.sh` | restart / stop both daemons |
| `m65d.service`, `m65io.service`, `m65-bootreset.service` | systemd units (m65d runs SCHED_FIFO with the performance governor) |
| `m65d.env.example` | every setting, commented; installed as `/root/m65/m65d.env` |
| `deploy/setup_rockchip.sh` | `check`, `install`, `stage DIR` |
| `linktest.py`, `input_selftest.py`, `input_bench.py`, `uinput_test.py`, `usbtest.sh` | link, input and USB tests (module).  `linktest.py` counts exactly only with m65d stopped (`systemctl stop m65d`): a running m65d rewrites the INPUT register itself, which shows as an occasional "ctrl round-trip" mismatch at any rate.  "magic/version errors" is the link figure. |
| `cm3/`, `boot_dtb/`, `deploy/config.txt` | Radxa overlays; Luckfox boot image and config |

Logs and stats are in RAM: `/run/m65/m65d.log`, `/run/m65/m65io.log` (the previous run as `.1`),
`/run/m65io.stats`; links in `/root/m65`.  Nothing on the module writes to the eMMC continuously.
Stream a log to the PC to keep it: `ssh root@<module> tail -F /run/m65/m65d.log > m65d.log`.

## m65d control commands

`scripts/m65ctl.py <command>` sends one line to m65d (TCP 4511) and prints the reply (`ok ...` /
`err ...`); `scripts/m65ctl.py mon <cmd>` talks to the MEGA65 serial monitor (TCP 4510).  The host is
`$M65_HOST` (required: `export M65_HOST=<module>`).

**No authentication.**  m65d (TCP 4511) and m65io (TCP 4510) listen on all of the module's addresses:
anyone who reaches them can type, read and write the machine's memory, switch and load cores, change
card files and shut the module down.  Run the rig on a trusted LAN only.  The modem of the
Next-compatible core opens a further port only while a Next program runs a server (Network, below).

| command | does |
|---|---|
| `status`, `temps` | bridge status + m65io counters; module and FPGA temperatures |
| `core [mega65\|slot1\|c64\|amiga\|x16\|toggle\|NAME]` | show or switch the core; a request during a switch or a JTAG load is queued; `NAME` = a registry core |
| `cores` | the core registry, a JTAG load in progress and the last outcome (JSON; `m65ctl.py cores` prints a table) |
| `reset`, `hold_reset 0\|1` | CPU reset |
| `utilmenu` | MEGA65 boot utility menu (CONFIGURE, FDISK+FORMAT, KEYBOARD TEST): ALT held 6 s around a reset |
| `type <text>`, `typecase <text>` | type text (`\n` = RETURN); `typecase` types capitals with SHIFT |
| `key <NAME> [ms]`, `keys c0 .. c8 [dd]` | tap a key; hold a raw matrix state (9 hex columns, optional 10th: `10` up, `20` left) |
| `pckeys <code,...>` | X16 and the Next-compatible core: the PC keys held, Linux key codes in press order |
| `joy <a> <b>`, `joyswap` | joystick bits (b0 up b1 down b2 left b3 right b4 fire); swap ports |
| `mouse <dx> <dy> [btn] [wheel]`, `mouse off`, `pots ...` | mouse (1351, Amiga mouse, X16 or Next PS/2; wheel: the Next); raw POT values |
| `restore 0\|1`, `capslock 0\|1` | RESTORE, CAPS LOCK |
| `sd [auto\|image]` | MEGA65 SD buses: J12 card used when present, or bus 0 only; reply: mode, J12 card detect, bus in use |
| `ethremote [on\|off]` | the MEGA65's DIP switch 2 (Ethernet remote control) |
| `view linux\|mega65\|core\|toggle`, `view rise\|fall\|diag` | keyboard and mouse to Linux or the core (FPGA-picture mode: the HDMI picture too); capture edge; receiver state |
| `kbdmap [on\|off\|toggle\|pc\|mega65]` | keyboard map on the Linux screen |
| `rtc`, `poweroff` | set the MEGA65 clock now; safe power-off |
| `inputs`, `keylog`, `latency [reset]` | live USB input state; last key events; event → SPI latency |
| `amiga [status\|import\|screen]` | Amiga Linux menu: state; import Kickstarts / ADFs from the card; menu text as JSON |
| `x16card ls\|df\|get\|put\|rm\|mkdir ...` | files on the X16's card |
| `x16prg NAME [run]` | a PRG from `/run/m65/upload` straight into the X16's RAM |
| `x16peek ADDR [N]`, `x16state`, `x16keylog` | X16 low RAM; machine state (`input`, `running`, `halted`, `reset`, `norom`, `unknown`); last 32 key numbers |
| `x16 status\|speed ...\|cpu ...` | X16 builds with the speed / CPU options: see "CPU speed and CPU select" below |
| `zxn status\|nmi\|drive\|soft_reset\|hard_reset\|5060\|turbo\|expbus_on\|expbus_off\|kbd_reset` | Next-compatible core: its STATUS decoded; its buttons and function keys (`hard_reset` reloads the JTAG core: no key does it on this board) |
| `zxncard ls\|df\|get\|put\|rm\|mkdir ...` | files on the Next-compatible core's card image (a write restarts a running core) |
| `caps` | what this m65d supports (read by the viewer), and `hdmi=own\|fpga` |

## Keyboard, gamepads, mouse

USB keyboards, mice and pads on the carrier's ports are read by `m65input.py` (exclusive grab,
hot-plug) and ORed with scripted input.  The keys are positional on the MEGA65 and C64:

| PC key | MEGA65 | | PC key | MEGA65 |
|---|---|---|---|---|
| Esc | RUN/STOP | | PgUp | RESTORE |
| Backspace, Del | INST/DEL | | Insert | INST (SHIFT+DEL) |
| Home | CLR/HOME | | End | ↑ (up-arrow) |
| PgDn | £ | | PrtSc | HELP |
| CapsLock | CAPS LOCK (latching) | | ScrollLock | NO SCROLL |
| Ctrl / Alt / Win | CTRL / ALT / MEGA | | Tab | TAB |
| F1/3/5/7/9/11 | same | | F2/4/6/8/10/12 | SHIFT + odd F-key |
| cursor keys | cursor; up/left as the MEGA65's dedicated keys | | keypad | digits, + - * / . RETURN |
| `` ` `` - = [ ] ; ' \ | ← + - @ * : ; = | | letters, digits, , . / | positional |

Hotkeys (Ctrl+Alt+key; not passed to the core):

| keys | `m65ctl` | |
|---|---|---|
| Ctrl+Alt+F1 / F2 / F12 | `core mega65` / `core slot1` / `core toggle` | switch cores |
| Ctrl+Alt+F3 … F8 | `core NAME` | start a JTAG core (reloads it when it runs) |
| Ctrl+Alt+Del | `reset` | reset the running core |
| Ctrl+Alt+Insert | `view toggle` | keyboard and mouse: Linux ⇄ the core (FPGA-picture mode: the picture too) |
| Ctrl+Alt+K | `kbdmap toggle` | keyboard map on the Linux screen: one picture, the other, off |
| Ctrl+Alt+J | `joyswap` | swap joystick ports |
| Ctrl+Alt+End | `poweroff` | safe power-off |
| Ctrl+Alt+T | `x16 speed next` | X16 core only: the next CPU speed step |
| Ctrl+Alt+Shift+C | `x16 cpu toggle reset` | X16 core only: the other CPU, with a machine reset |

Ctrl+Alt+F3, F4, … F8 are the JTAG cores marked `@main` in `cores.conf`, in file order; a key without
such a core does nothing.  The keyboard map (Ctrl+Alt+K) does not list Ctrl+Alt+T and Ctrl+Alt+Shift+C.  After a hotkey, CTRL and ALT stay out of the matrix until both are released.  Cursor up/left reach
the MEGA65 both as its dedicated keys and as RIGHT SHIFT + DOWN/RIGHT in the matrix.  On the Amiga
core the map follows the menu's keyboard mode; on the X16 core the keys go to the core as PC key
numbers.

Pads: the first pad is joystick port 2, the second port 1 (a pad keeps its port while connected).
D-pad, hat or left stick give directions; A/B/X/Y, shoulders and triggers fire; Start = SPACE,
Select = RETURN, Mode = RUN/STOP.  On the X16 up to four pads are SNES pads.  The vendor kernel has
no `xpad`, `hid-sony` or `hid-nintendo`: X-input pads, DS3 and Switch Pro pads are not seen.

Mouse: a 1351 on port 2 (MEGA65, C64; movement rate-limited like a real 1351), an Amiga mouse on
port 1 (Amiga, VIXEN-32), a PS/2 mouse on the X16, the Kempston mouse with its wheel on the Next
(at most 100 counts per axis in 20 ms: its 8-bit counters never wrap for a program reading once per frame).

Latency from a USB event to the INPUT register: p50 0.46 ms, p99 0.7 ms (`m65ctl latency`,
`rockchip/input_bench.py`); the device's USB polling interval (up to 8 ms for office keyboards)
dominates.

## Browser viewer (`scripts/m65web.py`)

For the PC that has the HDMI capture dongle:
`scripts/m65web.py --bind <PC LAN address>:8770 --m65 <module> [--x16-rom FILE]`.
It serves one page with the live picture, the sound, keyboard and mouse, and program / file
transfers, for the MEGA65 core, the X16 core and the Next-compatible core (its views: "Cores"). It needs only the Python standard library, plus
`ffmpeg` and `arecord`. File transfers also need the mega65-tools (`m65`, `mega65_ftp`) and `scp`.

- **The page follows the running core.** The server asks m65d `core`, `inputs` and `caps` every 2 s
  while a page is open or the capture runs, and every 10 s otherwise. Before `/state`, `/frame.*`
  and `/stream` answer, it asks again if the last answer is older than 2 s, so a core loaded behind
  the viewer's back (JTAG, a hotkey at the module) is seen by the next request. Title, buttons,
  help, on-screen keyboard and mouse line change with the core.
  - "MEGA65" / slot-1 buttons switch the core (each asks first); with an m65d that has the core
    registry, one button per registry core, JTAG cores included (progress and result in the status line).
  - "Linux picture" sends `view toggle`; "Key map on HDMI" sends `kbdmap toggle`. Both work only in
    cores that show the Linux picture. With the module's own HDMI port in use (caps `hdmi=own`) the
    first button reads "USB keys: Linux" and moves only the module's USB keyboard and mouse (every
    core); the key map button is hidden (the map is on the Linux screen, not in this capture).
  - While the FPGA reloads, m65d answers `core=None`: the page says "core switch in progress".
- **Picture:**
  - Each core has its own capture profile, and a core change re-opens the dongle: a short gap, and
    open `/stream` connections stay up.
    - MEGA65: 720x576@50 (`--size` / `--fps`).
    - X16: 640x480@60, the core's native mode, which the dongle offers.
    - `--profile CORE=WxH@FPS` overrides either.
  - The page always shows 4:3.
  - By default the dongle's uncompressed frames (YUYV 4:2:2) are compressed on the PC
    (`--jpegq 3`). `--source mjpeg` copies the dongle's own JPEG instead: no CPU load, but softer.
  - "Pixels: smooth / sharp" sets how the browser scales the picture.
- **Keyboard:** the page reports the held keys by position (`KeyboardEvent.code`). All keys are
  released when the page loses focus or stops reporting for 1.5 s. The browser keeps
  Ctrl+W / Ctrl+T / Ctrl+N / Alt+Tab for itself.
  - MEGA65 (and the other matrix cores): `keys ...` with the USB keyboard's table above
    (Page Up = RESTORE, Right Alt or Win = MEGA, Pause = HELP, Caps Lock latches CAPS LOCK).
  - X16: the PC keys themselves, in press order (`pckeys 42,2`; the X16 keyboard is a PC
    keyboard).
    - Pause/Break = RUN/STOP (Ctrl+C stops a program too); Esc = ESC, which does not stop a program;
      Scroll Lock = 40/80.
    - Bar buttons: RUN/STOP (Shift+click: RUN), 40/80, NMI (greyed out until the bitstream has
      it), Reset, Turbo and CPU (builds with the speed / CPU options; greyed out with a tooltip
      otherwise).
    - An m65d without `pckeys` gets `keys` with the keys that survive the MEGA65 matrix
      (modifiers one step ahead of their key). Some X16 keys (F2/F4/..., Caps Lock, AltGr,
      Page Up, Delete, Menu) are missing then; the status line says so.
- **On-screen keyboard** ("Keyboard" button). Two pictures per core, switched with the "Layout"
  button. Held keys light up, and every key can be clicked or touched. Clicked
  SHIFT / CTRL / MEGA / ALT stay down for the next key.
  - MEGA65: the shape of a tenkeyless PC keyboard, each key showing the MEGA65 key it sends; or
    the MEGA65's own keyboard, with the PC key for each key in blue.
    - The graphic characters on the key fronts (left: with MEGA, right: with SHIFT) come from the
      core's key tables (`matrix_to_ascii.vhdl`).
    - Their glyphs are read from the running machine's character ROM through the monitor port
      (`/chargen`).
  - X16: the PC keyboard, or the X16's own keyboard shape. Each key shows what the X16 KERNAL
    makes of it: legend, the graphic with ALT (left) and with SHIFT (right), the colours with
    CTRL / ALT on the digits, and the BASIC command of F1-F8.
    - All of this is read **at run time** from the ROM file given with `--x16-rom`: the keymap
      tables and the PETSCII character set.
    - The server keeps the ROM in memory and serves only the 1 KB character set (`/x16chargen`).
    - Without `--x16-rom` the keys show their PC caps.
    - No ROM data, font or keymap is stored in the script.
- **Mouse** ("Mouse" button: pointer lock on the picture; afterwards a click on the picture
  captures it again).
  - Esc or Ctrl+Alt+M releases the mouse. While the mouse is captured, Esc is not sent to the
    machine.
  - Movement is summed and sent at most 50 times a second as m65d `mouse dx dy b`: at most 255
    counts per axis each, and no movement is lost.
  - On the MEGA65 the mouse is a 1351 in port 2 (port 1 after joyswap). On the X16 it is the
    machine's PS/2 mouse (`MOUSE 1` in BASIC shows it). On the Next it is the Kempston mouse, one
    count per browser pixel, and the wheel turns its wheel.
  - Speed setting: 0.5x / 1x / 2x.
  - Touch: with Mouse on, a drag moves, a tap is the left button and a two-finger tap the right.
  - Buttons are released when the capture ends, the page loses focus, or reports stop for 1.5 s.
- **Programs and files** ("Files" button, or drop a file on the page).
  - Uploads go into `--spool` (default `m65web_spool/` next to the script; keep it out of git) and
    are never executed on the PC. At most `--max-upload` bytes (64 MB); the spool keeps the
    newest 40 files / 512 MB.
  - MEGA65, over the module's monitor port:
    - Run: `m65 -l tcp#<module>:4510 [-4] FILE`, then m65d types RUN. m65's own `-r` lost its RUN
      on this link.
    - SD card through `mega65_ftp`: copy, copy and mount (.D81), list, get, delete, mount.
      `mega65_ftp` switches to C64 mode for its helper and resets the MEGA65 afterwards; the page
      asks first.
    - If a program is in memory, `mega65_ftp` refuses to start. That check also protects a
      running flash utility, so the server never passes `-F`. The page offers "NEW and retry" or
      "Reset and retry" instead.
    - If it still refuses after a reset because the card starts a program by itself (AUTOBOOT,
      e.g. a menu system), the page names that cause: leave the program, then NEW and retry.
    - While a tool owns the monitor, the page's keys and mouse wait.
    - Before anything is typed into the MEGA65 (Run, C64-mode Run, paste text, NEW), the server
      reads its text screen through the monitor (VIC-IV registers, then screen RAM). If the last
      line with text is not READY. (a program runs, or the screen cannot be read), the page asks
      first. A job confirmed that way says it typed "into whatever was running".
  - X16: the card through m65d's `x16card` commands, with files copied by scp into the module's
    upload directory: copy, copy and run, list, get, delete. A write restarts a running X16.
    - "Run (into memory)" loads a PRG straight into RAM with `x16prg` (when caps say `x16prg=1`).
      The card is not touched.
    - READY check: before anything is typed, the server asks m65d `x16state`. It must say `input`
      (the screen editor waits for a line); otherwise the page asks first.
    - After "Copy to the card and run" the server waits for `input` after the restart, then types
      LOAD and RUN.
    - An m65d without `x16state`, or an X16 bitstream without the RAM peek (`x16state unknown`), gets
      the old blind typing, and the job message says so.
    - Card names with blanks are sent only to an m65d with `x16cardpath=rest`.
    - The X16 help has a "key log" button: the page's last key line, and the key numbers that
      reached the X16 (`x16keylog`).
  - Card names are shown as the card lists them: FAT short names like `911001~1.BIN`, long names,
    lower case. Downloads get a plain local name.
  - Both cores: paste text to be typed (m65d `type`), a PNG screenshot at the live size, a 10 s
    sound clip.
- **One owner of the dongle.** Only one program can open the capture device, so other tools take
  their pictures from the server while it runs:
  - `GET /frame.png` or `/frame.jpg`: a fresh frame, still 720x576 on every core so older tools
    keep working; `?size=native` for the live size, `?size=WxH` to scale.
  - Also `/audio.wav?s=N`, `/stream` and `/state` (JSON: core, live size, job, ...).
  - The capture starts on demand and is released 5 s after the last use.
  - A capture that runs but delivers no frame for 6 s is stopped and opened again (seen after a
    USB error of the dongle); `/state` counts these as `stalls`.
- **Card jobs and Reset.** Reset is never blocked: while a card tool owns the MEGA65 it stops the
  tool first (the job ends with "stopped by Reset").  A card job that resets the machine waits for
  READY; if the card boots the MEGA65 menu system it leaves the menu with `/` and types NEW first.
  - `POST /pause?s=N` releases the devices for N seconds, for a test that needs the raw device.
- **Security: no authentication.** For a trusted LAN only: bind it to a LAN address, never to a public interface.
  - Anyone who can reach the port can:
    - type on, reset and core-switch the machines, and move their mouse;
    - upload files (size-capped, into the spool), run any program on the MEGA65 or X16;
    - copy, overwrite and delete files on their SD cards. The MEGA65's system files are refused:
      `MEGA65.ROM`, `MEGA65.D81`, `*.M65`, `*.COR`, `*.BIT`;
    - with the power options: shut the module down, cut and restore the rig's power.
  - Nothing reaches a shell on the PC:
    - the tools get argument lists only;
    - file names are limited to letters, digits and `. _ -` (no paths, no leading `.` or `-`);
    - card paths are checked part by part;
    - only a fixed set of m65d commands is sent;
    - the power commands are the ones given on the command line; a request only picks on, off or cut.

## HDMI outputs

Where the module's own picture (Linux console, `/dev/fb0`) goes is chosen at install time
(`M65_HDMI` in m65d.env, applied to the boot configuration by `setup_rockchip.sh install`; reboot
after a change).  m65d follows what the module booted with (a DPI connector = FPGA picture, an HDMI
connector = own port) and reports it in `caps` as `hdmi=own|fpga`; it logs a mismatch with m65d.env.

- **Own HDMI port** (`M65_HDMI=own`, the Radxa default): the Radxa's HDMI port shows Linux; the
  carrier's HDMI output always shows the core.  Nothing is sent to the FPGA: the BT.656 overlay is off
  (kept as `/boot/dtbo/bt656-576p50.dtbo.disabled`) and its nine pads are GPIO inputs
  (`rockchip/cm3/pads.py`).  Ctrl+Alt+Insert / `view` moves only the USB keyboard and mouse between
  Linux and the core, on every core, and the focus stays where it is across a core switch.  The key
  map (Ctrl+Alt+K) is drawn centred on the Linux screen and stays up while you type on the core.
  With no display attached the connector reads `disconnected`; a display plugged in later is
  detected by the kernel (if no console appears, reboot with it attached).
- **FPGA picture** (`M65_HDMI=fpga`, the old one-HDMI setup; the Luckfox, which has no HDMI port,
  always): the module's picture can replace the core's on the carrier's HDMI output, and the
  keyboard follows it.  The receiver (`linux_fb`: a 720x576 RGB332 block RAM buffer switched in at
  the HDMI encoder; the core keeps running) is in bitstreams that report it in STATUS byte 51 (b0),
  and in older MEGA65 and X16 bitstreams (byte 51 = 0); m65d refuses the switch on the others.  The
  Radxa sends BT.656 576p50 on 9 lines (`rockchip/cm3/README.md`), the Luckfox BT1120 on 17
  (`rockchip/boot_dtb/README.md`).  With the Linux picture shown the core gets no keyboard or mouse;
  pads stay with the core.  `m65ctl view diag` shows the receiver's lock, lines, pixels per line and
  clock.  The module drives these lines in this mode: a bitstream without the receiver must keep
  those FPGA pins as inputs (m65d logs a warning when it sees one).

Switch (Radxa): `M65_HDMI=fpga rockchip/deploy/setup_rockchip.sh install root@<module>` (or `own`),
reboot, then `check`.  install keeps a dated copy of `/boot/extlinux/extlinux.conf` before it
regenerates it.

## SD card

The MEGA65 has two SD buses.  **Bus 0** is served by m65io from the module: the card in the module's
SD slot (`M65_CARD`, served whole, opened exclusively) or, when that is absent at start, the image
file `/root/m65/card.img` (card size = file size).  **Bus 1** is an optional microSD Pmod on J12;
HYPPO boots from it when a usable card answers, else from bus 0 (`m65ctl sd image` cuts it off).

The X16 core gets its own card: MBR entry `M65_X16_PART` of the same card, served as a window
(type `da`, which HYPPO, the freezer and the X16's DOS ignore), else `M65_X16_IMAGE`, else none.
The MEGA65's card is never served to the X16.

The Next-compatible core (id 6) gets the image file `M65_ZXN_IMAGE` (default
`/root/m65/zxnext/card.img`), read / write.  Any other core id m65io does not know gets no card: one
log line per bitstream start and the stats' `nocard_starts` / `nocard_rd` / `nocard_wr`.

Card layout on the reference rig (29.1 GiB card):

| MBR entry | type | sectors | content |
|---|---|---|---|
| 1 | `0c` FAT32 | 2048 .. 27265023 (13.0 GiB) | the MEGA65's files (made by FDISK, shrunk) |
| 3 | `da` | 27265024 .. 56877053 (14.1 GiB) | the X16's card: its own MBR + FAT32 at its sector 2048 |
| 2 | `41` | 56877054 .. 61071357 (2 GiB) | the MEGA65 system partition (freeze slots, settings) |

### Preparing a new card

1. **MEGA65 FDISK** (erases the whole card, X16 partition included): with the card served (step 8 of
   "Replicate"), `m65ctl utilmenu`, then `2` (FDISK+FORMAT), select card `0`, and
   `m65ctl typecase 'DELETE EVERYTHING\n'`.  FDISK writes the MBR, FAT32 and the type-41 system
   partition.  Its settings sector (card LBA 1) has long file names off; switch them on with
   CONFIGURE in the same utility menu.
2. **MEGA65 files** (module, daemons stopped: `sh /root/m65/m65d_stop.sh`; `fuser -v /dev/mmcblk1`
   must print nothing): mount `/dev/mmcblk1p1` with `-o shortname=winnt`, copy `MEGA65.ROM`,
   `mega65-core/sdcard-files/*.M65` and your files, `sync`, `umount`, `blockdev --flushbufs
   /dev/mmcblk1`.  Copy `MEGA65.ROM` and the `.M65` files first: HYPPO needs them contiguous.
   For an image file on the PC, `scripts/sd_populate.sh <card.img> [dir ...]` does the same; it copies
   everything in `sdimage/extra/`.
3. **X16 partition** (module, daemons still stopped).  `rockchip/x16/x16part.py` (installed as
   `/root/m65/x16/x16part.py`) changes only what it lists; every step is a dry run without
   `--apply`, and with `--apply` it saves each sector it changes into `--save DIR` first (`undo`
   restores them).
   ```
   cd /root/m65/x16; C=/dev/disk/by-path/platform-fe2b0000.mmc
   python3 -I x16part.py info $C            # "p1 must keep >= N sectors"
   fsck.vfat -n /dev/mmcblk1p1              # must be clean
   python3 -I x16part.py manifest $C p1 --out p1_before.txt
   python3 -I x16part.py shrink $C --p1-sectors <S>                         # dry run
   python3 -I x16part.py shrink $C --p1-sectors <S> --save save_card --apply
   python3 -I x16part.py addp3 $C --save save_card --apply
   blockdev --rereadpt /dev/mmcblk1
   python3 -I x16part.py format $C --save save_card --apply
   python3 -I x16part.py fill $C <files ...> --apply
   python3 -I x16part.py manifest $C p1 --out p1_after.txt && cmp p1_before.txt p1_after.txt
   ```
   `<S>` = the new size of p1 in sectors: at least what `info` names; a multiple of 2048 keeps the
   partitions 1 MiB aligned (the rig uses 27262976 = 13 GiB).  `shrink` moves no data; it marks the FAT entries past the new end as bad
   clusters so the MEGA65 never allocates there.  `addp3` places entry 3 from the first 1 MiB
   boundary after p1 to the sector before p2.  Then set `M65_X16_PART=3` in m65d.env and
   `sh /root/m65/m65d_restart.sh`.  Running FDISK again later erases the X16 card.
4. **Later changes** while the daemons run: MEGA65 files with `mega65_ftp` or the viewer's Files
   panel, X16 files with `m65ctl x16card ...` (a write restarts a running X16).  Never mount the
   card while m65io serves it.

A write the bridge cannot prove clean is not served (link verified, the STATUS frame read twice,
the block read twice, boot signatures on sector 0 and partition starts); `m65ctl status` counts
refusals in `wr_refused` and errors in `wr_err`.  m65io's writes reach the card within 0.1 s
(`fdatasync` after a burst).  `M65_CARD` is chosen at start only; to switch, edit m65d.env and
restart the daemons.

### MEGA65 tools over the network

The [mega65-tools](https://github.com/MEGA65/mega65-tools) reach the board like a real MEGA65:
- Serial monitor over TCP (no setting needed; switches the MEGA65 to C64 mode for its helper):
  `mega65_ftp -l tcp#<module>:4510 -c "dir" -c "exit"`, `m65 -l tcp#<module>:4510 ...`.
- Ethernet (the MEGA65 MAC is bridged to the LAN by m65io; the PC needs IPv6 on that interface):
  `m65ctl ethremote on` (or `M65_ETHREMOTE=on`), then SHIFT + £ on the MEGA65 (USB: Shift + Page Down)
  after every reset, with `ETHLOAD.M65` on the card; then `etherload --discover`,
  `mega65_ftp -e -c "dir" -c "exit"`.  The module itself cannot reach the MEGA65 over Ethernet.

### Updating the Filehost collection on the card

`scripts/m65filehost.py` keeps the MEGA65 software from the public
[Filehost](https://files.mega65.org) on the MEGA65's card up to date.  It runs again at any time.
Python standard library only; `7z` is needed only for non-zip archives.  It needs mega65-tools'
`mega65_ftp` (`--ftp` or `M65_FTP`) and root ssh to the module.

```
export M65_FILEHOST_STATE=<state folder> M65_HOST=<module> M65_FTP=<mega65_ftp>
scripts/m65filehost.py plan             # listing -> new / newer version / removed entries, downloads
scripts/m65filehost.py fetch            # download, unpack, lay out (only what the plan needs)
scripts/m65filehost.py apply --dry-run  # the card's adds / replacements / left files
scripts/m65filehost.py apply            # write them (mega65_ftp), then CATALOG.TXT
scripts/m65filehost.py verify           # read back the manifest's files (--sample N)
```

`status [--host]` summarises the state and the card.  `scan --host` prints the card's directory.
`import --from DIR` starts a state from a one-shot catalogue folder.  `adopt --host` records the
catalogue files already on a card in that card's manifest; it writes only the local state.

- **State** (one folder): listing snapshots, details and version lists per entry, downloads
  (`dl/<entry>/<version>/`), unpacked trees, `layout.json` + `tree/` (the laid-out card files) and
  one manifest per card (`cards/vol-<FAT serial>.json`: path, bytes, sha256, entry, version, date).
  Every file is written atomically.  An interrupted `apply` leaves a journal, and the next `apply`
  resumes it.  There is a log per run in `logs/`.
- **Rules**: public entries only, no login.  The client names itself (`m65filehost/1.0`), requests are paced
  (0.6 s / 1 s), and the script stops on HTTP 403 / 429.  A first `fetch` from an empty state downloads the
  whole filtered collection (at most `--budget-mb` per run, default 1000 MB): run it rarely.  No ROM, core, bitstream, firmware or
  release-package entries, no alternate-core software, no PC programs, no documents.  From each
  entry only what the MEGA65 can use is laid out: mountable images, their data files, loose
  programs packed into a D81.  Names are ASCII upper case and at most 31 characters, so the
  freezer lists them.  An entry with several files gets its own folder under GAMES, DEMOS, APPS,
  GFX, MUSIC, DEV, UTILS or MISC.  Existing paths stay stable: a new version reuses its old names.
  Entries whose packages put files in the card root (MOS65, CMOS, SIMON65, SC65) and the intro
  collection are not updated automatically: `fetch` lists them for a review.
- **Card**: writes go through `mega65_ftp` only, which allocates every file contiguously as
  mounted images need.  Before every write batch the script checks that `sd image` answers
  `sd=image ... bus=0`.  After the run it sets `sd auto` (`--sd-after`).  The script reads the
  card read-only on the module, through the file m65io serves, with the daemons running.  It
  replaces or deletes a file only when the card's manifest lists it and its sha256 on the card
  is unchanged.  A file the user changed, or any other file, is left alone and reported.  System
  files (`MEGA65.ROM`, `MEGA65.D81`, `*.M65`, ...) are never written.  Files that are no longer
  wanted (older versions under another name, entries removed from the Filehost) stay on the card
  and are listed; `apply --delete` removes the unchanged ones.  After every batch the written
  files are read back (sha256, images contiguous).  After the run, all other files must have the
  same name, size, date and content as before.
- `CATALOG.TXT` in the card's root lists what the collection put on the card: title, version,
  date, author, category, one line of description, paths.  `apply` rewrites it.
- An image file instead of a card (`/root/m65/card.img`) works the same way: m65d's `img=` names it.
- Exit codes: 0 done, 1 error, 2 usage, 3 Filehost refused, 4 differences found, 5 rig not ready,
  130 interrupted.

## MEGA65 ROM

`scripts/make_rom.sh <910828.bin> <patch.zip>` → `sdimage/extra/MEGA65.ROM`:
- base: the original C65 ROM 910828 (SHA-1 `b63d970727a2b8da72a0a8e234f3c30a20cbcb26`), which you
  supply; 911001 does not work as a base;
- patch: Filehost "C65/MEGA65 Kernal ROM diff files - Stable" (920413,
  `https://files.mega65.org/files/other/920413_Sn7YEw.zip`).  The zip carries the patch twice (`.rdf`
  and `.bdf`); the ROM is accepted only if both give the same file.  Only the stable diff is used;
- `scripts/rom_rtcpatch.py` (applied by `make_rom.sh`) lets BASIC 65 read the RTC on this board id
  (`$D629 = $62`).  A ROM copied to a J12 card needs the same patch.

## Cores

### MEGA65 (`mega65-core-k325t-cm4`)

Targets `qmtech-k325t-cm4-radxacm3` (Radxa) and `qmtech-k325t-cm4` (Luckfox); board id `$62`, 40.5 MHz
CPU; the Radxa slot 0 build also runs the CPU at 54 MHz, or 81 MHz on the 40.5 / 81 MHz build
(overclock), on request (`POKE $D7E2,1`, `$FFD71F1` bit 1 or the freezer's CPU (F)REQ entry `54MHZ` /
`81MHZ`; `$FFD71F1` bit 6 reads 1 on the 81 MHz build; reset returns to 40.5 MHz; details, differences,
timing and test coverage in the core fork's README).  HYPPO on this target boots from the card only (no flash menu, no onboarding); the bitstream
pre-loads OpenROM for the boot utility menu (`K325T_CHIPRAM_PRELOAD = openrom`, the default).
Board-specific parts:
- **Attic RAM** in the DDR3: 8 MB after every reset (as a real MEGA65's HyperRAM), 64 MB after
  `POKE $BFFFFFC,64`; `PEEK($BFFFFFC)` reads 8 or 64.  Tests: `scripts/attic_test.py`,
  `scripts/attic_memtest_basic.sh`.
- **K325T extensions**, all off after every reset, switched with XCTL `$FFD71F0` / XCTL2 `$FFD71F1`;
  `$FFD71FD` reads the extension level:

  | bit | extension |
  |---|---|
  | XCTL 0 | 1 MB chip RAM (`$00000-$FFFFF` for CPU and DMA) |
  | XCTL 1 | raster DMA list at `$FFD71F4-7`, run every frame; jobs can wait for a raster line |
  | XCTL 2 | 64 KB colour RAM |
  | XCTL 3 | unpainted pixels show the screen colour |
  | XCTL 4 | RRB painting at 2 pixels per cycle |
  | XCTL 5 / 6 | RRB list mode v1 (per-row object lists) / v2+ (global object table, collisions) |
  | XCTL 7 | fast token path (with bit 4) |
  | XCTL2 0 | 4 px painting (with XCTL 4 and 7) |
  | XCTL2 1 | CPU at 54 MHz, or 81 MHz on the 40.5 / 81 MHz build (the same bit as `$D7E2` bit 0; slot 0 build) |
  | XCTL2 6 | read only: 1 = the turbo clock is 81 MHz |

  Details: `docs/rrb_list_mode.md`, `docs/rrb_gotox_hw.md`.  Tests: `scripts/chipram_test.py`,
  `scripts/colourram_test.py`, `scripts/rasterdma_test.py`, `scripts/rrb_list_test.py`,
  `scripts/rrb_stress.py`, `scripts/rrb_diag.py`; demos in `scripts/demos/`.
- **Ethernet**: the core's MAC through a virtual RMII PHY and the bridge to m65io, which bridges at
  layer 2 on the module's wired interface (`scripts/eth_test.py`).
- **RTC**: `soft_rtc.vhdl` at `$FFD7110-$FFD7116`, set by m65d from the module's NTP time (local time,
  `M65_TZ` at install, default Europe/Bratislava) when the core appears, hourly and on `m65ctl rtc`;
  only once NTP is synchronised.
- **Linux picture** receiver ("HDMI outputs").

### C64 (`c64mega65-k325t-cm4`)

C64MEGA65 V5.2 with DDR3 instead of HyperRAM, the bridge, keyboard and SD emulation: `K325T/build.sh
radxacm3` → `K325T/bin/c64_k325t_cm4_radxacm3.bit`.  REU up to 16 MB, 1351 mouse on port 2.  Files in
`/c64` on the MEGA65's FAT32 partition.  `scripts/c64_run.sh` loads a program and captures the screen.

### Amiga

An AExp port (not published).  m65d runs its menu on the module for the Linux-menu builds
(`rockchip/lxshell/`, menu data in `rockchip/lxshell/menus/`, installed to `/root/m65/menus/`).
The user supplies Kickstart ROMs and ADFs in `/root/m65/amiga/` (`m65ctl amiga import` copies them
from the card's `/amiga`); optional hard disk service with `M65_HDD=1` at install (`m65hdd.service`).
`M65_SLOT1=amiga`.

### X16-compatible (`x16-k325t`)

Core id 5; flash slot 1 with `M65_SLOT1=x16`.  m65d loads the ROM (`M65_X16_ROM`, default
`/root/m65/x16/rom.bin`) whenever the core waits for one, sets its clock at every machine start,
keeps its 64-byte NVRAM in `M65_X16_NVRAM` (written at most every 10 s, only when changed), and
shuts the module down on the machine's power-off request (`M65_X16_POWEROFF=poweroff`).  USB keys
go to the core as PC key numbers, pads as SNES pads, the mouse as PS/2 packets.  The card is the
X16 partition above.  `m65flash.py` works while this core runs.

**CPU speed and CPU select.**  Builds with the options (`X16_TURBO`, `X16_CPU816`; the x16-k325t
repository's `doc/x16_board.md`) run the CPU at 8 MHz and can be switched while they run: the turbo option
gives speed steps of 16 / 24 MHz and, depending on the build, 32 / 40 MHz; the 65C816 option gives the
65C816 next to the 65C02.  At every step VERA, the sound chips, the VIA timers, the clock and the card path
keep the real machine's speed: only the CPU and the memories are faster.  A machine reset returns to 8 MHz;
the CPU changes only at a machine reset (the choice is kept until the FPGA is loaded again).  Use 8 MHz to
check software for the real machine.
- `m65ctl x16 status`: options, CPU running (`cpu=`) and selected for the next reset (`next=`), speed step,
  MHz, the build's steps (`steps=?` until the first speed command has read them from the core).
- `m65ctl x16 speed <step>|<MHz>|max|min|next`: at once, e.g. `x16 speed 24`, `x16 speed max`.
- `m65ctl x16 cpu 02|816|toggle [reset]`: without `reset` the choice waits for the next reset; with it the
  machine is reset (the program in memory is lost) and m65ctl prints the status once the CPU runs.
- At the module's USB keyboard (X16 core only): Ctrl+Alt+T = the next speed step (wraps to 8 MHz),
  Ctrl+Alt+Shift+C = the other CPU with a reset.  The X16 sees neither key; the Ctrl / Alt / Shift held for
  the hotkey are released to it when the hotkey fires.
- The viewer: Turbo (the next step, shows the MHz) and CPU (asks first: it resets the machine).
- `m65ctl status` adds `x16cpu=` / `x16mhz=` on these builds.  Builds without an option answer "no option"
  and the viewer's buttons stay disabled.

### VERA-compatible extension, Second Reality X16, Another World

The MEGA65 core carries the X16's video chip VERA and a YM2151 as an extension, off after every
reset and switched on by XCTL2 bit 2 (`$FFD71F1`, read-modify-write); then VERA is at
`$DF20-$DF3F` (X16 order) and the YM2151 at `$DF40` / `$DF41`.  The picture is the VIC-IV's or
VERA's (VERA only in the NTSC raster); the sound is added to the MEGA65's.  Register map and
limits: `docs/k325t-vera65.md` in
[`beniacm/mega65-core-k325t-cm4`](https://github.com/beniacm/mega65-core-k325t-cm4).  Since tag
`rig-2026-12-11` (VERSION `$03` at `$DF46`) the extension also has TURBO (`$DF4B` bit 0, opt-in:
VERA at its own speed instead of the X16's bus timing; DMA fill 10.1 / 12.6 MB/s at 40.5 / 54 MHz,
X16-timed 1.93) and GEOMETRY (`$DF4C`: pixel-exact by default, optional 4:3 stretch); a machine
reset clears both (same document).

The demo Second Reality X16 runs on it with the MEGA65's CPU:
[`beniacm/2RX16`](https://github.com/beniacm/2RX16) (build and port notes in its `M65.md`).  It
needs the extension, 1 MB chip RAM (the loader switches it on), attic RAM and MEGA65 ROM 920413.
- Card: `REALITY.M65` (4.3 MB data) in the root of the MEGA65's FAT32 partition, and the disk image
  `2RX16M65.D81` (loader `2RX16` and self-test `M65TEST`) next to it, e.g. with
  `mega65_ftp -l tcp#<module>:4510 -c "put REALITY.M65" -c "put 2RX16M65.D81" -c "exit"`.
- Start in BASIC 65: `MOUNT "2RX16M65.D81"`, then `RUN "2RX16"`.  The loader switches to NTSC,
  loads `REALITY.M65` into attic RAM and starts the demo; at the end the machine restarts.
  `MOUNT "MEGA65.D81"` puts the usual disk back.  A core without the extension is refused with
  "NO VERA/YM EXTENSION IN THIS CORE".
- Self-test: `RUN "M65TEST"` from the same disk: one line per check (extension registers, VRAM,
  palette, frame and IRQ timing, PCM, YM2151, DMA, picture switch), then "ALL PASS" or the number
  of failures.

The X16 version of Another World runs on it the same way:
[`beniacm/anotherx16`](https://github.com/beniacm/anotherx16) (build, data file, controls and limits
in its `M65.md`).  It needs the extension, 1 MB chip RAM, attic RAM, MEGA65 ROM 920413 and the
game's data from your own copy of the MS-DOS version (`make TARGET=m65 blob` turns it into
`ANOTHER.M65`).
- Card: `ANOTHER.M65` in the root of the MEGA65's FAT32 partition, the disk image `AW65.D81` next to it.
- Start in BASIC 65: `MOUNT "AW65.D81"`, then `RUN "ANOTHER"`.  The loader switches the turbo access
  mode on where the core has it (VERSION `$03`) and runs X16-timed on older builds; RUN/STOP leaves
  the game (the machine restarts).

### Next-compatible core (`next-k325t`)

Core id 6, registry name `next`, a JTAG core only: it does not fit in the flash beside the MEGA65 and
the X16, so it is loaded into the FPGA from the module ("Cores loaded over JTAG from the module") and
is gone after a power cycle.
- **Needs:** the bitstream built from [`beniacm/next-k325t`](https://github.com/beniacm/next-k325t)
  (the Next's open-source FPGA sources, core 3.02.04, with this board's files; build and board notes
  there); a JTAG cable on a carrier USB-A port; and the card: an image file with the official system
  distribution that you build yourself from your own copy of it with that repository's card tool
  (`tools/zxn_card.py build <distribution dir> card.img --exclude TBBLUE.TBU`: FAT32, every file
  contiguous; without `TBBLUE.TBU`, as the firmware's updater would write a configuration flash that
  is not the core's).  Nothing of the distribution (firmware, system, ROMs) is in any of these
  repositories.
- **Install** (module): the bitstream in `/root/m65/bit/`, the card image as
  `/root/m65/zxnext/card.img` (`M65_ZXN_IMAGE`; m65io serves it to core 6 only, read / write), and in
  `/root/m65/cores.conf`:
  ```
  next  6  jtag:/root/m65/bit/next_k325t.bit  @main  Next-compatible core
  ```
- **Load:** `m65ctl.py core next` or the viewer's button; the firmware then boots the system from the
  card.  Back: `core mega65` (JPROGRAM over the cable: the FPGA loads flash slot 0) or `core x16`
  (the same, then on to slot 1).
- **Input:** USB keys go to the core's own PS/2 keyboard decoder as set-2 bytes, with its default
  keymap: Shift = CAPS SHIFT, Ctrl = SYMBOL SHIFT, Esc = BREAK, F4 reset, F9 / Left Win NMI, F10 /
  Right Win drive; Page Up and Caps Lock are keys there, never the MEGA65's RESTORE.  The mouse goes
  as PS/2 movement with the wheel (the Kempston mouse; rate-limited), pads as MD pads (two ports).
- **Commands:** `zxn status` (the core's STATUS decoded: 50 / 60 Hz, CPU speed, card commands,
  mailbox, reset counters), `zxn mouse [reset]` (the mouse movement sent to the core), `zxn nmi|drive|soft_reset|5060|turbo|expbus_on|expbus_off|kbd_reset`,
  `zxn hard_reset` (reloads the JTAG core: no key does it on this board); `type` / `key` with the
  machine's own keys (capitals with CAPS SHIFT, symbols with SYMBOL SHIFT); `pckeys`; `zxncard
  ls|df|get|put|rm|mkdir` for files in the card image (a write holds the core in reset and restarts
  it).
- **Viewer:** the picture 1:1 at 720x576 / 50 Hz or 720x480 / 60 Hz (it follows the core's 50/60
  bit), shown at 1x, 2x (default), 3x or Fit; the PC keys themselves (`pckeys`); the on-screen
  keyboard as a PC keyboard (each key with what the core makes of it) or as the Next's own keyboard
  (each key with its PC key); buttons NMI, Drive, Reset, Hard reset, 50/60, Turbo; Files: the card
  image (list, get, copy, delete, new folder).
- **Network** (bitstreams built with `ZXN_NET_ESP=1`, STATUS 51 b1): the core's ESP UART runs on the
  bridge's monitor UART (8N1 at the rate the core's software sets for 115,200 baud) and m65d keeps `rockchip/m65esp.py`, an ESP8266 AT-command modem,
  running on m65io's monitor pipe (TCP 4510) while the core runs.  The system's network software
  (espat driver, `.http`, `.tcpping`, the WiFi set-up program) then reaches the LAN and the internet
  through the module: joining a network always succeeds and stores nothing; single- and multi-connection
  TCP (AT+CIPMUX=1, link ids 0-4: Nexus's socket layer, its Catalog), UDP client links (Nexus's clock:
  NTP), AT+PING (timed as a TCP connection to port 80), the rate commands (AT+UART_CUR and AT+UART_DEF
  acknowledged), no TLS.  Server mode (AT+CIPSERVER, e.g.
  Nexus File Share): the module listens on its LAN address on the port the program asks for, only while
  the program has its server on, and accepts private addresses only; no password is added: **anyone on
  the LAN can reach what the Next program serves while it runs** (`M65_ZXN_ESP_SERVER=0`: server mode
  off).  `zxn status` shows `esp=on(pid ..)` and, while the modem listens, `esp_server=ADDR:PORT`; the
  viewer then shows the link "Served by the Next" (opened directly, not through the viewer).
  `zxn esp off|on` stops / starts it.  An AT trace (RAM only): `touch /dev/shm/m65esp.trace.on` before
  the core starts, then `/dev/shm/m65esp.trace`.
  `M65_ZXN_ESP=0` in m65d's environment: no modem.  While it runs, nothing else may write to TCP 4510:
  `m65ctl.py mon` refuses on core 6 (`--force`), m65d's `temps` and the viewer's character-set read
  skip the monitor.
  Tested on one board (December 2026): the system's `.http` fetching a 16 KB file from a LAN web server,
  byte-exact; other network programs (WiFi set-up, `.tcpping`, `.nxtp`, NXtel, terminals) untested.
  With the modem stopped (`zxn esp off`) `.http` creates an empty file and hangs until a soft reset.
  **Which core build:** the network build of `next-k325t` tag `rig-2026-12-12` (1 MB) has neither of
  the two network changes below; they are part of the network option (`ZXN_NET_ESP=1`) in
  `next-k325t` tag `rig-2026-12-16` (generics `NET_ESP_FLOW` and `NET_ESP_BAUD`, both 1 by default).
  - Receive flow control: without it the core pauses the modem only when the Next's software enables
    hardware flow control (the system's `.http` does not); when the software stops reading for a
    while, the core's 512-byte receive FIFO overflows and bytes are lost.  Seen on the board with the
    `rig-2026-12-12` design: `.http -r` writing a 2.7 MB download to the card arrived 233-352 KB short;
    downloads into memory up to 86 KB were exact.  Long downloads and downloads written to the card
    while they arrive need a core build with `NET_ESP_FLOW=1` (next-k325t tag `rig-2026-12-16`).
  - UART rate following: without it the bridge's bit rate is fixed at 115,200 baud; the modem
    acknowledges a rate command, but the link then breaks until the Next sets 115,200 again (`.http`
    does that at every start unless called with `-x`), so do not pick a higher rate in a program (e.g.
    `zxdb-dl`'s rate setting) on such a build.  Programs that raise the rate for a transfer (Nexus File
    Share) need a core build with `NET_ESP_BAUD=1` (next-k325t tag `rig-2026-12-16`).
  - RAM: Nexus 2.9 stops with "Not enough free memory" on the 1 MB machine; it needs a core build with
    `ZXN_RAM_KB=2048` (next-k325t tag `rig-2026-12-16`).  The multi-connection, UDP, server and
    passive receive modes (Nexus, its Catalog and File Share, GetIt II) were tested on the board with
    builds that have all three (2 MB, `NET_ESP_FLOW`, `NET_ESP_BAUD`); with the `rig-2026-12-12` build
    they are untested.
- **Library** (`rockchip/m65zxnlib.py`, `rockchip/m65zxncat.py`): when the folder
  `/root/m65/zxnext/library` exists when the modem starts, the modem answers the `zxdb-dl` app's API
  host itself (`API_HOST` in `m65zxncat.py`, port 80).  A search lists, in this order and as one list of
  9-line pages (the app shows 9 lines per page): the folder's matches, then ZXDB (through the ZXInfo
  API); duplicates once.  `M65_ZXN_LIBRARY_SOURCES` sets the sources and their order (default
  `local,zxdb`; also `pouet` and `remy`, the app's own service), `M65_ZXN_LIBRARY_ONLINE=0`
  the folder alone, `M65_ZXN_LIBRARY=<dir>` another folder, `=0` off.  Only titles that may be
  distributed are listed or fetched (ZXDB "Available" / "Never released - recovered", its public file
  trees).
  Online files are listed only when the Next can take them: a loadable format (`.tap .tzx .z80 .sna
  .snx .nex .dsk .trd .scl`, also as the one member of a zip), at most `M65_ZXN_LIBRARY_MAX_SIZE` bytes
  (default 163840: about the largest file proven with the app on another Next port; on this board with
  the `rig-2026-12-12` design (its J12-card build), library downloads up to 86 KB were checked); the size in a line is the exact size served
  (the app compares them).  A search page takes a few seconds (sizes of zipped files are probed, in
  parallel over the two ZXDB mirrors, at most one request per second per host); meanwhile the modem
  sends CR LF, which the app's `.http` skips, so its no-data time-out does not run out.  Ids and
  probed sizes are kept in RAM and in `/dev/shm/m65zxncat/state.json` (RAM); nothing is written to the
  module's flash except the folder's id index.  The folder: `.tap .tzx .z80 .sna .snx .nex .dsk .trd
  .scl .p .o`, also inside `.zip`; sub-folders allowed; names `Title (Year)(Publisher)[128K].tap` give
  title, year and machine, a sidecar `FILE.json` (`title`, `year`, `machine`, `publisher`, `keywords`,
  `filename`, `hidden`) overrides them; rescanned every 20 s.  Ids are kept in `.zxdb-dl-ids.json` in
  the folder, written only when a file without an id appears.  Check on the PC:
  `python3 rockchip/m65zxnlib.py DIR list`, `python3 rockchip/m65zxncat.py search TERM [PAGE] --library DIR`
  (network); `rockchip/m65zxncat_live.py` checks sizes and timing live (also through the modem path).
- **Limits:** JTAG only (no flash slot); the firmware's core updater cannot run; no module picture
  (Linux) in this bitstream.  Card writes from the module stop the machine (reset held) while they
  run.

## Flash slots and core switching

| slot | address | content |
|---|---|---|
| 0 | `0x000000` | MEGA65 core (loaded at power-on) |
| 1 | `0x800000` | 4 KB of `$FF`, then the X16, C64 or Amiga core (`M65_SLOT1`) |

`rockchip/m65flash.py write <slot> <file.bit>` erases, programs and verifies (slot 1 gets the 4 KB of
`$FF` in front, so HYPPO sees the slot as empty and never auto-starts it).  It needs a core with the
flash pass-through (MEGA65, C64 or X16).  Switching: from the MEGA65 through its monitor (`$D6C8-$D6CF`);
from the other cores through the bridge's reconfiguration command to slot 0, then on to slot 1 via
the MEGA65.  At power-on the module resets the MEGA65 once the card is served
(`m65-bootreset.service`).

## Cores loaded over JTAG from the module

With a JTAG cable on one of the carrier's USB-A ports, m65d loads further cores into the FPGA's
configuration memory (volatile; the flash slots stay as they are): a Xilinx Platform Cable USB II, or
a Digilent (FTDI FT2232) cable with the `openfpgaloader` package (`apt install openfpgaloader`; not
installed by the set-up script).

- **Registry** `/root/m65/cores.conf` (`M65_CORES`), one core per line, re-read when it changes:
  ```
  # NAME   ID  SOURCE                               [@main|@list]  TITLE
  next     6   jtag:/root/m65/bit/next_k325t.bit    @main          Next-compatible core
  m65test  1   jtag:/root/m65/bit/mega65_test.bit   @list          MEGA65 test build
  ```
  `ID` is the core id the bitstream's bridge reports (STATUS byte 52); `SOURCE` is `flash:0`,
  `flash:1` or `jtag:<file.bit>`.  The optional marker places the core in the viewer: `@main` = a
  button of its own, `@list` = an entry of the "Other cores" list; without it flash cores are buttons
  and JTAG cores list entries.  The flash cores (`mega65`, the `M65_SLOT1` core) are there without
  a line.  Adding a core = the bitstream in `/root/m65/bit/` and one line.
- **Use:** `m65ctl.py core next` (follows the load), `m65ctl.py cores` (a `main` / `list` column),
  the viewer's core buttons (the `@main` cores) and its "Other cores" list (the rest; the running core
  is shown selected there); the status line shows a load's progress and its result.  While a load
  runs m65d sends nothing to the FPGA; other commands answer `err busy`, core requests are queued.
  Leaving a JTAG core: cores 1..5 as before (IPROG / the MEGA65's reconfig); any other id, or an
  unconfigured FPGA, by JPROGRAM over the cable: the FPGA loads flash slot 0 itself.
- **`m65jtag.py`** (module, needs only Python and libusb-1.0): `check FILE`, `selftest` (IDCODE and
  the STAT register, the configuration untouched), `load FILE [--expect-core ID]`, `reboot`.  It
  refuses a file whose header is not for the 7k325t part, whose IDCODE packet is wrong or which is
  truncated, and a chain that is not one XC7K325T, before JPROGRAM.  A load counts as done when DONE
  is high, STAT has no CRC or ID error and the bridge answers with the expected core id; a failed
  load is followed by JPROGRAM alone, so the MEGA65 comes back from slot 0 by itself.  One run at a
  time (lock in `/run/m65`).  There is no flash access in it: flash writes stay with `m65flash.py`.
  It uploads the cable firmware itself when the cable shows up as 03fd:0013 (no udev rule, no fxload).
- **Back ends:** a Xilinx cable (vendor 03fd) is driven by `m65jtag.py` itself and is preferred; else
  an FTDI cable (vendor 0403) goes through `openFPGALoader -c digilent` (`M65_JTAG_BACKEND`,
  `M65_JTAG_CABLE` in m65d.env).  With openFPGALoader the chain check is its `--detect`, the load its
  SRAM write, JPROGRAM alone its `--reset`, each run with a time limit; DONE and STAT cannot be read,
  so a load counts as done on the program's exit code and the bridge's core id, and a load whose
  bridge does not answer is followed by JPROGRAM too.  `m65jtag.py check` / `selftest`, `m65ctl.py
  cores` and `setup_rockchip.sh check` name the back end.
- **Times** (Radxa rig, cable at high USB speed, 0.51 MB/s of bitstream): X16 bitstream 5.3 MB
  10.5 s (m65d's `core` until the core answers: 13 s); JPROGRAM back to slot 0 0.5 s.  At full USB
  speed: 25 s.  Digilent FT2232 cable, openFPGALoader 0.10.0 at its default 6 MHz: the Next-compatible
  core's 4.6 MB bitstream 7.1 s (0.65 MB/s; `core next` until the core answers: 9 s); back to slot 0
  1.1 s.
- Tests without hardware: `rockchip/test_m65jtag.py` (loader against a TAP model, back-end choice,
  the openFPGALoader back end against a fake program, registry),
  `rockchip/test_m65d_jtag.py` (m65d with a fake loader; the flash-core switching compared with the
  m65d before JTAG cores), `scripts/test_m65web_cores.py` (viewer).
- Next-compatible core: `rockchip/test_m65io_cards.sh` (m65io's card per core id), `rockchip/test_m65zxn.py`
  (m65d + m65input with a fake bridge and keyboard), `rockchip/test_zxnkeys.py`,
  `rockchip/test_m65zxncard.py`, `scripts/test_m65web_zxn.py`, `scripts/test_m65web_zxnserver.py` (viewer), `rockchip/test_m65esp.py` (the
  ESP modem against a fake monitor pipe and local TCP servers), `rockchip/test_m65zxn_esp.py` (m65d's
  modem life cycle), `rockchip/test_m65zxnlib.py` (the library, alone and through the modem), `rockchip/test_m65zxncat.py`
  (the online catalogues, offline with recorded replies in `rockchip/zxncat_samples/`); each with
  failing controls.

## Power-off

Ctrl+Alt+End (or `m65ctl poweroff`): the MEGA65 shows a red, then a green message, the module shuts
down, and its last shutdown hook (`/lib/systemd/system-shutdown/m65-safe.shutdown`) tells plugd on
the PC to cut the smart plug.  Without plugd the screens say when it is safe to switch off.
- `scripts/plugd.py` (port 4530; `PLUG` = the command that switches the plug, `ROCK_IP` = the
  modules allowed to ask), as a user service: `scripts/plugd.service`.
- On the module: `M65_PLUG_HOST=<PC>:4530` in m65d.env (setup: `M65_PLUG_HOST=... install`).

From the browser viewer: start it with `--power-on-cmd CMD --power-off-cmd CMD [--power-status-cmd CMD]`
(each a command line, split like a shell line and run without a shell; the status command prints ON
or OFF).  The page then has "Power off" / "Power on" and the state (on, off, shutting down,
starting, unknown); one power action at a time, the same state on every page, the steps in the
power log (click the state).  Power off (confirmed on the page) asks m65d `poweroff`, waits until
the module no longer answers ping (`--power-ping-cmd`, default `ping -n -q -c 1 -W 1 {host}`, `{host}` = `--m65`): at least 5 failed
pings in a row, 1 s apart, and at least 20 s after the request; only then it runs the off command.
If m65d does not take the request, or the module still answers 120 s later, the plug stays on and
the page says why.  "Cut power anyway" appears only while m65d does not answer (module hung or
already down), asks twice, and switches the plug off without a shutdown.  While the rig is off the
viewer sends nothing to the module and keeps the dongle closed.  Independent of plugd (both may
run; a second off command is harmless).  Tests: `scripts/test_m65web_power.py` (fake plug, ping and
m65d; each check with a failing control).

## Cross-development on the module

On the Linux console (the module's HDMI port, or the Linux picture): vim with the ca65 IDE (`rockchip/ide/`: syntax, `m65new <name>` projects, F5 =
build, load and run on the MEGA65 via `m65run`, K = `m65doc`), cc65 2.19 built by
`rockchip/deploy/build_tools.sh`, and optionally llvm-mos in `/opt/llvm-mos` (`m65new -c <name>`;
`rockchip/deploy/build_llvm_mos.sh` cross-builds its aarch64 compiler on the PC).
`m65run prog.prg [--sys N | --run | --load | --reset]` loads a PRG through the monitor and starts it.

## PC scripts

| script | does |
|---|---|
| `scripts/m65ctl.py` | m65d commands; `mon` = serial monitor |
| `scripts/m65web.py` | browser viewer |
| `scripts/build.sh [target]` | MEGA65 bitstream in `mega65-core` |
| `scripts/program.sh [file.bit]` | JTAG load (`scripts/jtag/`: Vivado batch scripts, `setup_jtag_udev.sh`, `sysmon.tcl`, `boot_from_flash.tcl`) |
| `scripts/make_rom.sh`, `scripts/rom_rtcpatch.py` | MEGA65 ROM |
| `scripts/sd_populate.sh`, `scripts/make_sdimage.sh` | card image files |
| `scripts/m65filehost.py` | Filehost collection on the MEGA65's card: plan, fetch, apply, verify |
| `scripts/capture.sh`, `scripts/m65shot.py` | HDMI capture; MEGA65 text screen rendered from the monitor without the dongle |
| `scripts/smoke_test.sh` | JTAG load, boot, typing, joystick, capture |
| `scripts/plugd.py`, `scripts/plugd.service` | smart-plug power-off |
| `scripts/c64_run.sh`, `scripts/mkd64.py`, `scripts/crt_banksum.py` | C64 core |
| `scripts/b65_run.sh`, `scripts/bas65_run.sh` | B65 BASIC ([b65-basic](https://github.com/beniacm/b65-basic)); BASIC 65 programs from text files |
| `scripts/bit_syncscan.py` | stray sync words in a slot 0 bitstream (see "Known limits") |
| `scripts/sdlinktest.py`, `scripts/eth_test.py`, `scripts/attic_test.py`, `scripts/attic_bench.py`, `scripts/chipram_test.py`, `scripts/colourram_test.py`, `scripts/rasterdma_test.py`, `scripts/rrb_list_test.py`, `scripts/rrb_stress.py`, `scripts/rrb_diag.py` | board tests |
| `patches/freezer/` | MEGA65 freezer with the 54 / 81 MHz entry: patches and build note |

The PC scripts take the module's address from `M65_HOST`: set it (`export M65_HOST=<module>`).

## Tests without hardware

- GHDL testbenches: `sim/run_sim.sh` (bridge + SD emulation with the MEGA65's SD controller, DDR3
  paths, REU, Ethernet, RTC, list mode, ...), `sim/run_sd_pmod.sh`, `sim/run_viciv_lead.sh`;
  `sim/bt656/tb_bt656_video.v` (Icarus Verilog, run line in its header).
- m65io against a bridge model: `rockchip/iotest/run_tests.py`, `rockchip/disktest/run.sh`.
- `m65flash.py boot`: `rockchip/test_m65flash_boot.py`.
- `scripts/m65filehost.py`: `scripts/test_m65filehost.py` (planning rules, names, D81 writer, the card reader
  on a FAT32 image; uses mkfs.fat + mtools when present).
- X16 speed / CPU options: `rockchip/test_m65d_x16cfg.py` (m65d with a model of the core's CONFIG logic),
  `scripts/test_m65web_x16cfg.py` (the viewer's buttons).
- m65d's picture modes: `rockchip/test_m65d_hdmi.py` (fake bridge, fake DRM connectors, the real
  input hub and key map renderer).
- Amiga menu and m65d: `rockchip/lxshell/test_lxcore.py`, `test_lxshell.py`, `test_machine.py`,
  `test_m65d_lx.py`; hard disk service: `rockchip/hdd/test_m65hdd.py`; IDE: `rockchip/ide/test_vim.py`.

## Known limits

- FPGA-picture mode: the Radxa's own HDMI is off while the BT.656 overlay is installed.  Own-HDMI
  mode: the picture on the module's HDMI port with a display attached later than boot is untested.
- The carrier's USB-A ports need the mini-USB cable unplugged; adb does not work on the Radxa in this
  carrier (use ssh).
- No battery clock: until NTP is synchronised after boot the MEGA65 shows `NO-RTC-2000`.
- The C64 and Amiga bitstreams have no Linux picture receiver (FPGA-picture mode).
- J12 Pmod card: the bus switch and fallback work; a real card on J12 has not come up yet.
- The Luckfox has not been re-installed with the current set-up script, and its bitstreams have not
  been rebuilt with the current cores.
- Bitstreams for one module must not be loaded with the other module fitted.
- Warm boot to flash slot 1 through a core's own bridge IPROG (`rk_iprog.vhdl` in the core repositories)
  is wrong until those cores are rebuilt: it gives the FPGA the slot address divided by 256, which
  reaches slot 1 only when slot 0's data holds no stray sync word (`scripts/bit_syncscan.py FILE.bit`
  lists them; the slot 0 build of tag `rig-2026-12-11` has one at 0x6ABEE6, the 81 MHz builds of `191cac6d2` and `db3bff373` none).  m65d switches through
  the MEGA65's reconfig with the byte address, and `m65flash.py boot` accepts only slot 0.
- JTAG cores: the Platform Cable USB II (and the clone on the Radxa rig, which keeps running its
  uploaded firmware as 03fd:0013), or an FTDI cable that openFPGALoader drives as `digilent` (tested:
  a Digilent FT2232 cable with openFPGALoader 0.10.0; DONE and STAT are not read there).  The clone falls back to full USB speed (12 Mbit/s, about
  0.21 MB/s of bitstream) after its firmware's reconnect command until it loses power; m65jtag.py
  never sends that command.  A JTAG core is gone after a power cycle (slot 0 boots).
