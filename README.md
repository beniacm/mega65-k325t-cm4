# MEGA65 (+ C64) on the QMTech XC7K325T development board (CM4 carrier)

The [MEGA65](https://mega65.org) core and the [C64MEGA65](https://github.com/MJoergen/C64MEGA65)
core running on a **QMTech XC7K325T "CM4" carrier** with a **Luckfox Core3566** (Rockchip)
module in its CM4 socket.  The Rockchip replaces the MEGA65's missing peripherals: it serves
the SD card, the keyboard (USB), gamepads, the mouse, the serial monitor, Ethernet and the
real-time clock over one SPI link, writes the FPGA's configuration flash and switches cores.
A second carrier runs the same setup with a **Radxa CM3** module (see "Radxa CM3 variant").

Not an official MEGA65 product and not affiliated with the MEGA e.V. or the C64MEGA65 authors.

**Highlights**
- Both cores standalone from flash: MEGA65 (slot 0) and C64 (slot 1), switched with
  Ctrl+Alt+F12 on a USB keyboard; USB gamepads as joysticks, USB mouse as 1351.
- The board's DDR3 as **64 MB attic RAM** (8 MB + mirrors after reset, like a real MEGA65;
  `POKE $BFFFFFC,64` unlocks it) and as a **16 MB REU** for the C64 core.
- **K325T extensions**, off after every reset (so the machine is a real MEGA65 until a
  program asks): **1 MB chip RAM**, a **raster DMA list** (DMAgic jobs that wait for a raster
  line: split screens / colour bars without CPU timing code) and **64 KB colour RAM** — see
  "K325T extensions" below.
- Battery-less **real-time clock** set from the Rockchip's NTP time; **safe power-off**
  (Ctrl+Alt+End, optionally cutting a smart plug afterwards); Ethernet through the Rockchip.
- Simulation testbenches (GHDL) for the bridge, the SD emulation, the DDR3 paths, the REU.

**Repositories** (github.com/beniacm):

| repo | content | branch |
|---|---|---|
| [`mega65-k325t-cm4`](https://github.com/beniacm/mega65-k325t-cm4) | this harness: build/test scripts, Rockchip daemons and tools, Rockchip boot image, simulation, docs | `main` |
| [`mega65-core-k325t-cm4`](https://github.com/beniacm/mega65-core-k325t-cm4) | fork of MEGA65/mega65-core with the `qmtech-k325t-cm4` target | `qmtech-k325t-cm4` |
| [`c64mega65-k325t-cm4`](https://github.com/beniacm/c64mega65-k325t-cm4) | fork of MJoergen/C64MEGA65 (V5.2) with the `K325T/` port | `qmtech-k325t-cm4` |

```
git clone https://github.com/beniacm/mega65-k325t-cm4.git mega65 && cd mega65
git clone -b qmtech-k325t-cm4 https://github.com/beniacm/mega65-core-k325t-cm4.git mega65-core
git clone -b qmtech-k325t-cm4 https://github.com/beniacm/c64mega65-k325t-cm4.git c64mega65
```
(`mega65-core/` and `c64mega65/` are separate repos, git-ignored here.)

**You need:** the QMTech XC7K325T CM4 carrier, a Luckfox Core3566 (or a Radxa CM3), a Sipeed
DVI Pmod on J11 (HDMI out), a Xilinx JTAG cable for the first bitstream, Vivado (2025.2 used;
the free edition covers the XC7K325T), and a Linux PC.  **Not included** (copyright): the MEGA65 ROM (build it
with `scripts/make_rom.sh` from a C65 ROM you own, see "SD card and ROM"), C64/1541 ROMs beyond
what the cores ship, and any games.  The MEGA65 core boots without a ROM (OpenROMs).

**Keeping up with upstream** (the forks never push upstream; their `upstream` remote is
fetch-only):
```
cd mega65-core && git fetch upstream && git merge upstream/development   # then build + test
cd c64mega65   && git fetch upstream && git merge <upstream tag>          # e.g. a V5.x release
```
Our changes to shared upstream files are small and gated by the target/generics, so merges
are mostly conflict-free; the K325T description lives in `.github/README.md` of each fork so
upstream's `README.md` is untouched.

Licence: this repository GPL-3.0 (`LICENSE`); mega65-core LGPL-3.0, C64MEGA65 GPL-3.0.
Credits: the MEGA65 team (mega65-core, OpenROMs), sy2002 and MJoergen (C64MEGA65, MiSTer2MEGA65),
the MiSTer C64 core authors, Luckfox and QMTech for the board files.

> The upstream `qmtech-k325t` target is for a *different* QMTech K325T carrier
> (VGA + other Pmods). Same FPGA, clock (F22), LEDs and QSPI pins, but about 25 of its
> outputs (VGA, `jc` Pmod, PWM audio) land on this board's **CM4 GPIO bus**:
> loading it would fight the Rockchip's pin drivers. Don't use it here.

## What the new target adds

| file | role |
|---|---|
| `src/vhdl/qmtech-k325t-cm4.vhdl` | top level (from `wukong.vhdl`: HDMI + SD + QSPI + UART) |
| `src/vhdl/qmtech-k325t-cm4.xdc` | pins + clocks |
| `src/verilog/dualshock_controller.v`, `controller_ds2.v` | DS2 pad IP (from spectrumnext/snestang) |
| `vivado/qmtech-k325t-cm4_{gen,impl}.tcl` | Vivado project (part `xc7k325tffg676-1`) |
| `Makefile` | target added to `CURRENT_TARGETS` |

`machine` is built with `target => qmtechk325t` (model ID `$62`), 40.5 MHz CPU,
no attic/HyperRAM (`shadowram-no-attic`), OpenROMs embedded so it boots without a ROM.

## Wiring

Currently fitted: **J11 HDMI only**. SD card, keyboard, joysticks, reset and the serial
monitor are all **terminated on the Rockchip** (Luckfox Core3566 in the CM4 socket)
through one SPI link:

```
MEGA65 SD controller ─ sd_emu ─┐                                    ┌ m65io (C):  /root/m65/card.img (SD sectors)
MEGA65 UART monitor  ──────────┼─ rk_bridge ═ spi3-m1 (25 MHz) ═ RK ─┤             TCP 4510 serial-monitor pipe
widget kbd matrix / joysticks ─┤  (162 MHz)   CM4 BCM18-21           └ m65d.py:    TCP 4511 control (type/key/joy/
CPU reset ─────────────────────┘                                                   reset/status/temps)
```

| Connector | Use |
|---|---|
| **J11** (bank 15) | Sipeed DVI Pmod: TMDS 576p50 @ 27 MHz. Green + clock pairs inverted in RTL (board P/N swap) |
| **CM4 BCM18/19/20/21** = B15/B9/A9/A8 | `rk_bridge` SPI slave: CS/MISO/MOSI/CLK; the Rockchip's `spi3-m1` is master (Radxa CM3: BCM8-11, see "Radxa CM3 variant") |
| J12 (bank 14) | optional microSD Pmod (Sipeed TF card, Digilent order) = the MEGA65's **SD bus 1**: a card there is what HYPPO boots, else bus 0 = the card image (see "Two SD cards") |
| J13 (bank 14) | optional Sipeed DS2x2 Pmod: pad 1 → port 2, pad 2 → port 1 (OR'd with the Rockchip joysticks) |
| SW3 / SW2 | CPU reset / RESTORE |
| LED2/3/4 | heartbeat / SYSCTL `$D61A.4` / Rockchip SPI or SD request |

**BT1120 video from the Rockchip:** the boot DTB (`rockchip/boot_dtb/`, from the earlier BT1120 work) muxes
GPIO3_A1-A7/B0-B6/C1-C3 to **BT1120 video output** (DPI-1, 16 bit + clock). The MEGA65 bitstream receives it
on 17 FPGA inputs (`linux_fb`, see "One HDMI output: Linux and MEGA65"); no other CM4 line is used.
(v2 had a raw UART on D13/D14 against those outputs; until linux_fb a script switched three of the pads back
to GPIO, which cut data bits 5, 14 and 15 of the video. Both are gone.)

### rk_bridge SPI protocol (mode 0, MSB first)

| cmd | frame | meaning |
|---|---|---|
| `01` | cmd, dummy, 16 status bytes | 'M' 'e' ver flags seq lba[4] rxcnt[2] txfree[2] sdcmds lastcmd ctrl (flags b0 rd_req b1 rd_ready b2 wr_req b3 inited b4 rx overflow b5 rd_error) |
| `10` | cmd, 512 bytes | data for the pending SD read |
| `11` | cmd, dummy, 512 bytes | captured SD write block |
| `12` | cmd | write consumed → release card busy |
| `13` | cmd | pending read is past the end of the card → data-error token `0x08` (out of range) |
| `20` | cmd, N bytes | → monitor RX (2.025 Mbaud internally) |
| `21` | cmd, dummy, N bytes | ← monitor TX FIFO (16 KiB) |
| `30` | cmd, ctrl, joyA, joyB, col0..8 [, pot1x, pot1y, pot2x, pot2y] | ctrl b0 reset, b1 RESTORE, b2 CAPS, b3 unused (was: J12 MISO), b4/b5 cursor up/left, b6 hide the J12 SD card, b7 Ethernet remote control (DIP switch 2); optional POT bytes = SID values (paddles / 1351 mouse, `$FF` = open) |
| `50` | cmd, len_hi, len_lo, len bytes, 2 pads | **configuration flash pass-through** (x1 SPI, ~27 MHz, CS low for exactly len bytes); the answer to data byte k comes back in frame byte k+5 |
| `60` | cmd, addr[4] (big endian), `A5` | reboot the FPGA into the bitstream at flash byte address `addr` (C64 core: `rk_iprog`; the MEGA65 core reboots via `$D6C8..$D6CF` instead) |

STATUS byte 52 = core id (1 MEGA65, 2 C64; 0 on older MEGA65 bitstreams), byte 53 bit 0 = a
flash pass-through byte arrived while the previous one was still shifting (overrun).

**Speed:** the bridge's SPI front end runs at 162 MHz (4 × cpuclock, same MMCM) and the link at
**25 MHz**. `rockchip/linktest.py`: 0 errors at 10/16.7/25 MHz, failures from 33 MHz up (MISO setup).
The hot loop is C (`m65io`): status poll → pread/pwrite → SD_PUT/GET. It spins while sectors flow and
sleeps 200 µs per poll when idle. MEGA65 FDISK "SD card read speed": 335 KB/s (v5, 4 MHz, Python)
→ 517 KB/s (25 MHz) → **951 KB/s** (25 MHz + spin-while-active). No FPGA-side caching.

`sd_emu` is an SPI-mode SDHC card in the controller's own clock domain (CMD0/8/55/41/58/17/24/25,
FE/FC/FD tokens). Reads stall with 0xFF until the Rockchip delivers the sector; HYPPO's
0.4 s timeout is ample. Simulation: `sim/run_sim.sh` runs the real MEGA65 `SdCardCtrl`
against `sd_emu` + `rk_bridge` + a model Rockchip (`sim/tb_rk_sd.vhdl`) → `TB_RK_SD_PASS`.
It generates `sdcard_simcopy.vhdl` from upstream, only widening a counter range that underflows
harmlessly in hardware but stops GHDL.

## Keyboard, gamepads

**The carrier's four USB-A ports only work with no PC cable in the mini-USB port.** The module's
one USB pair is switched by `USBOTG_ID` (FSUSB42 mux, schematic p.2): PC cable in → the Rockchip is
a USB device (adb) and the USB2514 hub gets no host, so it never switches port power on (keyboards
stay dark); cable out → host mode, hub, ports powered. Use SSH / `m65ctl` while the cable is out.

**USB keyboard and USB gamepads** plugged into the carrier's USB ports (the CM4 module's USB) are
forwarded by `m65d.py` + `rockchip/m65input.py`. It reads evdev directly (no python-evdev), grabs the
devices exclusively and ORs them with scripted input from the control port. Keyboards, mice and pads
can all be plugged at once (4 ports; more with a hub).

- **Hot-plug** via inotify on `/dev/input`: a new device is used ~30 ms after the kernel creates it
  (was: rescan every 2 s); the 2 s rescan stays as a fallback (it only re-parses
  `/proc/bus/input/devices` when that changed: parsing costs ~2 ms of input latency).
- Devices are classified by capability and **one node can have several roles** (`kbd+mouse` for
  keyboard/touchpad combos and dongles); events are dispatched by type.
- **State is re-read from the kernel** at plug-in (a key held while plugging works) and after an
  evdev buffer overrun (`SYN_DROPPED`), so no key or button stays stuck; keys are tracked per device
  (unplugging one keyboard does not release keys held on another).
- `status` lists each input with its role, its effective **USB polling interval**, and its
  joystick port, e.g. `kbd:Primax_HP_Wired_Desktop_320K_Keyboard@8ms`.

**Latency** (`m65d latency`: USB event kernel timestamp → INPUT register written over SPI,
`rockchip/input_bench.py`): p50 0.46 ms, p99 0.7 ms, max ~1–2 ms, unchanged under heavy SD traffic.
That needs the `performance` cpufreq governor (p50 0.86 ms with `ondemand`; no measurable
temperature difference, ~57 °C) and SCHED_FIFO (removes 5–10 ms spikes); `m65d.service` sets both.
The FPGA side adds < 0.3 ms (MEGA65: widget matrix; C64: one keyboard-emulator scan).
**The dominant term is the device's USB polling interval**: xHCI schedules a low/full-speed
interrupt endpoint at its descriptor interval rounded down to a power of two and ignores usbhid's
`kbpoll`/`mousepoll`/`jspoll` (verified in the xHCI endpoint context: the HP office keyboard stays at
8000 µs). So an office keyboard/mouse adds up to 8 ms, gaming keyboards/mice and most pads 1–4 ms —
pick devices accordingly. Then the program itself reads the keyboard/joystick once per frame.

**Gamepad support depends on the vendor kernel**: generic USB HID pads (DirectInput / "Android" /
"PC" modes, DS4 over USB) work; there is no `xpad` (Xbox 360/One pads, 8BitDo in X-input mode),
no `hid-sony` (DS3) and no `hid-nintendo` (Switch Pro) — such pads are not seen at all.

| PC key | MEGA65 | | PC key | MEGA65 |
|---|---|---|---|---|
| Esc | RUN/STOP | | PgUp | RESTORE |
| Backspace, Del | INST/DEL | | Insert | INST (SHIFT+DEL) |
| Home | CLR/HOME | | End | ↑ (up-arrow) |
| PgDn | £ | | PrtSc | HELP |
| CapsLock | CAPS LOCK (latching) | | ScrollLock | NO SCROLL |
| Ctrl / Alt / Win | CTRL / ALT / MEGA | | Tab | TAB |
| F1/3/5/7/9/11 | same | | F2/4/6/8/10/12 | SHIFT + odd F-key |
| cursor keys | cursor; up/left = the MEGA65's dedicated keys (INPUT ctrl b4/b5) | | keypad | digits, + - * / . RETURN |
| `` ` `` - = [ ] ; ' \ | ← + - @ * : ; = | | letters, digits, , . / | positional |

Gamepads: **first pad → joystick port 2** (most C64 games), second → port 1; a pad keeps its port
while connected (unplugging pad 1 does not move pad 2). **Ctrl+Alt+J swaps ports 1 ↔ 2** (pads and
mouse; also the `joyswap` command). D-pad, hat or left stick (30 % dead zone) give directions;
A/B/X/Y, shoulders and triggers fire. Start = SPACE, Select = RETURN, Mode/Home = RUN/STOP. Generic
twin-stick pads that report as a "joystick" (12 buttons BTN_TRIGGER..BTN_BASE6, e.g. DragonRise
0079:0006 "PC TWIN SHOCK") get their usual layout: button 9 = Select, 10 = Start; the other
buttons fire. The optional DS2x2 Pmod on J13 and the `joy` control command are OR'd in as well.

Tested with real devices (2026-11-06): HP 320K keyboard, HP 320M optical mouse (1351: movement,
left = fire, right = up), DragonRise twin-shock pad (D-pad as X/Y axes, 8 buttons; its D-pad itself
reports short diagonals when pressed off-centre, verified in the raw HID reports). All three poll at
8 ms. `m65ctl.py inputs` shows the live state: joystick bits per port, per-pad hat/stick/buttons,
POT values, keys down, devices with polling interval and port.

Mouse: Commodore 1351 (proportional, POT X/Y = position mod 64) on port 2, left = fire, right = up.
A 1351 driver reads the position once per frame and takes a change of more than 31 counts as the
other direction, which a modern mouse moved fast exceeded (pointer jumping back). The POT values
now move at most 1100 counts/s with a burst of 8 (≤ 30 per PAL frame); normal movement passes at
once, a fling is queued up to 40 counts and the rest dropped, like a real 1351 at its limit.

Tests: `rockchip/input_selftest.py` (on the Rockchip, virtual devices; works with real devices
plugged in) checks combo devices, `SYN_DROPPED` recovery, port stability + Ctrl+Alt+J, the 1351 rate
limit, keys held at plug-in and the twin-stick Select/Start layout. A device that fails to register
is logged and skipped; it cannot stop the others.

Test without hardware: `rockchip/uinput_test.py` creates a virtual keyboard or gamepad via
`/dev/uinput` (run it with a host-side `adb shell` in the background; processes backgrounded
inside an adb command die with the session). Verified: `print 6*7` typed on the virtual
keyboard → ` 42`; pad fire → `$DC00=$6F`, D-pad up → `$7E`, released → `$7F`.

Scripted input (control port): `type`, `typecase`, `key`, `keys`, `joy`, `restore`, `capslock`,
`mouse`, `pots`; `keylog` shows the last 20 USB key events and the resulting matrix.
`keys c0 .. c8 [dd]` holds a raw matrix state (hex columns, ORed with the USB keyboard); the optional
tenth value holds the dedicated cursor keys (`10` = up, `20` = left).

`m65ctl utilmenu` opens the MEGA65's boot utility menu (CONFIGURE, FDISK+FORMAT, KEYBOARD TEST): m65d
holds ALT in the matrix for 6 s around a CPU reset (bitstreams with the OpenROM preload; once a ROM
has run, HYPPO reloads flash slot 0 and opens the menu there).  On the MEGA65 core m65d rewrites the
INPUT register at least every 0.25 s and after every reconfiguration, so a reload of the same core
keeps the held keys.  After a Ctrl+Alt hotkey CTRL and ALT stay out of the matrix until both are
released: Ctrl+Alt+Del is a plain reset (no ALT = utility menu, no CTRL = HYPPO's boot hold).

**Keyboard map on HDMI** (Ctrl+Alt+K, `m65ctl kbdmap [on|off|toggle|pc|mega65]`):
`rockchip/m65kbdmap.py` (a child process of m65d) draws which PC key sends which MEGA65 key into the
Linux picture; the keyboard stays with the core.  Two pictures: a PC keyboard with the MEGA65 key on
each key, and the MEGA65 keyboard with its PC keys (`M65_KBDMAP_VIEW=pc|mega65` in m65d.env picks the
first); Ctrl+Alt+K steps on, other picture, off, and any other key closes it without reaching the
core.  The map is derived by running m65input's own key handling on every key code, never copied.
Refused on cores without the Linux picture and while the keyboard is with Linux.

### The machines in a browser (`scripts/m65web.py`)

For the PC that has the HDMI capture dongle:
`scripts/m65web.py --bind <PC LAN address>:8770 --m65 <module> [--x16-rom FILE]`.
It serves one page with the live picture, the sound, keyboard and mouse, and program / file
transfers, for the MEGA65 core and the X16 core. It needs only the Python standard library, plus
`ffmpeg` and `arecord`. File transfers also need the mega65-tools (`m65`, `mega65_ftp`) and `scp`.

- **The page follows the running core.** The server asks m65d `core`, `inputs` and `caps` every 2 s
  while a page is open or the capture runs, and every 10 s otherwise. Before `/state`, `/frame.*`
  and `/stream` answer, it asks again if the last answer is older than 2 s, so a core loaded behind
  the viewer's back (JTAG, a hotkey at the module) is seen by the next request. Title, buttons,
  help, on-screen keyboard and mouse line change with the core.
  - "MEGA65" / slot-1 buttons switch the core (each asks first).
  - "Linux picture" sends `view toggle`; "Key map on HDMI" sends `kbdmap toggle`. Both work only in
    cores that show the Linux picture.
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
      it) and Reset.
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
    machine's PS/2 mouse (`MOUSE 1` in BASIC shows it).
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
  - `POST /pause?s=N` releases the devices for N seconds, for a test that needs the raw device.
- **Security: no authentication.** Bind it to a LAN address only, never to a public interface.
  - Anyone who can reach the port can:
    - type on, reset and core-switch the machines, and move their mouse;
    - upload files (size-capped, into the spool), run any program on the MEGA65 or X16;
    - copy, overwrite and delete files on their SD cards. The MEGA65's system files are refused:
      `MEGA65.ROM`, `MEGA65.D81`, `*.M65`, `*.COR`, `*.BIT`.
  - Nothing reaches a shell on the PC:
    - the tools get argument lists only;
    - file names are limited to letters, digits and `. _ -` (no paths, no leading `.` or `-`);
    - card paths are checked part by part;
    - only a fixed set of m65d commands is sent.

Cursor up/left are sent like a real MEGA65 keyboard sends them: as the dedicated keys (MEGA65
core `keyup`/`keyleft`, C64 core keyboard keys 73/74) **and** as RIGHT SHIFT + DOWN/RIGHT in the
matrix. The hardware ASCII decoder (e.g. the Intro Disk menus) uses the former, games scanning
the CIA matrix (e.g. Roguecraft DX) the latter; either alone failed in one of them. Other PC keys mapped to a
modifier + key (Insert, F2…) get the modifier 40 ms first and a 100 ms minimum hold.

## One HDMI output: Linux and MEGA65

The Rockchip's own Linux display (console, or anything drawn to `/dev/fb0`) can replace the
MEGA65's picture on the same HDMI output, and the USB keyboard follows the picture:

| | |
|---|---|
| **Ctrl+Alt+Insert** | toggle Linux / MEGA65 (picture and keyboard) |
| `m65ctl view linux\|mega65\|core\|toggle` | the same from a script (TCP 4511 on the Rockchip; `core` = the running core's picture) |
| **F5 in vim** (`make run` → `m65run`) | build, load, start on the MEGA65, then switch to it |

Typical loop: edit in vim on the Linux picture, F5, the program runs on the MEGA65 picture with
the keyboard on the MEGA65, Ctrl+Alt+Insert back to vim.

**How.**  The Rockchip outputs its DPI-1 display as BT1120 (16 bit YCbCr 4:2:2 + clock,
720x576@50, 27 MHz) on the GPIO3 lines of the CM4 bus (boot DTB, `rockchip/boot_dtb/`).
`linux_fb.vhdl` receives it (`bt1120_rx.v`, `bt1120_video.v` from the board bring-up), keeps it
in its **own video buffer** (720x576 RGB332 = 405 KB of block RAM; MEGA65 memory is never
touched) and, when selected, puts it in place of the core's picture at the input of the HDMI
encoder.  The output timing is always the core's 576p50, so switching needs no resync; the core
keeps running underneath.  The input is cropped per line to 720x576, so other Rockchip modes
still show their top-left part.  The switch is rk_bridge command `0x70 VIDEO`; with the Linux
picture shown, m65input releases its keyboard/mouse grab (Linux gets them); the MEGA65 then
sees no key, no mouse, no RESTORE (Page Up) or CAPS LOCK -- gamepads stay on the MEGA65.  Only
Ctrl+Alt+Insert and Ctrl+Alt+End (power-off) remain hotkeys; the other Ctrl+Alt keys belong to
Linux (e.g. Ctrl+Alt+F2 switches the console to tty2, not the core).  Linux sees the hotkey too:
m65d voids Ctrl+Alt+Insert in the console keymap (`loadkeys`), and Ctrl+Alt+Del is masked
(`ctrl-alt-del.target`).  A core switch gives the keyboard back to the MEGA65 (the reload resets
the picture to the core's).  Tested with a virtual keyboard: `uinput_test.py keys 29,56,110`.

Diagnosis: `m65ctl view diag` (frames, lines, pixels per line, lock, the BT1120 clock, which data
lines toggle); `m65ctl view rise|fall` picks the capture edge (falling is the default and works).
All 17 BT1120 pads must stay in their video function on the Rockchip -- a pad switched to GPIO
behind pinctrl still shows "bt1120hd" in debugfs (read the GRF iomux registers).  Kernel messages
are kept off the console (`/etc/sysctl.d/90-m65-console.conf`, level 4).  `sim/tb_linux_fb.vhdl`
tests placement, cropping, the RGB332 expansion and the switch (GHDL, `sim/unisim_iddr_sim.vhdl`
models the IDDR).

On the **Radxa CM3** the picture arrives as 8-bit BT.656 instead (`bt656_video.v`, a DT overlay on
the module): see "Radxa CM3 variant" and `rockchip/cm3/README.md`.  m65d writes its view state into
VIDEO whenever the MEGA65 core appears (the register survives an m65d restart or a Rockchip
reboot: a Linux picture left on would otherwise face a keyboard given to the MEGA65).

## Cross-development on the Rockchip

The Rockchip is the development machine: its Linux console (or an ssh session) on the HDMI
output via the Linux picture (see "One HDMI output: Linux and MEGA65"), vim, assembler and C
compiler; **F5** in vim builds, loads and starts the program on the MEGA65 and switches picture
and keyboard to it, **Ctrl+Alt+Insert** comes back to vim.  (Until the linux_fb bitstream a
separate terminal emulator drew a shell into the MEGA65's own screen memory through the serial
monitor, Ctrl+Alt+T; it is gone, the Linux picture replaces it.)

`m65run prog.prg [--sys N | --run | --load | --reset]` (in `/usr/local/bin`): loads the PRG
through the monitor at its load address, types `SYS <address from the BASIC stub>` (or RUN) on
the MEGA65, which should be at the READY prompt, and switches to the MEGA65 picture.

**Toolchain:** cc65 V2.19 (ca65 assembler, ld65 linker, cc65 C compiler; `--cpu 45GS02`
verified, Q instructions encode correctly), built from the official github.com/cc65/cc65 on the
Rockchip by `rockchip/deploy/build_tools.sh` (Debian buster's package predates the 45GS02).

**C: llvm-mos** in `/opt/llvm-mos` (clang 24, SDK v23.4.0, `mos-mega65-clang`; on PATH via
`/etc/profile.d/llvm-mos.sh`). The SDK is only released for x86_64, so
`rockchip/deploy/build_llvm_mos.sh` (run on the PC) cross-builds clang/lld/llvm tools for aarch64
from the exact compiler commit of the official SDK, against a sysroot made of the board's own
libraries (+ Debian buster's libstdc++-8-dev headers), and swaps them into the official SDK (its MOS
runtime, headers and `mos-platform/mega65` libraries are host-independent). Needs ≤ GLIBC 2.27.
`m65new -c <name>` makes a C project (`<mega65.h>`: `VICIV.bordercol` etc.). llvm-mos programs do
not return to BASIC (the start code maps the BASIC ROM out; the CPU ends in `BRA *`):
`m65run` detects that end loop in the monitor's disassembly and then loads and starts the next
build directly (stop CPU, `L`, set PC to the stub's SYS address, run). A BASIC-style program after
a C program (kind of the last run in `/tmp/m65run.last`, or CPU parked) cannot use BASIC/KERNAL
any more, so `m65run` resets the MEGA65 core first and waits for `READY.` in screen RAM (leaving
the start menu with `/`); `--reset` forces that. Tested: C program, then `m65new` asm project →
reset → `HELLO MEGA65` + `READY.` Tested: hello world with
printf and `VICIV.bordercol` run twice in a row without a reset.
Radxa CM3 (Debian 12): the Luckfox's tree was copied as it is (2026-11-13; 310 MB, nothing
downloaded or rebuilt): `ssh root@192.168.1.143 'tar -C /opt -cf - llvm-mos' | ssh root@<radxa>
'tar -C /opt -xf - && echo "export PATH=/opt/llvm-mos/bin:\$PATH" > /etc/profile.d/llvm-mos.sh'`.
Built against glibc 2.28 / GCC 8's libstdc++, it runs on Debian 12 (glibc 2.36, libstdc++ 6.0.30):
`ldd` resolves every ELF in `/opt/llvm-mos/bin`; `m65new -c` + F5 in vim prints `HELLO MEGA65 FROM C`.
`build_llvm_mos.sh` itself reads a Debian 10 sysroot (gcc 8 paths) and is not meant for the Radxa.

**Assembler IDE in vim** (`rockchip/ide/`, installed by `setup_rockchip.sh`):
- `m65new <name>`: project with `main.s` (BASIC 65 stub `10 SYS 8205`), `mega65.cfg`, `Makefile`
  (`make` → main.prg + listing + labels, `make run`, `make clean`).
- `*.s`/`*.asm`/`*.inc` open as filetype `ca65`: highlighting of all 45GS02 instructions (6502,
  65CE02/4510, 32-bit Q), ca65 directives, labels, numbers, MEGA65 I/O addresses, strings, comments.
- `m65new -c <name>`: the same for C (llvm-mos); F5/F7/F8/F9 also work in C files of such projects
  (clang's `file:line:col: error:` lands in the quickfix list).
- **F5** build + run on the MEGA65 (`make run` → `m65run`; Ctrl+Alt+Insert comes back to vim), **F7**
  build, **F8/F9** next/previous error (quickfix from ca65's `file:line: Error:` messages),
  **K** on an instruction: `m65doc` (45GS02 notes, `rockchip/ide/45gs02.txt`).
- **Symbolic names, no magic addresses** (`jsr CHROUT`, `inc VIC_BORDERCOLOR`, `tsb VIC4_CHR16`): the
  template includes cc65's `cbm_kernal.inc` (KERNAL entry points) and `mega65.inc` (zero page,
  C64-compatible VIC/SID/CIA) plus `mega65_regs.inc`: ~990 MEGA65 register names (VIC4_*, DMA_*,
  MATH_*, CPU_*, SD_*, ETH_*, ...) with `_MASK` constants for bit fields, generated by
  `rockchip/ide/gen_mega65_regs.py` from mega65-core's `iomap.txt` (the VHDL's `@IO`
  annotations, so the hardware's own names and descriptions). The Makefile passes both include
  directories (this ca65 has no built-in asminc path).

## Scripts

```
scripts/build.sh        # make bin/qmtech-k325t-cm4.bit (handles pkg-config / exomizer / Vivado quirks)
scripts/program.sh      # JTAG → SRAM (scripts/jtag/: Vivado batch tcl, udev setup)
scripts/jtag/run_vivado.sh sysmon.tcl   # XADC over JTAG: die temperature, VCCINT/VCCAUX/VCCBRAM, DONE (read-only)
scripts/jtag/run_vivado.sh boot_from_flash.tcl   # reconfigure from flash slot 0 (after a JTAG-loaded design without the bridge)
scripts/capture.sh      # MS2130 HDMI capture → captures/
scripts/m65shot.py      # screenshot WITHOUT the dongle: VIC-IV registers + screen/colour RAM + font +
                        #   palette read over the serial monitor (~0.4 s), text modes rendered as the
                        #   720x576 HDMI picture (x 40..760 / y 17..593) → captures/shot_*.png; --text.
                        #   Not rendered: bitmap modes, sprites, full-colour characters.
scripts/smoke_test.sh   # plug → program → m65d → RUN/STOP → SD boot → type → joystick → capture
scripts/make_sdimage.sh # sparse 2 GiB MBR+FAT32 image with the core's system files (+ sdimage/extra/*)
scripts/m65ctl.py       # control client: status | type <text> | typecase <Text> | key <K> | joy a b |
                        #   reset | restore 0/1 | mon <cmd>   (typecase = capitals with SHIFT, for ASCII apps)
scripts/sd_populate.sh  # copy system files + ROM + extra dirs into an existing (FDISK-made) card image
rockchip/m65d.py        # Rockchip daemon (root): SD server, monitor pipe :4510, control :4511
rockchip/m65d_restart.sh, rockchip/m65d_stop.sh
rockchip/m65input.py    # USB keyboard/gamepad/1351-mouse bridge (imported by m65d.py); uinput_test.py = virtual devices
rockchip/m65kbdmap.py   # the USB keyboard map as a picture (m65d kbdmap / Ctrl+Alt+K; --out FILE.png on a PC)
rockchip/m65x16.py, rockchip/m65x16card.py, rockchip/x16/x16part.py   # X16-compatible core (core id 5)
rockchip/m65flash.py    # configuration flash: id | backup | write <slot> <bit> | verify | boot <slot>
rockchip/m65d.service   # systemd (enabled): m65d, SCHED_FIFO, performance governor, Restart=always;
rockchip/m65io.service  #   pulls in m65io (Restart=always; m65d_stop/m65d_restart.sh handle both)
rockchip/m65-bootreset.service  # once per boot: reset the core when the card is served (never on restarts)
rockchip/input_bench.py, rockchip/input_selftest.py   # input latency / functional tests (virtual devices)
rockchip/deploy/        # setup_rockchip.sh check|install + the board's /boot/config.txt
scripts/c64_run.sh      # C64 core: load, mount k325t.d64, LOAD+RUN a program, capture
scripts/mkd64.py        # BASIC V2 text / PRG files -> D64;  scripts/crt_banksum.py: expected CRT bank sums
scripts/b65_run.sh      # B65 BASIC: build/load/start it; `demo FILE.bas` also types a program
scripts/bas65_run.sh    # BASIC 65 program from a text file: tok65 (b65-basic repo) -> PRG -> m65run, seconds
scripts/rrb_list_test.py, scripts/rrb_diag.py   # RRB list mode: pixel-exact board test, hardware counters
scripts/demos/          # BASIC 65 / B65 demos (type them in; see docs/rrb_list_mode.md)
# m65d ignores any status without the bridge magic: while the FPGA is reprogrammed, MISO floats
# and every field reads 0xFF (an old daemon wrote a garbage sector at LBA 0xFFFFFFFF that way).
```

Host prerequisites: exomizer (`brew install exomizer` or your distro's package), libpng
development files, GHDL for the testbenches; `scripts/build.sh` sets `PKG_CONFIG_PATH` for the
system libpng (linuxbrew's pkg-config shadows it) and `VIVADODIR` (default
`~/Xilinx/2025.2.1/Vivado`).  Addresses: the scripts default to the Rockchip at `192.168.1.143`
(`M65_HOST` overrides it).

## SD card and ROM

**Card = image file on the Rockchip** (`/root/m65/card.img`, the default for `m65d`, sparse).
Card capacity = file size: reads past the end get an SD "out of range" error token, so FDISK
and HYPPO see the real size.

**Factory-style card, as used on the board (4 GiB)** (the K325T HYPPO of December 2026 has no
utility menu: see "A real SD card in the module's slot" below for running FDISK as a program):
1. `truncate -s 4G card.img` on the Rockchip, then boot: HYPPO finds no partitions and shows the
   utility menu. Press `2` (SDCARD FDISK+FORMAT), select card `0`, then
   `m65ctl.py typecase 'DELETE EVERYTHING\n'`. FDISK writes MBR + FAT32 (2 GiB at `$800`) + MEGA65
   System partition (type `41`, 1022 freeze/service slots) in about 10k sector writes.
   A copy of that blank card is kept as `sdimage/card_fdisk_blank.img`.
2. Pull the image back (`tar -cS` on the Rockchip + `adb pull`) and run
   `scripts/sd_populate.sh card.img ext/filehost/intros/sdcard-files`. That copies the 13 system
   `.M65` files built from this tree, `MEGA65.ROM`, and the public "ALL INTRO DISKS" collection
   (Filehost, 701 MB, MEGA65.D81 menu + intro disks 1-4 + about 100 programs).
3. Push it back, restart `m65d`, reload the FPGA ("power-cycle"). First boot runs ONBOARD
   (time, video mode, CRT emulation). Choose **Enhanced (with sound), PAL 50Hz** to match the
   core's fixed 576p50 HDMI output, then RETURN to save to the system partition.

Verified on hardware: the settings persist across a power-cycle; the card autoboots the MEGA65.D81
menu; Intro Disk #1 mounts; MAND65 renders; the Freezer (hold RESTORE) freezes to a slot
(about 900 sector writes), shows thumbnail/ROM/drive info, and F3 resumes the program intact.

`scripts/make_sdimage.sh` (mtools-formatted, no system partition) is kept for quick tests only.

**MEGA65.ROM (BASIC 65) from public sources**: `scripts/make_rom.sh <910828.bin> <patch.zip>`
- Base: original C65 ROM **910828** (SHA-1 `b63d9707…`). It's in Cloanto's free C64 Forever 11 Express
  MSI (`Data1.cab` → `file_Shared_54` = `c-65-19910828.rom`) and is byte-identical to zimmers.net
  `firmware/computers/c65/910828.bin`. **911001 does not work as a base.**
- Patch: Filehost "C65/MEGA65 Kernal ROM diff files - Stable", currently **920413**
  (`https://files.mega65.org/files/other/920413_Sn7YEw.zip`, public). The search API is
  `POST /php/readpagesearch.php search=…`, and details come from `POST /php/readfiledetail.php fileid=…`.
- The zip carries the same patch twice (`.rdf` romdiff and `.bdf` bsdiff). `make_rom.sh` applies both
  (`scripts/rdfpatch.py`, `scripts/bspatch.py`) and only accepts the ROM if they agree byte-for-byte.
  Result: `MEGA65.ROM` V920413, SHA-1 `4214ba46…`.
- ROM images are never committed (`.gitignore`).

This board has no I²C RTC, so the ROM reports `NO-RTC` and calibrates its clock with the
CIA2 32-bit timer. With the core's old CIA power-on latch values (`$0001`) that loop never
ended. `cia6526.vhdl` now powers up with `$FFFF`, as the MOS 6526 does.

## A real SD card in the module's slot as the MEGA65's card (2026-12-04)

`M65_CARD=/dev/disk/by-path/platform-fe2b0000.mmc` in `/root/m65/m65d.env` (Radxa CM3: the module's
SD slot) makes m65io serve that whole card, sector for sector, on bus 0 instead of `card.img`
(same path as the image: `sd_emu` + `rk_bridge` + read cache + write guard).
- **Selection at start only:** m65io waits up to `M65_CARD_WAIT` s (default 20) for the device and
  opens it exclusively (`O_EXCL`). Absent, mounted or unopenable means `card.img` is served instead,
  with a log line (`card ... absent after 20.0 s: serving the image ... instead`), so the machine still
  comes up after a reboot without the card. No switching while running: comment the line out and
  `sh /root/m65/m65d_restart.sh` (no core reset by itself). `m65ctl status` shows `img=`,
  `img_sectors=`, `img_ro=`, `io_err=`, `wr_err=`.
- **Exclusive:** while m65io holds the card, `mount` of a partition fails (EBUSY). While a partition
  is mounted, m65io falls back to the image.
- **Read-only** (`blockdev --setro`): writes are refused and never acknowledged (the core reports a
  write error), counted in `wr_err`. `blockdev --setrw` takes effect without a restart.
- **I/O errors** (card pulled): reads get the SD error answer (`0x13`, `rd_err`/`io_err`), writes are
  refused, the read-ahead pauses 1 s, the daemon keeps running. Serving the card again needs a
  restart (or a reboot).
- **Durability:** writes are buffered and `fdatasync`ed 0.1 s after the last write of a burst (the
  card reports a write-through cache). A power cut loses at most the writes of that last 0.1 s.
- **Speed:** the read cache works as with the image: Hyperballad streams 3,700 sectors/s (1.89 MB/s,
  100 % hits). A cold JTAG load reaches READY 2.5 s after the load.

**Formatting with the MEGA65's FDISK on this target.** The K325T HYPPO has no utility menu (it needs
the pre-loaded OpenROM KERNAL), so FDISK runs as a program:
1. Boot from the image to BASIC.
2. Switch m65io to the card (the MEGA65 keeps running).
3. Load FDISK: `m65 -l tcp#<module>:4510 -4 mega65-core/src/mega65-fdisk/m65fdisk.prg`.
4. With the CPU stopped (monitor `t1`), set `$FFD3689` bit 7 (the SD buffer); `t0`.
5. `RUN`, select card `0`, `m65ctl typecase 'DELETE EVERYTHING\n'`.

Without step 4 the CPU's window at `$FFD6E00` shows the F011 buffer. FDISK then writes 113,000 sectors
of whatever the SD buffer held last, i.e. the card's old content: it reports success and nothing
changes (seen twice on 4 Dec). Result on a 29.1 GiB card: FAT32 at sector 2048 (27.1 GiB, 4 KiB
clusters) plus the type-41 system partition (2 GiB, 1022 slots), 112,984 writes in 139 s.

**Filling from Linux.** Never while m65io serves the card:
1. Serve the image (comment `M65_CARD` out, restart) and check that `fuser /dev/mmcblk1` is empty.
2. `blockdev --rereadpt`, then `mount -t vfat -o shortname=winnt ... /dev/mmcblk1p1`. Upper- or
   lower-case 8.3 names get no long-name entry.
3. Copy, `sync`, `umount`, `blockdev --flushbufs`.
4. Serve the card again.

Files written one after another land contiguously on the fresh FAT (`filefrag`), as the D81 mounts
need. Subdirectories are entered with `CHDIR "GAMES",U12`.

**Settings sector after FDISK.** FDISK writes a default configuration sector (card LBA 1): new random
MAC address, default video / audio settings and **long file names off** (byte `$0F` bit 7 clear; HYPPO
then finds 8.3 names only: the intro disks' menu answers "MOUNT not found!" for
`monkey_island_music_demo.d81`, and BASIC mounts longer names only by their 8.3 alias from
`DIR ,U12`). Either set the options with the MEGA65's configure tool, or carry the image's sector
over while Linux is the only reader of the image: `dd if=card.img of=<card> bs=512 skip=1 seek=1
count=1 conv=notrunc,fsync`, then `kill -USR1 <m65io pid>` (drops the bridge's read cache) and reset
the MEGA65. Checked on 4 Dec 2026: afterwards `MOUNT "2D-GAME-OF-LIFE.D81"` works by its long name.

## Two SD cards: the J12 Pmod card (bus 1) and the card image (bus 0)

The MEGA65 has one SD controller and two SD buses (`$D680` ← `$C0` / `$C1`, bus in `$D680` bit 7).
On this board **bus 0 = the card image** on the Rockchip (`sd_emu` + `rk_bridge` + m65io, as
before) and **bus 1 = a real microSD card in a Sipeed TF-card Pmod on J12** (`k325t_sd_pmod.vhdl`;
Digilent signal order: pin 1 CS/DAT3 = E21, 2 MOSI/CMD = D23, 3 MISO/DAT0 = D25, 4 SCLK = F23,
7/8 DAT1/DAT2 = E22/D24 held high, 9 card detect = E25, low = card). The bus that is not selected
gets no SCLK edge, so a command for one card never reaches the other (until December 2026 the J12
pins hung in parallel on the emulator's bus and only MISO was switched: a card there heard every
command for the image, writes included).

- **Which card is used:** HYPPO tries bus 1 first (upstream behaviour). A Pmod card that answers
  is booted and used by the DOS, the freezer and the tools; no card, or a card that does not come
  up, means bus 0 = the image. K325T addition: a bus-1 card without a usable MEGA65 system (no
  FAT32 disk, no `MEGA65.ROM`) makes HYPPO print `K325T: J12 CARD UNUSABLE, TRYING BUS 0` and boot
  the image instead of retrying for ever.
- **Choosing the image although a card is in J12:** `m65ctl sd image` (bridge ctrl bit 6: the
  card's CS held high, SCLK/MOSI idle, MISO reads 1 -> nobody sees a card on bus 1; takes effect
  at the next reset), back with `m65ctl sd auto`; `M65_SD=image` in `m65d.env` sets it at start.
  `m65ctl sd` shows the mode, the Pmod's card detect and the bus in use. Programs can switch
  with `$D680` ← `$C0`/`$C1` as on any MEGA65 (FDISK offers both buses).
- Rockchip-side features that only exist for the image: m65io's read cache, its SD counters and
  write guard, SIGUSR1 "image changed". A ROM copied to the Pmod card needs the same RTC patch
  as the image's two copies (`scripts/rom_rtcpatch.py`).
- Bridge: STATUS byte 24 = b0 card detect, b1 card hidden; 25..36 = a small logic analyser of
  bus 1 (SCLK edges, MISO-low edges, last 32 MISO / MOSI bits at the latest MISO-low edge). Bytes
  20/21 must stay 0 (m65io's frame check). `m65_bootreset.py` skips its boot-time reset when the
  MEGA65 already runs from the J12 card.
- Simulation: `sim/run_sd_pmod.sh` (controller + bus switch + `sd_emu` on bus 0 + an SPI SDHC card
  model on bus 1; controls: a too slow card and the old parallel wiring must fail).
- State (2026-12-03): the image path and the fallback work on the board; a real card has not
  yet worked on J12 (one 32 GB UHS card answers CMD0 / CMD8 and ~280 ACMD41 polls with "idle",
  then falls silent ~120 ms after CMD0, at the same time with paced or CS-toggled polling).

### MEGA65 tools over the network (`mega65_ftp`, `etherload`, `m65`)

The upstream [mega65-tools](https://github.com/MEGA65/mega65-tools) reach this board like a real
MEGA65; they act on the SD card the MEGA65 is using (the image or the J12 card). Two routes:

1. **Ethernet, as on a real MEGA65** (the MEGA65 MAC is bridged to the LAN by m65io; the PC needs
   IPv6 on its LAN interface). Once per MEGA65 session: `m65ctl ethremote on` (the MEGA65's DIP
   switch 2; `M65_ETHREMOTE=on` in `m65d.env` makes it permanent), then **SHIFT + £** on the
   MEGA65 keyboard (USB keyboard: Shift + Page Down; from the PC:
   `m65ctl keys 00 80 00 00 00 00 01 00 00`, then `m65ctl keys 00 00 00 00 00 00 00 00 00`), again
   after every reset. Without the MEGA key: with it held the core uses another key table and nothing
   happens. `ETHLOAD.M65` must be in the card's root. The M65Connect GUI uses this same route
   (it finds the MEGA65 by itself, Settings > Connections > LAN Port).
   ```
   etherload --discover                       # -> MEGA65 found at fe80::...%eno1
   mega65_ftp -e -c "dir" -c "exit"           # also: put FILE, get FILE, mount X.D81, ...
   ```
2. **Serial monitor over TCP** (no setting, nothing needed on the card): the module's monitor port.
   ```
   mega65_ftp -l tcp#<module>:4510 -c "dir" -c "exit"
   m65 -l tcp#<module>:4510 ...
   ```
   It switches the MEGA65 to C64 mode for its helper program (like over USB serial).

Both list the card's root in about 2.5 s. Without `-c ... exit` they stay interactive.
Building the tools on Linux: mega65-tools' `make bin/mega65_ftp bin/m65 bin/etherload` needs
cc65, Ophis, mega65-libc (its submodules) and readline / ncurses / libusb / libpng headers.

## SD read cache in the bridge (v4) and 40 MHz SPI

Streaming demos (Hyperballad: "needs an SD card with a read speed of 10 MB/s or more"; MEGApple:
"audio-playback issues with a slow card") stuttered: every sector was one Rockchip round trip.
Measured per sector ~585 us = ~300 us on our side (notice the request by polling + transfer) +
~300 us on the MEGA65 side (its SdCardCtrl runs the SD bus at cpuclock / 2 = 20 MHz). 40 MHz SPI
alone gained nothing (854 KB/s); disabling the SPI controller's runtime PM gave +34 % SPI
transactions/s (+5 % SD rate). A fast real card helps a real MEGA65 by its short access time per
CMD17 -- the cache gives us the same.

- **`rk_bridge` v4**: 16 prefetch slots + the SD_PUT slot in one 16 KB block RAM, a 32-bit LBA tag
  + valid bit per slot. A pending read is compared with all 16 tags; on a hit the emulator is
  switched to that slot and `rd_ready` rises < 1 us later, no Rockchip involved. `0x14 SD_PREF`
  (slot, count 1..7, LBA, data; spidev moves <= 4096 bytes per transaction), `0x15 SD_INVAL`.
  The slot being read is never overwritten; slots tagged in the last two cycles are not used yet
  (the tag compare is registered); writes stay synchronous and invalidate a slot holding that LBA
  (a sector the MEGA65 is writing is not validated by a prefetch). STATUS 54-55 valid bitmap,
  56-57 hit counter, 58 active slot. `sd_emu` is unchanged.
- **`m65io`**: SPI at 40 MHz (linktest clean up to 40, fails at 50; `scripts/sdlinktest.py`:
  0 mismatches); up to 4 interleaved sequential streams (a stream starts with two consecutive
  sectors; 1 stream: all 16 slots, 2: 8 each, 3-4: 4 each; window = part - 2); misses always
  first; `SD_INVAL` at start; `pf`, `pf_hits`, `pf_valid` in m65io.stats. `m65io.service` keeps
  the SPI controller's clock on (runtime PM off).
- Simulation `sim/tb_rk_sd.vhdl` (real MEGA65 SdCardCtrl + sd_emu + bridge + Rockchip model):
  hits while the prefetch transaction is still running, skip protection of the slot being read,
  write invalidation, SD_INVAL, hit counter -- TB_RK_SD_PASS.
- Hardware (`scripts/sdlinktest.py`: the MEGA65's SD controller reads sectors, compared with
  card.img): 200 random + 2 x 300 consecutive sectors, 0 mismatches, 298/300 hits.

| | before | v4 cache |
|---|---|---|
| Hyperballad: sectors to the MEGA65 | ~1,700/s | **3,745/s** (1.87 MB/s), ~100 % hits |
| Hyperballad: new data the demo reads | ~690 KB/s | **917 KB/s**, steady |
| MEGApple (video + music file in turns), 1 stream / 4 streams | 90 % hits | **100 %** hits |

Audio recorded through the capture dongle: no gaps or repeated buffers in the music. The C64 core
uses the same bridge and needs its own build to get the cache.

**Transmit-only sector transfers (2026-11-15).** The Rockchip modules' SPI driver (Linux
`spi-rockchip`) receives with DMA at a burst size taken from the lowest set bit of the transfer
length, so an odd length runs at a third of SCK (Radxa, 49.5 MHz: 3591 bytes with a receive buffer
2,230 us, transmit-only 661 us; `rockchip/disktest/spibench.c`). `m65io` sends SD_PUT and SD_PREF
transmit-only (their MISO bytes were never used) and reads SD_GET as 520 bytes (a multiple of 8).
MEGA65 core on the Radxa rig, sectors read by the MEGA65's own SD controller: sequential 2,304 →
**3,877/s** (+68 %), scattered reads that miss the cache 1,520 → **2,002/s** (+32 %); data compared
with the image (checksums, `scripts/sdlinktest.py` 0 mismatches); writes 1,021 → 1,246/s (+22 %, a
scratch image: pattern and read-back exact). C64 core: D64 mount and write-back (342 sectors) as before
(QNICE-bound), the saved file exact. `M65IO_OLDXFER=1` in
`/root/m65/m65d.env` restores the old transfers. Simulation: `rockchip/disktest/run.sh`.

## SD write guard in m65io (2026-11-14)

A STATUS frame has no checksum.  On 2026-11-13 a VIXEN-32 bitstream on the Radxa rig, read at
49.5 MHz where its MISO is marginal, delivered a frame with the magic intact but the flags 0x08
(card initialised) sampled late as 0x0C (+ write captured): m65io read the freshly configured
bridge's all-zero write buffer and wrote it to LBA 0, the partition table.  Since then `m65io`
serves a write only if
- the link is **verified**: >= 64 clean STATUS frames in a row at the current rate and >= 2 s since
  the last bad frame, bridge outage (JTAG load, core switch), probe or rate change -- after an FPGA
  configuration the first write can be served 2 s after the bridge answers again;
- a **second STATUS read** (three on probation, i.e. within 10 s of such an event, or when the seq
  is that of an idle bridge) shows the same flags, seq, lba, command count and last command, and the
  last command was CMD24/25;
- the block **read twice** with SD_GET is identical (SD_GET restarts at byte 0; the block cannot
  change while the card is busy);
- it is **plausible**: sector 0 and the first sector of every FAT partition listed there must carry
  the boot signature 55 AA (an all-zero partition table is refused).
Refused writes are not acknowledged: the bridge keeps a captured write until SD_WACK, so a write
refused for a transient reason is served on a later poll.  sd_emu clears wr_req only on that ack, so
a write the core gave up on stays flagged while lba/seq follow its next commands; m65io notices that
(the request changed without its ack, "moved on" in the log) and then serves only a proven capture:
the frame before showed the write command decoded and seq advanced by exactly one.  Every frame is
also checked for the bits a bridge always sends as 0 (a late/early sampled frame usually breaks one);
such a frame counts as a lost bridge.  Reads are confirmed by a second frame while on probation only,
so the steady-state read path is unchanged (one STATUS poll per demand read).  SD_INVAL (start,
SIGUSR1, new bitstream) is sent once the bridge answers and checked in the long STATUS.

Log lines now carry the time; `m65io.stats` gained `st_insane` (frames with the magic but impossible
bits), `wr_refused` (= `wr_wait` + `wr_unconf` + `wr_dmis` + `wr_implaus` + `wr_stale`), `rd_unconf`,
`inval_retry`, `link_run`, `link_verified`.  PC test: `rockchip/iotest/run_tests.py` runs the
unchanged m65io against a model of rk_bridge + sd_emu (LD_PRELOAD `fakespi.c`): good traffic,
garbled frames of every kind (zeros, ones, random, shifted, late-sampled, frames that pass every bit
check with a wrong write flag/lba/seq), the 2026-11-13 incident, a write captured during a link
probe, protected sectors, abandoned writes, data mismatch, SIGUSR1 during an outage, polls per read.
`--old <m65io.c>` runs an older m65io for comparison (c744556's writes zeros to LBA 0 in the
incident scenario and damages hundreds of sectors under garbled frames).

## Real-time clock and safe power-off

The board has no RTC chip and no battery.  **`soft_rtc.vhdl`** (MEGA65 core, `qmtechk325t` only)
puts the MEGA65 RTC registers at `$FFD7110-$FFD7116` (seconds, minutes, hours with bit 7 = 24 h,
day, month, year 20yy, day of week; BCD, the R3..R6 layout) and counts by itself from the CPU
clock with month lengths and leap years; until set it reads day 0.  **m65d** sets it from the
Rockchip's NTP-synchronised **local** time (time zone `Europe/Bratislava`, set by
`setup_rockchip.sh`, `M65_TZ=` to change) at a full second, with one monitor command that starts
with the seconds (a seconds write restarts the 1 Hz divider): when the MEGA65 core appears, when
m65io saw the bridge go away (the FPGA was reconfigured), hourly, and on `m65ctl rtc`.
`sim/tb_soft_rtc.vhdl`: leap day, month ends, 2099 → 2000 -- TB_SOFT_RTC_PASS.

**ROM patch**: BASIC 65 reads the RTC (banner, `DT$`, `TI$`) only on board ids below `$0A` and
prints `NO-RTC-2000` on ours (`$D629 = $62`).  `scripts/rom_rtcpatch.py` raises both checks
(`LDA $D629 / CMP #$0A / BCS`) to `#$63`; `make_rom.sh` applies it.  Result: `BASIC 65 V920413
07-NOV-2026 00:00:01`, `DT$` / `TI$` equal to the Rockchip's clock.  Changing the board id instead
would make HYPPO and the tools treat the board as an R3.

**Power-off** (the Rockchip's root file system is on eMMC): **Ctrl+Alt+End** on the USB
keyboard (or `m65ctl poweroff`) → m65d asks **plugd** on the PC with the smart plug to cut the
power → red screen "SHUTTING DOWN - POWER OFF FOLLOWS" → `systemctl poweroff` →
`/lib/systemd/system-shutdown/m65-safe.shutdown` runs once every file system is unmounted or
read-only: it writes the prepared monitor commands over SPI (green "ROCKCHIP HALTED - POWER OFF
NOW") and sends plugd UDP "halted" → plugd cuts the plug 2 s later.  Measured: halted (green)
3 s after the key, power off after 6 s.  m65d builds both messages before sending the red one
(reading the VIC registers right after the red commands collided with their replies: empty
green message), and the green one starts with two CRs (otherwise its first command, the
border, merged with a half line left in the monitor).
- `scripts/plugd.py` (port 4530, accepts only the rig modules' addresses -- an allow-list, `ROCK_IP`
  = "192.168.1.143 192.168.1.215" by default; "halted" and the liveness check come from the module
  that asked): cuts after "halted", or,
  if that never comes, once the Rockchip's kernel has not answered a TCP connect at all for 15 s
  (a reset still counts as alive, so this means halted, not just "sshd stopped"); if the
  Rockchip still answers after 5 min it does NOT cut.  Install once on the PC (user service):
  `ln -sf ~/projects/mega65/scripts/plugd.service ~/.config/systemd/user/ && systemctl --user
  daemon-reload && systemctl --user enable --now plugd`.
- m65d `--plug-host` (default `$M65_PLUG_HOST`, set in the untracked `/root/m65/m65d.env`, e.g.
  `M65_PLUG_HOST=192.168.1.133:4530`; empty = none).  Without
  plugd the screens read "WAIT FOR: SAFE TO SWITCH OFF" / "SAFE TO SWITCH OFF" and you switch
  off by hand.
- The FPGA keeps running until the plug goes; the MEGA65 card writes are on the eMMC within 0.1 s
  anyway (`m65io` `fdatasync`s once writes pause).
- The RTC is only set once the Rockchip's clock is NTP-synchronised (no battery: right after boot
  it is stale -- once it set the MEGA65 to March).

**SPI clock per bitstream**: how fast MISO is clean depends on the build -- one with the MISO
register placed far from its pin failed every status read above 25 MHz, and m65io used to hang
(no monitor, no SD, no reset).  Now `m65io` checks the link (200 status reads) at start, while the
bridge is down and after 3 dropouts in 10 s, and uses the fastest clean rate up to `-s`
(40 → 33 → 25 → 16.7 → 10 MHz; the log says "SPI link at ... (requested rate unreliable)"); the
sockets and stats stay alive while the bridge is away.  While the link runs below the requested
rate, m65io re-tests the faster rates every 5 s ("SPI link back up to ..."; the interval grows
×4 after each case of repeated dropouts): a probe during a bitstream's start-up or a C64-core
session (25 MHz) no longer leaves the MEGA65 slow -- tested: C64 25 MHz → MEGA65 40 MHz.  The XDC now packs the first SCK/MOSI/CS
sampling flip-flops and the MISO register into the I/O cells (`IOB TRUE`, MISO `SLEW FAST`), so
the pad delays no longer depend on placement.  That build: linktest 0 errors in 3000 at 10..40 MHz
(50 fails, as before), `sdlinktest.py` 200 random + 300 consecutive sectors at 40 MHz, 0 mismatches,
298/300 cache hits.

## Attic RAM (DDR3): 8 MB compatible, 64 MB unlocked

The board's 256 MB DDR3 (MT41K128M16, bank 34) provides the MEGA65's attic RAM.
- **After any reset: 8 MB** (`$8000000-$87FFFFF`, mirrored above), exactly like the HyperRAM
  of a real MEGA65, so unmodified software (size probes, mirror tricks) behaves as there.
- **64 MB on request**: `POKE $BFFFFFC,64` (BASIC 65) or `lpoke(0xbfffffc,64)` →
  `$8000000-$BFFFFEF` is RAM, mirrored from `$C000000`. `PEEK($BFFFFFC)` reads the current
  size in MB (8 or 64); writing any other value returns to 8 MB, and so does every CPU reset.
  Software can detect the board by writing 64 and reading 64 back.
- `$BFFFFF0-$BFFFFFF` are controller registers in both sizes, as on a real MEGA65 (its HyperRAM
  controller's registers sit there; it ignores writes to `$BFFFFFC`). The other 15 read 0.
  So in 64 MB mode the top 16 bytes are not RAM; a DMA fill of the last 64 KB block must stop
  16 bytes short, or it rewrites the size register.
- From BASIC 65: `PEEK`/`POKE` with 28-bit addresses and `EDMA` copies/fills (as the memtest
  does); in machine code `LDA [zp],Z` with a 32-bit pointer, or the DMAgic.
- `ddr3_attic.vhdl` implements the `slow_devices` expansion-RAM byte interface (the one the
  hyperram/sdram controllers provide on real boards). Its request side runs on **pixelclock**
  (81 MHz, slow_devices' clock). Each byte access is one masked 16-byte MIG write or one
  16-byte read; the clock crossing uses toggle handshakes. `busy` stays high until DDR3
  calibration completes.
- MIG 7-series from `src/vhdl/qmtech-k325t-cm4_mig_ddr3.prj`: the board's proven DDR3-800 setup
  (from an earlier DDR3 project on this board) with the MIG's own XADC disabled (`fpgatemp` owns the only
  XADC and feeds `device_temp_i`) and its debug ports off. clock200 comes from the core's
  (otherwise unused) eth MMCM. The project script generates the IP.
- Synthesis for this target is **not timing driven** (`-no_timing_driven` in the impl tcl):
  with the MIG and the live expansion-RAM path, synth_design's Timing Optimization phase never
  finished (twice, >20 min). Placement and routing stay timing driven; timing is met.
- Verified on hardware: HYPPO detects it (its probe pattern is at `$8000000` after boot).
  `scripts/attic_test.py [mb]` (8 MB mode + register, unlock, monitor spot tests, every address
  line, boundaries, mirror, back to 8 MB) and the BASIC 65 memtest typed in by
  `scripts/attic_memtest_basic.sh [mb]` (unlock, DMA-fill/verify all 64 KB blocks, every address
  line, mirror, 4 patterns at 500 random addresses; prints **ATTIC RAM OK**). Both default to
  64 MB; `8` tests the compatible mode only. (8 MB build: both passed.)
- **CPU fast path** (as R6's SDRAM controller): every read publishes its 8-byte line to the CPU
  (`slowram_cache_line*`). The CPU's inc/dec toggles trigger silent next/previous-line reads, and
  writes update the published line in place (matched on the physical address, so mirror aliases
  stay coherent). `$D7FE.2` = cache (default on), `.3` = advance prefetch.
  `scripts/attic_bench.py` (8 MB sequential `LDA [$FB],Z` at 40 MHz in C64 mode, A/B on one bitstream):
  cache off 1171 KB/s → **cache on 2084 KB/s (1.8×)** → cache + advance 2395 KB/s (2.05×).
  (C64 mode runs the CPU at 1 MHz until `POKE 0,65`; the benchmark sets it.)
- Simulation: `sim/tb_ddr3_attic.vhdl` (MIG native-UI model over the full address with
  independent `app_rdy`/`app_wdf_rdy`, 81 MHz request side): 8 MB mirrors after reset, size
  register, unlock, all 26 address lines, 64 MB mirror, registers are not RAM and never
  prefetched, reset → 8 MB; worst read 27 cycles against slow_devices' 128-cycle limit.

## K325T extensions: bigger limits, same MEGA65 model

Direction: raise limits the MEGA65 already has, through mechanisms it already has (same
registers, data formats and BASIC idioms), instead of adding new subsystems.  Everything is
**off after every reset**, so the machine is a real MEGA65 until a program asks for more.

**XCTL `$FFD71F0`** (K325T extension control, read/write, cleared by reset; the CPU snoops the
write, `soft_rtc.vhdl` keeps the copy you read back):

| bit | extension | after reset (= real MEGA65) | when set |
|---|---|---|---|
| 0 | **1 MB chip RAM** | CPU/DMA see 384 KB; writes to `$60000-$FFFFF` are dropped | CPU/DMA see `$00000-$FFFFF` |
| 1 | **raster DMA list** | off | DMA list at `$FFD71F4-7` runs every frame |
| 2 | **64 KB colour RAM** | 32 KB, `$FF88000-$FF8FFFF` mirrors `$FF80000-` | 64 KB, separate halves |
| 3 | **unpainted pixels as background** | raster buffer never cleared: unpainted pixels keep an earlier line's, a line ends at its last painted pixel | unpainted pixels show the screen colour, lines run to the full text width (`docs/rrb_list_mode.md`) |
| 4 | **fast RRB painting** | VIC-IV paints 1 pixel per cycle | 2 pixels per cycle: about twice the RRB layers per line |
| 5, 6 | **RRB list mode** v1 / v2 | off | object lists per row / global object table (below) |
| 7 | **fast token path** (with bit 4) | 8 cycles per glyph token, 16 per full-colour glyph | tokens pipelined: 4 per full-colour glyph, 6 per plain glyph |

**XCTL2 `$FFD71F1`** (read/write, cleared by reset; bits 7..1 read 0 and are reserved):

| bit | extension | after reset | when set (only together with XCTL bits 4 and 7) |
|---|---|---|---|
| 0 | **4 px painting** | as XCTL alone | the painter writes 4 pixels per cycle on fast-token-path lines (plain and NCM glyphs 4 cycles instead of 6 / 8), a GOTOX goes as soon as the painter is idle, and the list mode expander builds an object part in about 8 cycles instead of 17: 255 objects on one row fit one raster line without DBLRR (`docs/rrb_list_mode.md`, "4 px painting") |

**1 MB chip RAM.**  The CPU (`gs4510`: `chipram_size`, `chipram_1mb`) and the VIC-IV
(`chipram_size`, a 20-bit fetch port) were already written for up to 1 MB; no board had the
block RAM.  `chipram_k325t.vhdl` keeps the generated, pre-loaded 384 KB (`shadowram-k325t-lo.vhdl`,
made from `shadowram-no-attic.vhdl` by the Makefile, `src/tools/k325t_chipram_lanes.py`) and adds
640 KB as two plain blocks indexed by raw address bits.  All three are four byte lanes, so the
VIC-IV's port can also read an aligned 32-bit word per cycle (the fast token path, bit 7).  The VIC-IV always sees all 1 MB (its pointers already take 28 bits), so e.g.
a full-raster full-colour screen (720x576, 414,720 bytes of unique tiles) now fits.  From BASIC:
`POKE $FFD71F0,1`, then `PEEK`/`POKE`/`EDMA` up to `$FFFFF`.

**Raster DMA list** (a "copper" in DMAgic terms).  With bit 1 set, the DMAgic starts the enhanced
DMA list at `$FFD71F4-$FFD71F7` (28-bit physical address) at VIC-II raster line 0 of every frame.
A job whose option list carries **`$D0 lo` / `$D1 hi`** (new options: wait until raster >= line,
the `$D011.7/$D012` numbering) **suspends** the list and gives the CPU back; at that line the job
resumes at the next instruction boundary.  So split screens, colour bars and per-line scroll or
palette changes are plain DMA jobs (e.g. a 1-byte fill of `$FFD3020`), without timed CPU code,
and BASIC keeps running.  Jobs start only at instruction boundaries, never in the hypervisor; the
CPU's own DMA list address is saved/restored around them; DMA options do not carry over a wait.
`scripts/rasterdma_test.py` builds a 3-band border demo.

**64 KB colour RAM.**  The VIC-IV already decodes `$FF80000-$FF8FFFF` and fetches with 16-bit
colour RAM addresses; real boards have 32 KB (the top half mirrors).  `colourram_k325t.vhdl` adds
the second 32 KB; with bit 2 clear, address bit 15 is forced to 0 on both ports (the mirror).

**Fast RRB painting.**  The VIC-IV draws each raster line's characters (and every raster-rewrite
layer: GOTOX objects, the MEGA65's "sprites from characters") into a line buffer, one pixel per
pixel clock; what does not fit into the line time is cut off.  With bit 4 the buffer is split
into even/odd banks (`viciv.vhdl`, two `ram18x2k`) and the four paint paths (full colour, 4-bit
NCM, mono, multicolour) write two pixels per cycle.  Same picture (0 pixel difference on the
BASIC screen), more layers: `scripts/rrb_stress.py` finds 2 full-width 40-character layers at 1
px/cycle and 3 at 2 px/cycle.  With the bit clear the paint timing is the original one
(the first 47 intro-disk demos compared with the previous build: same pictures; Roguecraft DX
checked with the bit set in-game).

Two pixels per cycle only help where the painter is the limit; every token still goes through
the VIC-IV's token state machine one after the other: 8 cycles for a plain glyph (its 8 pixels
need 4 write cycles), 16 for a full-colour glyph (8 single-byte chip RAM reads).  **Bit 7, the
fast token path** (with bit 4; CHR16 text lines): a decoder reads and decodes the next token
(screen and colour bytes, glyph address) while the current one is fetched and painted, a
full-colour glyph row comes as two 32-bit chip RAM words, and the painter takes the next glyph
in its last pixel cycle.  Per token: full colour 16 -> 4 cycles, NCM 16 -> 8 (16 pixels), plain
8 -> 6, GOTOX ~9; three 80-column full-colour layers (3 x 81 glyphs) 3928 -> 1006 cycles per
line (badline 1505 with the row fetch), so they fit a raster line with room for a dozen
list-mode object parts.  Same pictures as without bit 7 (GHDL: `sim/run_viciv_lead.sh`; board:
`scripts/rrb_list_test.py` case H); with the bit clear nothing changes.

**RRB list mode** (bits 5 and 6, `docs/rrb_list_mode.md`; after upstream issue #747 "Make RRB
even more amazing" and #597).  Raster-rewrite objects moved like sprites: with bit 5 a CHR16
row may end with a LIST token (`$FFFC`) followed by 8-byte entries (X, Y offset, draw mask,
FLIPX/FLIPY, transparent/behind, the address of the object's tokens); the VIC-IV expands them
into the row buffer at the badline (`rrb_list_expander.vhdl`, with a colour row buffer).  With
bit 6 one table of up to 1023 32-byte entries with X **and** Y (`$FFD71F8-FC`: address, count,
HOLD) is snapshotted once per frame and scanned for every row, so a program writes only X/Y and
objects can never tear.  Verified pixel-exact against plain GOTOX rows (`scripts/rrb_list_test.py`,
cases A-M); hardware counters at `$FFD71E0-E3` (`scripts/rrb_diag.py`) count aborts, plain rows,
port collisions, copy/expansion times, late pixels and the painting time per line.  With bit 5 or
6 the VIC-IV paints every raster line one line ahead (two with DBLRR) and shows it a line later,
so objects are complete on the first line of every row too ("First raster line budget" in the
design note).  Demos: `scripts/demos/rrblist65*.bas` (BASIC 65) and `rrblist_b65*.bas` (B65
BASIC).  **Collisions** (list mode v2): once per frame the VIC-IV checks every pair of objects
(boxes from X/Y, width +14, height +5; group masks +7, collides-with masks +15) and reports the
collided objects, each one's first partner and the count at `$FFD71A0-C3`, with an optional IRQ.
**Bullet hell**: list rows have a 2 KB row buffer and the VIC-IV paints while the objects are
still being expanded (the expander uses only idle chip RAM cycles), so 128 one-glyph objects on
one row fit a raster line and 255 fit DBLRR's two lines (with bit 7).
**`$FFD71FD`** (read only) is the K325T extension level: 1 = XCTL bits 0-7, 2 = also the +15
mask and the overlapped painting, 3 = the **v3 table**: 32-byte entries (bytes 16..31 belong to
software: B65's motion block), up to 1023 objects, per-row buckets (the row scan and the
collision pass only visit the objects on a row), a circle test, a pair budget and the register
page `$FFD7200-$FFD72FF` (results for all 1023 objects), 4 = also XCTL2 `$FFD71F1` bit 0 (4 px
painting, above).

Tests: `sim/tb_chipram_k325t.vhdl`, `sim/tb_colourram_k325t.vhdl`, `sim/tb_rrb_list_expander.vhdl`,
`sim/tb_rrb_list_v2.vhdl` (GHDL, all in `sim/run_sim.sh`); on the board `scripts/chipram_test.py`,
`scripts/rasterdma_test.py`, `scripts/rrb_stress.py`, `scripts/rrb_list_test.py`.

## B65 BASIC (BBC BASIC v5 for the MEGA65)

[B65 BASIC](https://github.com/beniacm/b65-basic) is R.T. Russell's BBC BASIC (Z80) v5
re-implemented for the 45GS02: immediate mode, line editor, the BBC program format, 40-bit floats
on the math unit, PROC/FN, the inline 45GS02 assembler, files on the card (incl. its own FAT32
writer), and MEGA65 extensions -- raster-interrupt TIME with EVERY/AFTER timers, SOUND/ENVELOPE
on the SIDs, MODE 1 graphics (320x200x256) with FILL/ELLIPSE, sprites, MOUSE, 28-bit `?`/`!`/`|`
indirection, 60 KB programs in bank 1, arrays in attic RAM.  On a confirmed K325T it enables the
1 MB chip RAM and detects the attic size; a standard MEGA65 is never touched beyond the standard
registers (the standard MEGA65 path is tested in Xemu only).  Everything above was verified on
this rig (its `tests/hw` transcripts equal the Xemu ones; the card is fsck-checked before and after
each file test).  It is the second BASIC for the list-mode demos: `rrblist_b65.bas` /
`rrblist_b65v2.bas` are the B65 twins of the BASIC 65 ones, written with its far-memory `?`/`!`
operators (one 4-byte `!` write moves an object).

`scripts/b65_run.sh` builds it if needed, loads `build/b65.prg` through the monitor and starts it
(fresh reset); `scripts/b65_run.sh demo scripts/demos/rrblist_b65v2.bas` also types a demo (B65
swaps letter case like a BBC Micro, so programs are typed in lower case).  `B65_DIR` points to the
checkout (default `~/projects/bbcbasic65`).

## Ethernet (MEGA65 MAC → LAN through the Rockchip)

```
MEGA65 MAC ─RMII─ eth_vphy ═ rk_bridge ═ SPI ═ m65io ─AF_PACKET─ eth0 ─ LAN (own MAC / DHCP)
(ethernet.vhdl)  (FPGA, 8×2 KB slots/dir)    (C, L2 bridge)
```
- The core's Ethernet MAC was excluded for `qmtechk325t` in `iomapper.vhdl`; it is enabled now.
  `machine` gets `clock50` (RMII) and `clock200` (MAC phase logic) from the eth MMCM, both
  through explicit `BUFG`s (the MIG's IDELAYCTRL needs a buffered clock200, DRC PLIDC-9).
  `{clock50, clock200}` are asynchronous to the core clocks, as in the R6 constraints.
- `eth_vphy.vhdl` is a virtual RMII PHY: it captures MAC TX frames (preamble/SFD stripped, FCS
  kept) into 2 KB slots and sends Rockchip frames to the MAC with preamble/SFD/96-bit gap.
  Bridge v3 commands: `0x40 ETH_TXGET`, `0x41 ETH_RXPUT`, STATUS bytes 16-19 (next frame
  length, free RX slots, drops). The bridge byte index grew to 12 bits for 1518-byte frames.
- The module's vendor kernel has **no TUN/TAP, bridge or NAT**, so `m65io` bridges at layer 2 over an
  AF_PACKET socket on `eth0` (promiscuous; GRO switched off via SIOCETHTOOL). MEGA65 frames go
  out unchanged (FCS checked and stripped). Frames for the MEGA65's MAC (learned from its
  traffic) and broadcasts/multicasts come in, with the FCS appended. Limitation: the MEGA65 and
  the module itself can't talk directly. The x86 host, the LAN and the internet can.
- MEGA65 side: `$D6E0` 0→3 starts the MAC, `$D6E5=$10` accepts broadcasts, MAC at `$D6E9-$D6EE`.
  TX: frame at `$FFDE800`, length `$D6E2/3`, `$D6E4=1`. RX: `$D6E1.5` = frame waiting, a
  **0→1 edge** on `$D6E1.1` releases/advances the buffer (the MAC blocks RX while all 4 are full).
- Verified on hardware: `scripts/eth_test.py` → **ETH PASS**. A UDP broadcast built by the MEGA65
  reaches the x86 host over the LAN, and a host broadcast lands in the MEGA65 RX buffer.
  Simulation: `sim/tb_eth.vhdl` (RMII MAC model, 60/100/1514-byte frames both ways).

## C64 core (C64MEGA65 V5.2 port)

`c64mega65/` = github.com/MJoergen/C64MEGA65 (tag V5.2-release), local branch
**`qmtech-k325t-cm4`** (separate repo, not tracked here). Build: `c64mega65/K325T/build.sh`
(~8 min) → `K325T/bin/c64_k325t_cm4.bit` (`build.sh radxacm3` for the Radxa CM3, see "Radxa CM3
variant"). The QNICE firmware needs the assembler built once
(`M2M/QNICE/assembler/qasm*`) and `dist_kit/sysdef.asm` (from `M2M/QNICE/monitor`).

| piece | role |
|---|---|
| `K325T/avm_mig.vhd` | M2M Avalon bus (HyperRAM interface) → MIG DDR3 native UI |
| `K325T/m65kbd_emu.vhd` | MEGA65 keyboard serial link, answered from the bridge's matrix |
| `K325T/gen_top.py` + `top_qmtech_k325t_cm4.tpl.vhd` | top generated from the R6 top: clocks, MIG, bridge, SD emulator, flash, IPROG |
| M2M `framework.vhd` | generics `G_EXT_HR` (external memory), `G_TMDS_INVERT` (J11), `G_NO_I2C` |

**REU: 16 MB** (menu "Simulate REU 16MB"; upstream: 1750 with 512 KB). MiSTer's `reu.v` already
supports 16 MB (`cfg = "11"`); `reu_mapper` no longer wraps at the MEGA65's 8 MB HyperRAM and
puts REU bytes 0-$FFFFFF at DDR3 4-20 MB (the M2M framework uses 0-4 MB; the CRT buffer shares
the 4 MB start, but CRT and REU are alternative expansion-port modes). `sim/tb_c64_reu.vhdl` uses
a full-address MIG model and checks blocks that would alias at 512 KB / 4 MB / 8 MB plus the top
block (fails with the old mapper, as it should).

Works on hardware: BASIC, keyboard, menu (HELP), SD/D64 load + save, REU, EasyFlash cartridges
(Eye of the Beholder, Metal Warrior Trilogy), disk games (Metal Warrior), joysticks and the
**1351 mouse** (USB mouse → evdev → SID POT values, port 2; `m65ctl mouse dx dy [btn]`).
Files live in `/c64` on the card (the MEGA65 card's FAT32 partition serves both cores).

DDR3 bridge bugs found on the way (both in `avm_mig.vhd`, simulated with `sim/tb_c64_reu.vhdl`):
- **MIG write order** (UG586): write data may come at most 2 cycles after its command. Under
  `app_wdf_rdy` back-pressure it came later. Data now goes first. `ddr3_attic` had the same bug.
- **No new command in the cycle of a read's last beat**: M2M's `avm_arbit` miscounts and read
  beats reach the wrong master. The HDMI scaler then waited forever (frozen picture while the
  C64 ran on), and the CRT parser read garbage ("Wrong CRT/CHIP header"). Afterwards 20/20
  cartridge loads OK.

## Amiga core (AExp port)

`aexp/` = github.com/sy2002/AExp (Amiga 500 OCS/PAL, MiSTer Minimig on M2M; V1), local branch
**`qmtech-k325t-cm4`** with the port in `aexp/K325T/` (separate repo, git-ignored here; recipe =
the C64 port: DDR3 for the HyperRAM, bridge, keyboard emulator, SD emulator).  Build:
`aexp/K325T/build.sh radxacm3` → `K325T/bin/aexp_k325t_cm4_radxacm3.bit` (`build.sh` alone = Luckfox
pins).  Chip/slow RAM and Kickstart stay in block RAM as upstream, so the Amiga is cycle-for-cycle
the upstream core (`K325T/PORTING.md`).  Bridge core id **3**; m65d then maps a PC keyboard for
AExp's keyboard mode (host-master builds: the menu's Keyboard radio, read by the Linux shell --
"MEGA65" = the legends, PC keys typed as printed; "Amiga" = positional; QNICE builds: positional)
and sends the USB mouse as position counters that `amiga_mouse.vhd`
turns into quadrature on port 1 (pads: first pad on port 2).  Flash slot 1 holds either the C64 or
the Amiga core: `M65_SLOT1=amiga|c64` in `/root/m65/m65d.env` tells m65d which (Ctrl+Alt+F2 /
`m65ctl core slot1`); both bitstreams are kept in `/root/m65/bit/`.  On the Radxa CM3 board slot 1
holds the Amiga core since 2026-11-11 (`M65_SLOT1=amiga`); back to the C64:
`m65flash.py write 1 /root/m65/bit/c64_k325t_cm4_radxacm3.bit` and `M65_SLOT1=c64`.
`m65ctl amiga status|import|screen`: the Linux shell's state (with machine, Kickstart and the menu's
CFM words), the Kickstart/ADF import, and `screen` = the shell's own text cells as one JSON line
(rows, highlighted and greyed rows, the overlay window) for menu checks without HDMI capture.

Card: **`/amiga/kick.rom`** = your Kickstart 1.3 (262,144 bytes, raw, no byte swap; not in git),
ADF images in `/amiga`, settings in `/amiga/aexp-V1.cfg`.  Help opens the menu, "ADF:" + Space
the file browser.  Test tools in `aexp/K325T/tools/`: `aexp_demo_test.py` (mounts demo ADFs and
records the HDMI output), `mk_writetest_adf.py` / `mk_inputtest_adf.py` / `mk_kbdtest_adf.py`
(boot-block test floppies for disk writing, joystick/mouse ports and keyboard.device).
Measured on the Radxa CM3 board (2026-11-11): timing met (WNS +0.114 ns), 380.5/445 RAMB36,
FPGA 51-52 C; Kickstart 1.3 boot, ADF read and write-back, keyboard (keyboard.device matrix),
mouse and joystick ports, and the demos State of the Art, Enigma, Arte, Eon and Batman Rises
(two-disk demos with the disk swap) run from flash slot 1.

**Phase 2** (2026-11-11, `aexp/K325T/PORTING.md` "Phase 2", commits 656ca38, 3fc2dec, 11bf756):
the K325T's room adds, in the menu "RAM: ..." (Amiga Hardware): Kickstart **512 KB** (2.04,
3.1 A500/A600 as `/amiga/kick.rom`; size detected from the image), **ECS** chipset, **1 MB chip**
RAM, and **2/4/8 MB Zorro II fast RAM** in DDR3 (16 KB LUT-RAM cache; an expansion card, not
cycle-equivalent).  Defaults = the A500 above (unchanged chip-bus timing; SysInfo and demo
regression checked).  Its settings live in `/amiga/aexpk325.cfg`; `/amiga/aexp-V1.cfg` stays for
V1.  Flash slot 1 holds the phase-2 core since 2026-11-11, since 23:00 the build with the two reset
fixes (`qmtech-k325t-cm4` aaf096b, `/root/m65/bit/aexp_k325t_cm4_radxacm3.bit`, md5 9a1a0c3e...; the
build before them is kept as `aexp_p2_11bf756_k325t_cm4_radxacm3.bit`); the V1 bitstream is kept as
`/root/m65/bit/aexp_v1_k325t_cm4_radxacm3.bit` (the way back:
`m65flash.py write 1 /root/m65/bit/aexp_v1_k325t_cm4_radxacm3.bit`).  The card also holds the
user's Kickstarts `/amiga/kick13.rom`, `kick204.rom`, `kick31.rom` (copy one to `kick.rom`) and
`sysinfo.adf` (`aexp/K325T/tools/mk_sysinfo_adf.py`: Kickstart version, chipset ids, memory list,
CPU timing, fast RAM test; `--decode` reads a capture).

**Since 2026-11-13 14:05 flash slot 1 holds the host-master build with the Linux menu** (`build_lx1_radxa`,
md5 bd793b32..., kept as `/root/m65/bit/aexp_lx1_k325t_cm4_radxacm3.bit`): QNICE is not in the bitstream, the
M2M menu runs in m65d (`rockchip/lxshell/`, branch amiga-lxshell), the menu data file lives in
`/root/m65/menus/`, Kickstart / ADFs / `amiga.settings` in `/root/m65/amiga/`.  The previous QNICE build is
still `/root/m65/bit/aexp_k325t_cm4_radxacm3.bit` (the way back: `m65flash.py write 1` with it, and harness
main's m65d).

Menu data files: `rockchip/lxshell/menus/aexp_<id>.menu`, one per menu id (= CRC-32 of the file, the id the
bitstream reports; `menu_gen.py` writes the file next to each build); `setup_rockchip.sh install` copies all of
them to `/root/m65/menus/` (other files there are kept), `check` compares them.  `aexp_E6132EE0.menu` = the
Linux-menu builds (lx1, ...); `aexp_AA719CD5.menu` = the same menu plus **"Fast 68020"** (line 88, Amiga Hardware
submenu, settings key `CPUFAST:Fast 68020`): the second CPU on its own clock (aexp a1200-fastclk, fc6 and later).
That line changes the machine like RAM / chipset / CPU / IDE: the shell holds the core, writes, releases = one
cold boot.  A settings key the running menu does not have (e.g. "Fast 68020" under the older menu) is kept and
written back, so the setting is in effect again under a bitstream that has the line.

## X16-compatible core (core id 5): the module side

The X16-compatible core is built outside this repository; on the module it is bridge core id **5**
(`m65ctl core x16`, or flash slot 1 with `M65_SLOT1=x16`).  The daemons support it with
`rockchip/m65x16.py` (bridge mailbox `0x90 CORE_PUT`, key numbers, packets), `rockchip/m65x16card.py`
(file operations) and `rockchip/x16/x16part.py` (card partition tool):

- **ROM:** `M65_X16_ROM` (default `/root/m65/x16/rom.bin`; your file, never in git) is loaded through
  the bridge while the machine is held, whenever the core waits for a ROM (after configuration, after
  an m65d restart).  The clock is set at every machine start and hourly once NTP is synchronised.
- **NVRAM** (the clock chip's 64 bytes): preloaded from `M65_X16_NVRAM` (default
  `/root/m65/x16/nvram.bin`) before the machine starts, written back only when it changed, at most
  once per 10 s and after 3 s without a change.
- **Power-off / reset requests** of the machine: a power-off shuts the module down like
  Ctrl+Alt+End (`M65_X16_POWEROFF=poweroff`, the default; any other value only logs it).
- **Input:** USB keys go to the core as PC key numbers (the X16 keyboard is a PC keyboard; Ctrl+Alt
  hotkeys stay hotkeys), up to four USB pads as SNES pads (pad 1 = the first one plugged), the mouse
  as PS/2 packets.  Scripted: `type` / `typecase` (US layout), `key NAME` (also `RUNSTOP` = Pause/Break,
  `40/80`, `MENU`, `ESC`, F1..F12), `keys` (the MEGA65 matrix form decoded back to PC keys),
  `pckeys CODE,...` (the PC keys held, Linux key codes in press order; 0.5 s / 30 per s repeat, Pause
  never repeats), `mouse dx dy b`.
- **Card:** m65io serves the card that belongs to the running core and decides again on every core
  change.  For core 5, `M65_X16_PART=<1..4>` serves that MBR entry of the MEGA65's card as a window
  (type `M65_X16_PART_TYPE`, default `da` "non-FS data", which HYPPO, the freezer and the X16's DOS
  ignore; inside the card, no overlap); without a usable entry `M65_X16_IMAGE=<file>` is served whole,
  and without either no card.  The MEGA65's card is never handed to core 5.  Refused writes are
  answered with `SD_WNAK` on bitstreams with X16 interface version 4 or later (the X16's DOS reports
  an error instead of hanging); `m65ctl status` shows `img=<device>#p<n>@<start>+<length>`, `wr_nak=`,
  `x16_ifver=`.
- `rockchip/x16/x16part.py shrink|addp3|format|fill|info|manifest|extract|undo` makes that partition
  inside an existing MEGA65 card: shrinks p1 in place (no data moves), adds entry 3 (type `da`)
  between p1 and the MEGA65 system partition, formats the X16's own FAT32 card in it (`mkfs.fat`)
  and fills it (mtools).  Every writing step is a dry run without `--apply`, and saves each sector
  it changes first (`--save DIR`, `undo`).
- **Commands:** `x16card ls|df|get|put|rm|mkdir ...` (the X16's card through mtools; a write while
  core 5 runs holds the machine in reset and restarts it; uploads come from `/run/m65/upload`, RAM),
  `x16prg NAME [run]` (a PRG straight into RAM, X16 interface version 3 or later), `x16peek ADDR [N]`
  (low RAM from the core's shadow, version 5), `x16state` (`input` = the screen editor waits for a
  line, `running`, `halted`, `reset`, `norom`, `unknown`), `x16keylog` (the last 32 key numbers sent, JSON) and
  `caps` (what this m65d supports, one line; the browser viewer reads it).
- **Picture:** the X16 bitstream shows the Linux picture too (`view linux`, `kbdmap`: one PC-shaped
  map with the X16's legends, read at run time from the ROM file).  `view core` = the running
  core's own picture on every core.

m65d also queues a `core` request that arrives while a switch is still in progress and applies it
when the switch has finished (before, a `core slot1` 0.5 s after `core mega65` was lost).

## Standalone: both cores in flash, switched from the Rockchip

No PC or JTAG is needed in normal use:

1. Power on → the FPGA loads the **MEGA65 from flash slot 0**.
2. The Rockchip boots and `m65d.service` starts m65io + m65d, then resets the core once
   (`m65_bootreset.py`): the FPGA boots in ~1 s, long before the card is served, and HYPPO
   would otherwise stop with "SD CARD IS NOT SDHC".
3. The MEGA65 comes up in its menu system.

| USB keyboard (not passed to the core) | `m65ctl` | |
|---|---|---|
| Ctrl+Alt+F12 | `core toggle` | MEGA65 ⇄ the slot 1 core (C64, Amiga or X16) |
| Ctrl+Alt+F1 / F2 | `core mega65` / `core slot1` | (`core c64` / `core amiga` / `core x16` name it; `M65_SLOT1` in m65d.env says which is there) |
| Ctrl+Alt+Del | `reset` | reset the running core |
| Ctrl+Alt+End | `poweroff` | shut the Rockchip down safely, then plugd cuts the smart plug (see below) |

Flash (S25FL128L, 16 MB), written from the Rockchip with `rockchip/m65flash.py` while either core
runs (16 MB read 15 s, a 6 MB core about 1 min including verify):

| slot | address | content |
|---|---|---|
| 0 | `0x000000` | MEGA65 core (boots at power-on) |
| 1 | `0x800000` | 4 KB `$FF`, then the C64 core or the Amiga core (Radxa CM3 board since 2026-11-11: Amiga) |

- The 4 KB `$FF` in front make HYPPO's flash check see slot 1 as *empty*. A valid `.cor` there
  would be auto-started at power-on; anything else gives "slot 1 messed up". The FPGA skips the
  `$FF` bytes before the sync word.
- **WBSTAR for SPI is the byte address >> 8.** An unshifted address left the FPGA unconfigured
  (DONE low, no fallback). Both bitstreams set `CONFIGFALLBACK`.
- Upstream megaflash bug fixed (`mf_utility.c`): `$D629=$62` was split into "minor 6, model 2"
  = MEGA65 R2 with 4 MB slots. Ids ≥ `$20` are now whole bytes, so this board gets 8 MB slots.
- The original flash content is backed up in `flashbackup/flash_backup_20261106.bin` (git-ignored).
- Core switching: MEGA65 → C64 through the serial monitor (`$D6C8..$D6CB` = address >> 8,
  `$D6CF`←`$42`); C64 → MEGA65 through bridge command `60` (`rk_iprog`, own ICAPE2).

## Rebuilding the Rockchip from scratch

Everything the Luckfox Core3566 needs beyond its stock image; `rockchip/deploy/setup_rockchip.sh
check` compares a board with this list (read-only) and passed on the current board (2026-11-06).

1. **Base OS**: the stock Luckfox Core3566 Debian 10 (buster) eMMC image (rootfs of 2023-09-13,
   vendor kernel 4.19.232, hostname `linaro-alip`, login `linaro`/`linaro`, passwordless sudo).
   It already has python3 `spidev` 3.6, gcc and python3-dev; nothing else is installed for this
   project (`dosfstools` came with the qmtech SD work, not needed here).
2. **Boot partition (p3)**: `rockchip/boot_dtb/boot_sd.img.xz` (raw sha256 `35f646ee…`; flash
   recipe and recovery in `rockchip/boot_dtb/README.md`): the stock DTB plus the BT1120 video and
   sdmmc2 edits of the earlier bring-up, BT1120 mode 720x576@50. The BT1120 output carries the
   Linux picture into the MEGA65 bitstream (linux_fb); the sdmmc2 edit is unused. With the factory
   image (`p3_boot_backup.img.xz`, same directory) everything except the Linux picture should work,
   untested.
3. **Access**: a fixed DHCP address (the scripts default to `192.168.1.143`, `M65_HOST` overrides);
   install the PC's SSH key for `root` (`ssh-copy-id linaro@…`, then
   `sudo cp ~linaro/.ssh/authorized_keys /root/.ssh/`) and **change the default `linaro` password**.
   The image's sshd is socket-activated (one `ssh@.service` per connection) and each instance
   deleted `/run/sshd` when it ended, so about half of all back-to-back ssh/scp calls failed with
   `kex_exchange_identification: Connection reset by peer`; `setup_rockchip.sh install` adds a
   drop-in (`RuntimeDirectoryPreserve=yes`). Measured: 20 of 40 failed before, 0 of 90 after.
   Optional: a smart plug driven from the PC for power-off (`scripts/plugd.py`; `PLUG=` is the
   command that switches it, e.g. a Matter or Tasmota client).
4. **This repo's files**: `rockchip/deploy/setup_rockchip.sh install` copies the scripts and
   `m65io.c` to `/root/m65`, builds `m65io`, installs `/boot/config.txt` (`deploy/config.txt`:
   `spi3cs1=on` enables SPI3 → `/dev/spidev3.0`, the rest switches stock overlays off; the old file is
   kept as `config.txt.pre-m65`), installs `m65d.service`, `m65io.service` and
   `m65-bootreset.service` (mode 644) and enables them. Then reboot: both daemons run ~6 s after
   the kernel starts, the core is reset once the card is served.
5. **SD card**: create `/root/m65/card.img` as in "SD card and ROM" above (format with HYPPO, then
   `scripts/sd_populate.sh`), add `/c64` for the C64 core and the games. Not in git (copyrighted
   ROMs and games); back it up separately.
6. **FPGA flash**: slot 0 / slot 1 with `m65flash.py write` ("Standalone" above). Back up the
   original flash contents first (`m65flash.py backup`).
7. `rockchip/deploy/setup_rockchip.sh check` → `== root@192.168.1.143 matches the repo`.

On both modules `install` keeps the journal in RAM (`journald.conf.d/m65-volatile.conf`, and
removes the persistent journal files of the image's first boots from `/var/log/journal`),
`m65io` writes its twice-a-second stats to `/run/m65io.stats` (`/root/m65/m65io.stats` is a link
to it), and the event logs of `m65io` and `m65d` go to RAM as well: `/run/m65/m65io.log`,
`/run/m65/m65d.log` (the previous run's as `.log.1`; `/run/m65` comes from
`/etc/tmpfiles.d/m65-run.conf`; `/root/m65/m65io.log` and `m65d.log` are links).  They are lost
at power-off: stream them to the PC when a crash has to be caught
(`ssh root@<module> tail -F /run/m65/m65d.log > m65d.log`).  Nothing writes to the module's flash
continuously.  (Installed and checked on the Radxa CM3; the Luckfox has not been re-installed
since: its logs still go to `/root/m65` until `install` is run there.)

On a **Radxa CM3** the same script sets the module up differently (overlays instead of
`config.txt` and a boot image): see "Radxa CM3 variant" below.

On both boards `install` writes `M65_PLUG_HOST=192.168.1.133:4530` (override with `M65_PLUG_HOST=`,
empty = no plugd) into `/root/m65/m65d.env` (other lines there are kept) and `check` compares it.

## Radxa CM3 variant (second carrier)

A second QMTech XC7K325T CM4 carrier runs with a **Radxa CM3** (RK3566, board revision V1.3x) in
the CM4 socket instead of the Luckfox Core3566.  Same deployment, daemons, card image, demos and
tools; what differs is which RK3566 pads the module puts on the 28 CM4 lines, so the FPGA cores
and the module's device-tree setup differ.  Everything in this section was set up and measured
on 2026-11-10/11 (module at `192.168.1.215`; the PC scripts take `M65_HOST=192.168.1.215`).

### The 28 CM4 lines on both modules

| BCM | FPGA | Luckfox pad | Luckfox use | Radxa CM3 pad | Radxa CM3 use |
|---:|---|---|---|---|---|
| 0 | C12 | GPIO3_B6 | video data 12 | GPIO4_B4 | video clock |
| 1 | B11 | GPIO3_B5 | video data 11 | GPIO4_B5 | free |
| 2 | C18 | GPIO3_B4 | video data 10 | GPIO0_B6 | free |
| 3 | D18 | GPIO3_B3 | video data 9 | GPIO0_B5 | free |
| 4 | E18 | GPIO3_B7 | free | GPIO3_D5 | video data 7 |
| 5 | C11 | GPIO3_C0 | free | GPIO4_B1 | free |
| 6 | D10 | GPIO4_C4 | free | GPIO0_C5 | free |
| 7 | B12 | GPIO3_A5 | video data 4 | GPIO4_C5 | free |
| 8 | A12 | GPIO3_A4 | video data 3 | GPIO4_A6 | **SPI CS** |
| 9 | D14 | GPIO3_C2 | video data 14 | GPIO4_B0 | **SPI MISO** |
| 10 | C13 | GPIO3_C1 | video data 13 | GPIO4_B2 | **SPI MOSI** |
| 11 | D13 | GPIO3_C3 | video data 15 | GPIO4_B3 | **SPI CLK** |
| 12 | A10 | GPIO3_B2 | video data 8 | GPIO4_C0 | free |
| 13 | E10 | GPIO3_B1 | video data 7 | GPIO0_C6 | free |
| 14 | C17 | GPIO0_D1 | debug console TX | GPIO0_D1 | debug console TX |
| 15 | A15 | GPIO0_D0 | debug console RX | GPIO0_D0 | debug console RX |
| 16 | B10 | GPIO3_A6 | video clock | GPIO4_A7 | free |
| 17 | D16 | GPIO3_B0 | video data 6 | GPIO0_C7 | free |
| 18 | B15 | GPIO4_C6 | **SPI CS** | GPIO3_C7 | video data 1 |
| 19 | B9 | GPIO4_C5 | **SPI MISO** | GPIO3_D0 | video data 2 |
| 20 | A9 | GPIO4_C3 | **SPI MOSI** | GPIO3_D2 | video data 4 |
| 21 | A8 | GPIO4_C2 | **SPI CLK** | GPIO3_D1 | video data 3 |
| 22 | C14 | GPIO3_C5 | free | GPIO0_C3 | free |
| 23 | A14 | GPIO3_A1 | video data 0 | GPIO3_D4 | video data 6 |
| 24 | B14 | GPIO3_A2 | video data 1 | GPIO3_D3 | video data 5 |
| 25 | A13 | GPIO3_A3 | video data 2 | GPIO3_C6 | video data 0 |
| 26 | C9 | GPIO3_A7 | video data 5 | GPIO0_C2 | free |
| 27 | D15 | GPIO3_C4 | free | GPIO0_B7 | free |

- **SPI**: Luckfox `spi3` M1 on BCM18-21, Radxa `spi3` M0 on BCM8-11; both are `/dev/spidev3.0`.
- **Video** (the Linux picture into `linux_fb`): Luckfox 16-bit BT1120 (17 lines), Radxa 8-bit
  **BT.656** on BCM0 (clock) and BCM25/18/19/21/20/24/23/4 (D0..D7).  On the CM3 the Luckfox's
  BT1120 pads drive the module's own Ethernet PHY; VOP_BT656_M1 is the only video output that
  reaches the FPGA.
- **BCM7** = GPIO4_C5, an ordinary 3.3 V pad, although Radxa's pinout sheet says SARADC_VIN3
  (schematic V1.31A: CM4 pin 37 = net 4G_DISABLE = GPIO4_C5; VIN3 only reaches the module's third
  connector).  BCM14/15 are the module's debug console on both modules: the FPGA never drives them.
- All Radxa pads on the 28 lines are 3.3 V.  **Do not load one module's bitstream with the other
  module fitted**: each drives its SPI MISO on a line that is a module output on the other.

### Pin test (JTAG)

The private lab repository has a pin test for any module in the socket: a small FPGA design
(`gpio_jtag_test.v`) leaves all 28 pads as inputs with a weak pull-down and lets JTAG read them
and set output enable + value per pad; `cm_pin_test.py --map radxa-cm3 --host root@HOST` drives
every line 1,0,1,0 from the FPGA and reads all pads on the module (GPIO registers via `/dev/mem`),
then drives it from the module (sysfs) and reads it over JTAG, reports any other line that moves
(shorts), and never drives a pad the module's kernel owns.  Result (three runs, PASS): 26 lines
both ways, no crosstalk; BCM14 module → FPGA (console bytes); BCM15 idle level only; BCM7 module
→ FPGA only (the FPGA was not allowed to drive it while it was thought analogue).

### Module OS and flashing

Radxa's Debian 12 image **`radxa-cm3-rpi-cm4-io_bookworm_kde_r2`** (`…output_512.img.xz`,
unpacked; check it against Radxa's `r2.sha512sum`), kernel 6.1.84-18-rk2410-nocsf, written to the
eMMC from the PC with **rkdeveloptool**, the module in maskrom on the carrier's mini-USB port
(USB 2207:350a):
```
rkdeveloptool db rk356x_spl_loader_ddr1056_v1.10.111.bin
rkdeveloptool wl 0 radxa-cm3-rpi-cm4-io_bookworm_kde_r2.output_512.img
rkdeveloptool rd
```
Downloads, schematic (`RADXA_CM3_V1.31A_SCH_20221010.pdf`) and pinout sheet are kept in
`ext/radxa-cm3/` (git-ignored).  Default users `radxa`/`radxa` and `rock`/`rock` (change them);
install the PC's key for `root`.  The default target stays multi-user (no desktop); wired
interface `end1` (DHCP); Wi-Fi and Bluetooth are switched off (rfkill, `nmcli radio wifi off`,
bluetooth + wpa_supplicant disabled).

### Install

`rockchip/deploy/setup_rockchip.sh install root@HOST`, then reboot, then `check root@HOST`.  The
script detects the module from `/proc/device-tree/model`.  On the CM3 there is no
`/boot/config.txt` and no boot partition image; instead `install`:
- enables Radxa's overlay `rk3568-spi3-m0-cs0-spidev` (renames the `.dtbo.disabled`,
  `u-boot-update`) → `/dev/spidev3.0`;
- compiles the BT.656 picture overlay `rockchip/cm3/bt656-576p50.dts` with `dtc` on the PC and
  installs it to `/boot/dtbo` (`M65_BT656=bt656-576i50` for the interlaced fallback); it turns the
  module's own HDMI off (see `rockchip/cm3/README.md`);
- `apt`-installs `python3-spidev`/`python3-dev` and `kbd` (m65d's `loadkeys`) if missing;
- disables the image's desktop-era units that a headless bridge box does not need (cups,
  samba-ad-dc, avahi, rknpu2, rkaiq_3A, udisks2, upower, accounts, rtkit, the Chromium helper,
  fwupd/apt-daily/man-db timers -- the daily jobs rewrote tens of MB on the eMMC -- and
  radxa-adbd, which restart-looped every 5 s); the mDNS name is gone with avahi: use the address.
- puts NetworkManager's state directory in RAM: NetworkManager rewrote its DHCP lease file
  `/var/lib/NetworkManager/internal-*.lease` at every renewal (every 15 min with this router, ~250
  eMMC sectors each, a new file + rename).  `m65-nm-ram.service` (before NetworkManager) mounts a
  tmpfs over the directory and seeds it from the persistent copy `/var/lib/m65-nm` (made by
  `install` from the live directory): `secret_key`, `NetworkManager.state` (Wi-Fi off) and the
  last lease survive reboots, so the module asks for the same address (INIT-REBOOT, DHCP client-id
  `01:<MAC>` before and after, checked with tcpdump) and keeps 192.168.1.215.  At shutdown files
  whose content changed are copied back (normally none).  Measured: renewals now write nothing
  (ftrace: no NetworkManager inode on the eMMC; `/proc/diskstats` unchanged across the renewal).
  Still written, not periodic: `/etc/resolv.conf` when the link goes down/up (DNS changes), and
  systemd-timesyncd's clock-file stamp at each NTP synchronisation (left: it keeps the clock from
  going backwards at boot on a board without RTC; systemd 252 cannot restrict it to shutdown).
- puts `/tmp` in RAM: `rockchip/tmp-m65.mount` -> `/etc/systemd/system/tmp.mount` (tmpfs, 256 MB,
  64 k inodes; Debian 12's own unit would allow half the RAM).  On the image `/tmp` was a directory
  of the root file system, so every service with `PrivateTmp=` (logind, timesyncd, haveged,
  timedated ...) created and removed directories on the eMMC when it started and stopped.
  `/var/tmp` stays persistent (by definition).  m65d no longer runs `timedatectl` to learn whether
  the clock is synchronised (it reads `/run/systemd/timesync/synchronized`): each call started
  systemd-timedated, whose PrivateTmp directories in `/var/tmp` were created on the eMMC and
  removed again 30 s later.  Measured with ftrace after the change: an m65d stop + start dirties
  no inode and commits no journal transaction (`aexp4_iotrace.sh`-style trace of
  `ext4_mark_inode_dirty` / `block_rq_issue`; the only write in the window, 8 sectors, was the
  checkpoint of an older transaction).  The Luckfox (Debian 10) is not changed by this.

`check` also verifies that spi3 owns its four pads and the BT.656 encoder the nine video pads,
that DPI-1 is live (VP2 720x576 BT.656, `dclk_vop2` 54 MHz), and warns about re-enabled units.
By hand: `apt install evtest ethtool mtools xxd wget make libdrm-tests`, then
`deploy/build_tools.sh` for cc65.  The card image is built as in "SD card and ROM".  On a fresh
card HYPPO on this core skips ONBOARD ("K325T: NO CONFIG, USING DEFAULTS"); the config sector
(PAL 50 Hz, enhanced, CRT emulation) was written to match the first board's card.

### FPGA cores

- MEGA65: `mega65-core` branch **`qmtech-k325t-cm4`** (the Radxa target is merged there since
  2026-12; the branch `radxacm3` is kept at the same commit), `make bin/qmtech-k325t-cm4-radxacm3.bit` (the
  Makefile generates the project from the default one, replacing the CM bus section of the pin
  file with `src/vhdl/qmtech-k325t-cm4-radxacm3-bus.xdc` and setting the top generic `bt656`;
  receiver `src/verilog/bt656_video.v`).  Timing met, WNS 0.417 ns, 7,640,174 bytes.  The
  receiver's test bench: `sim/bt656/tb_bt656_video.v` (Icarus Verilog, run line in its header;
  progressive/interlaced, chroma-/luma-first) → `TB_BT656_PASS`.
- C64: `c64mega65/K325T/build.sh radxacm3` → `K325T/bin/c64_k325t_cm4_radxacm3.bit` (bridge on
  A12/D14/C13/D13).  WNS +0.258 ns, 6,214,257 bytes.
- Flash as on the first board: MEGA65 in slot 0, C64 in slot 1 (`m65flash.py write 0|1`); the
  board's original flash was backed up first (`flashbackup/`, git-ignored).

### Measured on the CM3 board

- Pin test: 26 lines both ways (above).
- SPI link (`linktest.py`, 3000 pairs): 0 errors at 25, 33.4, 40 and 50 MHz requested.  The real
  clock differs on this module: `clk_spi3` is 198 MHz with an even divider, so the steps are
  24.75 / 33 / 49.5 MHz and the **"40 MHz" that m65io uses is really 33 MHz** (50 is capped by the
  overlay's spi-max-frequency).  `sdlinktest.py`: 0 mismatches, 298/300 read-cache hits.  C64
  core: 0 errors at 25/33.4/40 MHz requested.
- 49.5 MHz for every core (2026-11-13): needs a 5 ns receive sample delay in the SPI3 overlay; without
  it every STATUS read failed.  `M65_SPI_RSD=5 M65IO_HZ=50000000 rockchip/deploy/setup_rockchip.sh
  install root@<radxa>` writes the overlay (only if it differs; the board's own copy is kept once in
  `/root/m65/backup`) and the rate, then reboot; `check` names the installed variant and reports a
  rate above 33 MHz without the delay.  `M65_SPI_RSD=` (empty) puts Radxa's overlay back.  The
  Luckfox stays at 33 MHz (no such option there).
- Regression, figures equal to the first board: `smoke_test.sh` SMOKE PASS, B65 SELFTEST 14/14,
  `board.py smoke` 34/34, `board_v3` 20/20, swarm2/bounce6/parallax6/jumper move; **GHZ** acts
  1500/3, 1556/0, 1401/14 frames/late, 0 one-frame glitches in 105 s.
- Cold start from the plug: HYPPO on HDMI after 1.5-2.5 s, MEGA65 menu at **~26 s** (first board:
  ~30 s); services, RTC (after NTP) and the Linux picture come up by themselves.
- Linux picture: BT.656 **576p50** locked (576 lines, 720 px, 50 fps, 54.1 MHz); a test pattern
  arrives **pixel-exact** (150 identical frames); falling capture edge (default) has the margin;
  Ctrl+Alt+Insert switches picture and keyboard.
- C64 core from slot 1: C64 BASIC, `/c64` served, D64 `LOAD`/`RUN`; Ctrl+Alt+F1/F2/F12 switch
  cores.
- Safe power-off: Ctrl+Alt+End (injected) → red → green "ROCKCHIP HALTED" → plugd cut the plug
  (`ROCK_IP` allow-list includes the CM3) → plug on → MEGA65 menu.
- USB (PC mini-USB cable unplugged): carrier hub with keyboard, mouse and pad enumerated and
  grabbed by m65d; `input_selftest.py` all PASS; injected keys/joystick reach the MEGA65.
  Ethernet `end1` 1 Gb/s, internet and NTP ok.
- Temperatures: FPGA 54-58 C (about 15 C warmer than on the first board; thermal pad); module SoC
  57 C idle, **~81 C under a 4-core load, where it throttles** (1416 of 1800 MHz).

### Not verified or different

- **adb does not work** with this module on this carrier: the module's OTG VBUS sense is on its
  third connector, which this carrier apparently does not feed.  Use ssh.  (The four USB-A ports still need
  the PC's mini-USB cable unplugged, as with the Luckfox.)
- Only **one HDMI**: the module's own HDMI is off while the BT.656 overlay is installed.
- The cold-boot banner shows **NO-RTC-2000**: the CM3 has no battery clock, NTP syncs ~40 s after
  boot, but `m65-bootreset` resets the core at ~12 s.  The RTC is right from the first NTP sync on.
- **Real key presses not yet observed** (only injected input and the device grab); the 576i
  overlay is untested; the C64 REU, cartridges and mouse are untested on this board; llvm-mos is
  not installed; FPGA → module on BCM7 and BCM15 not proven.
- The shared daemon and script changes made for this board (`m65io.c`, `m65d.py`, `m65io.service`,
  `plugd.py`, `setup_rockchip.sh`) were verified on the Radxa board only; **the Luckfox board has
  not been re-run with them**.  Neither has the default (Luckfox) MEGA65 or C64 bitstream been
  rebuilt with the shared HDL/pin-file changes.

## Build status / hardware results

- **v1** (2026-11-05): HDMI-only test. **First-light OK**: MEGAFLASH screen, clean 720x576 capture via J11.
- **v2**: adds `rk_bridge` + `sd_emu` (Rockchip termination), raw UART on D13/D14 and PS/2 on D10/C9.
  Found on hardware: those CM4 pads are **BT1120 outputs on the Rockchip** → contention on D13
  and a jammed monitor RX. Fixed at runtime with a pad script, removed from the design in v3.
- **v3** (current, `bin/qmtech-k325t-cm4.bit`): CM4 bus = 4 spi3 lines only. WNS +1.006 ns,
  about 22% LUTs, 30% BRAM. **`scripts/smoke_test.sh` → SMOKE PASS**, verified on hardware:
  - JTAG program → MEGAFLASH (QSPI holds non-MEGA65 slots; two RUN/STOPs get past it)
  - HYPPO boots from the Rockchip-served SD image (about 1000 sectors) → OpenROMs `READY.`
  - keyboard matrix typing correct (`PRINT "HELLO FROM THE ROCKCHIP!"`; OpenROMs answers
    `?NOT IMPLEMENTED ERROR` for `*`/`+`, which is an OpenROMs limitation)
  - joystick: CIA1 `$DC00` = `$6F` with port-2 fire held, `$7F` released
  - serial monitor over TCP 4510: `m800` dump, `sffd3020 2` turns the border red (HDMI-verified)
  - SD **write**: `$D680`←`$57` (write gate), `$D680`←`$03` → CMD24 → sector 100 of `sd.img` = `MEGA65!K325T`
- Bugs found and fixed on the way: widget column must be **combinational** (registered → every key one
  column off); CMD25 has 3 extra SCLK pulses between blocks (found in simulation); m65d crashed on a
  client reset.
- Upstream "timing loop" synth warnings (`neotrng` ring oscillators, `gs4510` divider) are expected.
- **2026-11-06 standalone**: MEGA65 (slot 0) and C64 (slot 1) in flash. A cold power cycle via
  the smart plug boots the MEGA65 menu system without the PC; Ctrl+Alt+F12 switches to the C64
  and back; Ctrl+Alt+Del resets. MEGA65 build WNS +0.988 ns, C64 build WNS +0.187 ns.
- **2026-11-06 games / sound**: Roguecraft DX (MEGA65) and Eye of the Beholder / Metal Warrior
  (C64) play with USB keyboard and gamepad; MEGA65 HDMI sound confirmed by ear.
