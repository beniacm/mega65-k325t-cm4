#!/usr/bin/env python3
"""m65d.py -- control side of the Rockchip MEGA65 service (QMTech K325T board).

The hot paths (SD sector serving, serial-monitor pipe on TCP 4510) live in the
C daemon m65io; this process only drives the INPUT register of rk_bridge.vhdl
(keyboard matrix, joysticks, reset, RESTORE, CAPS LOCK, SD source) over the
same /dev/spidev3.0 -- each ioctl is one complete CS transaction, the kernel
serialises the two processes.

USB keyboards and gamepads on the module's USB ports are forwarded too
(m65input.py: hot-plug, exclusive grab, positional C64/MEGA65 key mapping,
first pad -> joystick port 2, second -> port 1); they are OR'd with the
scripted input below.

Control: TCP port 4511, one text command per line, reply "ok ..."/"err ...":
    status                     bridge status + m65io counters
    temps                      Rockchip thermal zones + FPGA die temperature (XADC)
    reset                      pulse the CPU reset (200 ms)
    utilmenu                   MEGA65 boot utility menu (CONFIGURE, FDISK+FORMAT, KEYBOARD TEST): hold
                               ALT, pulse the CPU reset, release ALT after UTILMENU_HOLD s.  HYPPO
                               (bitstream with the OpenROM image, K325T_CHIPRAM_PRELOAD = openrom)
                               opens the menu, or -- once a ROM was started since configuration --
                               reloads flash slot 0 and opens it there; the menu waits until ALT is up
    hold_reset 0|1
    type <text>                type text via the keyboard matrix (\\n = RETURN); letters unshifted
                               (uppercase on the C64/C65 BASIC screen); on the Amiga core every
                               character as on a US keyboard, through its keyboard mode's map
    typecase <text>            case-sensitive: capitals typed with SHIFT (ASCII apps, e.g. FDISK)
    key <NAME> [ms]            tap one key (RETURN, SPACE, F1, RUNSTOP, ...)
    keys <c0> .. <c8>          raw matrix state, 9 hex bytes (bit = row, 1 = down)
    joy <a> <b>                joystick bits (b0 up b1 down b2 left b3 right b4 fire)
    core [mega65|slot1|c64|amiga|toggle|NAME]   show / switch the FPGA core (flash slot 0 / 1; slot 1
                               holds the C64 or the Amiga core: M65_SLOT1=c64|amiga in m65d.env,
                               default c64); USB keyboard: Ctrl+Alt+F1 / F2 / F12, Ctrl+Alt+Del = reset.
                               NAME: a core of the registry (cores.conf, m65cores.py); a JTAG core's
                               bitstream is loaded over the cable on the module's USB port (m65jtag.py,
                               a child process); meanwhile nothing goes to the FPGA and every other
                               command answers "err busy" (core / cores / caps / inputs / keylog /
                               latency answer; a core request is queued).  Leaving a JTAG core whose
                               bitstream has no IPROG (core ids other than 1..5), or an
                               unconfigured FPGA: JPROGRAM over the cable, the FPGA loads flash slot 0
    cores                      the registry, the running core, a JTAG load in progress and the last
                               result, as JSON (read by the viewer)
    mouse <dx> <dy> [btn] [wheel]  move the mouse (1351 on port 2 / Amiga mouse on port 1 / the
                               X16's and the Next's PS/2 mouse; counts, dy>0 = up; btn b0 L b1 R b2 M;
                               wheel notches > 0 = away from the user: the Next only)
    mouse off                  no mouse (POTs read $FF)
    pots <p1x> <p1y> <p2x> <p2y>   raw SID POT values in hex (paddles); "pots off" = back to mouse
    amiga [status|import|screen]   the Amiga core's Linux shell (bitstreams with a host master: the
                               M2M menu runs here instead of QNICE); import = copy the Kickstart
                               files (*.rom), aexp_screen.cfg and the ADFs from card.img's /amiga
                               to the module's Amiga directory (never overwriting); screen = the
                               shell's own text cells as JSON on one line (rows, highlighted and
                               greyed rows, the overlay window): a menu check without HDMI capture
    restore 0|1  capslock 0|1
    sd [auto|image]            MEGA65 SD cards: show / choose.  auto (default): a card in the J12 Pmod
                               (SD bus 1) is what HYPPO boots when it answers, else bus 0 (m65io's card /
                               image); image: the Pmod card is cut off, bus 0 only (takes effect at the
                               next reset).  Old names: phys = auto, emu = image.  M65_SD=auto|image
                               in m65d.env sets it at start.  The reply shows the mode, the Pmod's card
                               detect and the bus the MEGA65 uses ($D680 bit 7)
    ethremote [on|off]         the MEGA65's DIP switch 2 (Ethernet remote control: etherload,
                               mega65_ftp -e, M65Connect over LAN; then SHIFT+POUND on the
                               MEGA65); default off, M65_ETHREMOTE=on in m65d.env turns it on at start
    rtc                        set the MEGA65's clock now (also on core start and hourly)
    poweroff                   shut the Rockchip down safely (USB keyboard: Ctrl+Alt+End)
    view linux|mega65|toggle   keyboard and mouse: Linux or the core (Ctrl+Alt+Insert).  Module with its
                               own HDMI port (hdmi=own, see caps): only the input moves, on every core.
                               Picture sent to the FPGA (hdmi=fpga): the HDMI output's picture moves
                               too (linux_fb); refused (err) on bitstreams without the receiver
                               (STATUS 51 b0; older bitstreams: C64, Amiga, VIXEN-32)
    kbdmap [on|off|toggle|pc|mega65]   the USB keyboard map: m65kbdmap.py draws it into the Linux
                               framebuffer, the keyboard stays with the core (hdmi=fpga: shown on the
                               carrier's HDMI output; hdmi=own: on the Linux screen, every core, and
                               no key closes it -- Ctrl+Alt+K steps to off).  Two pictures:
                               pc (a PC keyboard, each key showing the MEGA65 key it sends) and mega65
                               (the MEGA65 keyboard with the PC keys for each key); on = the default one
                               (M65_KBDMAP_VIEW=pc|mega65 in m65d.env, default pc), pc / mega65 = that one
                               (switches while up).  toggle = Ctrl+Alt+K: on, then the other picture, then
                               off; with hdmi=fpga the next key (not a modifier) closes it at any time.
                               Refused (err) on bitstreams without the receiver (hdmi=fpga) and while
                               the keyboard is with Linux
    inputs                     live USB input state: joystick bits per port, POTs, keys, devices
    joyswap                    swap joystick ports 1 <-> 2 (pads and mouse; USB keyboard: Ctrl+Alt+J)
    latency [reset]            USB input event (kernel timestamp) -> INPUT register written:
                               p50/p90/p99/max per device kind, last 4000 updates
    x16 status|speed ...|cpu ...   the X16 core's option builds (X16_TURBO / X16_CPU816): options, CPU
                               running / selected, speed step and MHz; `speed <step|MHz|max|min|next>` at
                               once; `cpu <02|816|toggle> [reset]` (the CPU changes only at a machine reset;
                               reset = 8 MHz).  USB keyboard on the X16 core: Ctrl+Alt+T = next speed step,
                               Ctrl+Alt+Shift+C = the other CPU + reset.  Builds without them: "no option"
Run as root (spidev3.0 is root-only).
"""
import argparse
import subprocess
import glob
import os
import select
import socket
import sys
import time
import traceback


import m65cores                     # the core registry (cores.conf): flash slots and JTAG bitstreams
import m65input
import m65x16                       # x16-k325t: the X16 core (core id 5)
import m65zxn                       # next-k325t: the Next-compatible core (core id 6)
try:
    import m65zxncard               # file operations on the Next's card image
except ImportError:
    m65zxncard = None
try:
    import m65x16card               # x16-k325t: file operations on the X16's card partition
except ImportError:                  # (x16part.py missing): x16card unavailable, caps says so
    m65x16card = None

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lxshell"))


def ntp_synced():
    """True once systemd-timesyncd (or another NTP client) has set the clock.  systemd-timesyncd
    (>= 239) keeps /run/systemd/timesync/synchronized while it is synchronised: read that, so that
    no systemd-timedated is started (timedatectl did: its PrivateTmp directories in /var/tmp are
    written to the module's flash each time)."""
    if os.path.isdir("/run/systemd/timesync"):
        return os.path.exists("/run/systemd/timesync/synchronized")
    try:
        r = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() == "yes"
    except (OSError, subprocess.SubprocessError):
        return True                   # cannot tell: behave as before


# ---------------------------------------------------------------- key matrix
# MEGA65/C64 matrix: column = CIA PA line (0..8), row = PB bit.
MATRIX = [
    ["INST", "RETURN", "RIGHT", "F7", "F1", "F3", "F5", "DOWN"],
    ["3", "W", "A", "4", "Z", "S", "E", "LSHIFT"],
    ["5", "R", "D", "6", "C", "F", "T", "X"],
    ["7", "Y", "G", "8", "B", "H", "U", "V"],
    ["9", "I", "J", "0", "M", "K", "O", "N"],
    ["+", "P", "L", "-", ".", ":", "@", ","],
    ["POUND", "*", ";", "HOME", "RSHIFT", "=", "UPARROW", "/"],
    ["1", "LEFTARROW", "CTRL", "2", "SPACE", "MEGA", "Q", "RUNSTOP"],
    ["NOSCRL", "TAB", "ALT", "HELP", "F9", "F11", "F13", "ESC"],
]
KEYPOS = {name: (c, r) for c, col in enumerate(MATRIX) for r, name in enumerate(col)}
KEYPOS.update({"DEL": KEYPOS["INST"], "STOP": KEYPOS["RUNSTOP"], " ": KEYPOS["SPACE"],
               "C=": KEYPOS["MEGA"], "SHIFT": KEYPOS["LSHIFT"]})
SHIFTED = {"!": "1", '"': "2", "#": "3", "$": "4", "%": "5", "&": "6", "'": "7",
           "(": "8", ")": "9", "[": ":", "]": ";", "<": ",", ">": ".", "?": "/",
           "UP": "DOWN", "LEFT": "RIGHT", "CLR": "HOME", "F2": "F1", "F4": "F3",
           "F6": "F5", "F8": "F7"}
MODIFIERS = {KEYPOS[k] for k in ("LSHIFT", "RSHIFT", "CTRL", "MEGA", "ALT")}


def key_combo(name):
    """name or single character -> list of (col,row) to hold together."""
    ch = name.upper()
    if name == "\n":
        return [KEYPOS["RETURN"]]
    if ch in KEYPOS:
        return [KEYPOS[ch]]
    if ch in SHIFTED:
        return [KEYPOS["LSHIFT"], KEYPOS[SHIFTED[ch]]]
    raise KeyError(name)


CTRL_SD_HIDE = 0x40        # INPUT ctrl b6: the J12 Pmod card (MEGA65 SD bus 1) is cut off
CTRL_ETHREMOTE = 0x80      # INPUT ctrl b7: the MEGA65's DIP switch 2 (Ethernet remote control)


# ---------------------------------------------------------------- SPI bridge
class Bridge:
    def __init__(self, hz):
        import spidev                     # here, so the PC can import m65d (KEYPOS, tests)
        self.spi = spidev.SpiDev()
        self.spi.open(3, 0)
        self.spi.mode = 0
        self.spi.bits_per_word = 8
        self.spi.max_speed_hz = hz

    def status(self):
        r = self.spi.xfer2([0x01, 0] + [0] * 16)[2:]
        return {
            "magic": bytes(r[0:2]), "ver": r[2], "flags": r[3], "seq": r[4],
            "lba": int.from_bytes(bytes(r[5:9]), "big"),
            "rxcnt": (r[9] << 8) | r[10], "txfree": (r[11] << 8) | r[12],
            "sdcmds": r[13], "lastcmd": r[14], "ctrl": r[15],
        }

    def core_id(self):
        """STATUS byte 52: 1 = MEGA65, 2 = C64, 3 = Amiga (0 = older MEGA65 bitstream)"""
        r = self.spi.xfer2([0x01, 0] + [0] * 53)[2:]
        if bytes(r[0:2]) != b"Me":
            return None
        return r[52] or 1

    def core_caps(self):
        """(core id, STATUS byte 51 = core capabilities) in one frame; (None, 0) without the bridge.
        Byte 51: b7 = 1 the byte is valid, b0 = 1 the bitstream has the Linux picture receiver
        (linux_fb); 0x00 = a bitstream older than the byte"""
        r = self.spi.xfer2([0x01, 0] + [0] * 53)[2:]
        if bytes(r[0:2]) != b"Me":
            return None, 0
        return r[52] or 1, r[51]

    def iprog(self, addr):
        self.spi.xfer2([0x60, (addr >> 24) & 0xFF, (addr >> 16) & 0xFF, (addr >> 8) & 0xFF,
                        addr & 0xFF, 0xA5])

    def set_video(self, sel):
        """0x70 VIDEO: b0 = 1 the Rockchip's own picture (linux_fb), b1 = BT1120 rising-edge capture"""
        self.spi.xfer2([0x70, sel & 0xFF])

    def sd_status(self):
        """STATUS 24 (K325T SD buses): b0 card detected in the J12 Pmod, b1 Pmod card hidden
        (ctrl b6); older bitstreams: 0.  (Not 20/21: m65io's frame check wants those zero.)"""
        r = self.spi.xfer2([0x01, 0] + [0] * 25)[2:]
        return r[24] if bytes(r[0:2]) == b"Me" else None

    def video_diag(self):
        """STATUS 59..63: VIDEO register + linux_fb diagnostics (older bitstreams: zeros)"""
        r = self.spi.xfer2([0x01, 0] + [0] * 152)[2:]
        d, w = r[60:64], r[64:72]
        if r[52] == 5 and r[64] == ord("X") and r[65] >= 2:
            # the X16 core (board top 3): 60..71 are its own status; linux_fb's diag is at 136..139
            # (no raw-bus window)
            d, w = r[136:140], [0] * 8
        return {"sel": r[59], "frames": d[0], "lines": d[1] << 4 | d[2] >> 4,
                "rise": d[2] >> 3 & 1, "de_seen": d[2] >> 2 & 1, "yc_swapped": d[2] >> 1 & 1,
                "locked": d[2] & 1, "px_per_line": d[3] << 4,
                # raw bus per 2^20-clock window: lines that were high / low at least once
                "seen_hi": "%04x" % (w[0] << 8 | w[1]), "seen_lo": "%04x" % (w[2] << 8 | w[3]),
                "ff_lo": w[4], "ff_hi": w[5], "clk64k": w[6] << 8 | w[7]}

    def set_input(self, ctrl, ja, jb, cols, pots=(0xFF, 0xFF, 0xFF, 0xFF)):
        # bytes 13..16 = pot1 x, pot1 y, pot2 x, pot2 y (SID values; older bitstreams ignore them)
        self.spi.xfer2([0x30, ctrl & 0xFF, ja & 0x1F, jb & 0x1F] + [c & 0xFF for c in cols]
                       + [p & 0xFF for p in pots])


# ---------------------------------------------------------------- daemon
DEFAULT_HZ = 10000000       # until m65io has published its rate (m65d may start first)
# The INPUT register (keyboard matrix, joysticks, ctrl) lives in the FPGA and starts at zero after
# every configuration.  The state is written on change, after a reconfiguration seen through
# m65io's bridge_down counter, and at least this often (a reload of the same core, e.g. HYPPO's
# reload of slot 0 for the utility menu, changes no core id; HYPPO waits for the first frame,
# $FFD71FE bit 0, before its ALT check)
INPUT_KEEPALIVE = 0.25
UTILMENU_HOLD = 6.0         # utilmenu: ALT held this long (reset + a reload of slot 0 + HYPPO)
# kbdmap: the renderer (a child process: m65d itself runs SCHED_FIFO and must not draw) and its target
KBDMAP_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "m65kbdmap.py")
KBDMAP_FB = "/dev/fb0"
KBDMAP_EXTRA = []           # extra renderer arguments (tests: a plain file as the framebuffer)
KBDMAP_TIMEOUT = 10.0       # no "shown" from the renderer by then: given up
KBDMAP_VIEWS = ("pc", "mega65")     # the renderer's pictures (m65kbdmap.py --views), default first

# ---- where the module's own picture goes (README "HDMI outputs").  own: the module's HDMI port shows
# Linux, nothing goes to the FPGA; fpga: the picture is sent to the FPGA (Radxa: the BT.656 overlay,
# Luckfox: its BT1120 boot DTB) and linux_fb can show it on the carrier's HDMI output.  The booted
# kernel decides (it drives the pads; only a reboot changes it); M65_HDMI in m65d.env is what
# setup_rockchip.sh install applied to the boot configuration.
DRM_DIR = "/sys/class/drm"

# ---- JTAG cores (README "Cores loaded over JTAG from the module"): m65jtag.py runs as a child; its
# stdout lines ("progress N", "result ok|fail ...") are followed in the main loop
JTAG_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "m65jtag.py")
JTAG_RATE0 = 500000.0       # bytes/s until a load was timed (cable at high speed: 0.51 MB/s; full: 0.21)
JTAG_TIMEOUT_MIN = 120.0    # a load running longer than max(this, 3x its estimate) is killed
JTAG_IPROG_CORES = (1, 2, 3, 4, 5)  # left as before (IPROG / the MEGA65's reconfig); others: JPROGRAM
# while a load runs (the FPGA has no bridge): the commands that still answer
JTAG_OK_CMDS = ("core", "cores", "caps", "inputs", "keylog", "latency")
USB_DEVICES = "/sys/bus/usb/devices"


def cable_present(root=None):
    """the JTAG back end m65jtag.py would use now: 'xilinx' (a Platform Cable USB, vendor 03fd),
    'openfpgaloader' (an FTDI cable such as Digilent's, vendor 0403, with the openFPGALoader program),
    or None (sysfs and PATH only, no USB traffic; m65jtag.find_backend)"""
    try:
        import m65jtag
        return m65jtag.find_backend(root or USB_DEVICES)[0]
    except Exception as e:                      # (a broken install must not stop m65d)
        print("m65d: JTAG back end unknown: %s" % e, flush=True)
        return None


CAP_VALID, CAP_LINUX_PICTURE = 0x80, 0x01      # STATUS byte 51


def hdmi_mode(drm_dir=None, setting=None):
    """(mode, why): a DPI connector = the picture goes to the FPGA; else an HDMI-A connector = the
    module's own HDMI; neither = the setting (M65_HDMI), default fpga (the old behaviour)"""
    drm_dir = drm_dir or DRM_DIR
    names = sorted(os.listdir(drm_dir)) if os.path.isdir(drm_dir) else []
    if any("-DPI-" in n for n in names):
        return "fpga", "DPI connector (the picture goes to the FPGA)"
    if any("-HDMI-A-" in n for n in names):
        return "own", "HDMI connector, no DPI (the module's own HDMI port)"
    s = (setting or "").strip().lower()
    return (s if s in ("own", "fpga") else "fpga"), "no DPI or HDMI connector: M65_HDMI=%s" % (s or "-")


def hdmi_status(drm_dir=None):
    """the module's HDMI connector: 'connected', 'disconnected', ... or None (none)"""
    for p in sorted(glob.glob(os.path.join(drm_dir or DRM_DIR, "card*-HDMI-A-*"))):
        try:
            return open(os.path.join(p, "status")).read().strip()
        except OSError:
            return "unknown"
    return None


def has_linux_picture(core, capbyte, table):
    """the running bitstream has the Linux picture receiver: STATUS 51 when valid, else by core id"""
    if capbyte & CAP_VALID:
        return bool(capbyte & CAP_LINUX_PICTURE)
    return core in table


class Daemon:
    def __init__(self, args):
        self.args = args
        self.spi_hz = args.hz or DEFAULT_HZ    # until m65io's rate is known (follow_rate)
        self.br = Bridge(self.spi_hz)
        st = self.br.status()
        print("m65d: rk_bridge %s v%d" % ("found" if st["magic"] == b"Me" else "NOT found", st["ver"]),
              flush=True)
        self.hdmi_cfg = os.environ.get("M65_HDMI", "").strip().lower()
        self.hdmi, why = hdmi_mode(setting=self.hdmi_cfg)
        print("m65d: module picture: %s (%s)" % (
            "own HDMI port" if self.hdmi == "own" else "to the FPGA (linux_fb)", why), flush=True)
        if self.hdmi_cfg in ("own", "fpga") and self.hdmi_cfg != self.hdmi:
            print("m65d: WARNING M65_HDMI=%s but the module booted with %s: reboot after "
                  "setup_rockchip.sh install, or check the overlay" % (self.hdmi_cfg, self.hdmi), flush=True)
        # INPUT ctrl b6: hide the J12 Pmod SD card (SD bus 1); b7: Ethernet remote control (DIP 2)
        self.ctrl = ((CTRL_SD_HIDE if os.environ.get("M65_SD", "auto").strip().lower() in ("image", "emu") else 0) |
                     (CTRL_ETHREMOTE if os.environ.get("M65_ETHREMOTE", "off").strip().lower() in ("on", "1", "yes") else 0))
        self.key_ctrl = 0               # scripted dedicated cursor up / left (queue_keys)
        self.keys_ctrl = 0              # the same two bits, held by the `keys` command (10th value)
        self.ja = self.jb = 0
        self.cols = [0] * 9
        self.input_dirty = True
        self.pots_override = None
        self.keyq = []          # list of (duration s, cols)
        self.key_until = 0.0
        self.reset_until = 0.0
        self.resend_at = 0.0    # after a core switch: send the input state to the new core
        self.ctl_clients = {}
        self.inp = m65input.InputHub(KEYPOS, log=lambda m: print(m, flush=True))
        try:
            self.inp.maintain(time.monotonic())
        except Exception:                 # the main loop retries
            traceback.print_exc()
        self.core = None
        self.next_core_check = 0.0
        self.rtc_due = 0
        self.rtc_repeat = False
        self.last_down = None
        self.sent = None
        self.sent_at = 0.0      # time of the last INPUT frame (keepalive)
        self.util_alt_until = 0.0   # utilmenu: ALT held in the matrix until then
        self.lat = []           # (device kind, event -> SPI write seconds), last 4000
        self.lx = None          # the Amiga core's Linux shell (lxshell/shell.py), when attached
        self.lx_retry = 0.0
        self.lx_kbd = None
        self.lx_core = None
        self.lx_probed = False
        self.lx_settle = 0.0
        # X16 core (core id 5): ROM file on the module (never in git), loaded at core start
        self.x16 = m65x16.X16(self.br, os.environ.get("M65_X16_ROM", "/root/m65/x16/rom.bin"),
                              log=lambda m: print(m, flush=True))
        self.x16_retry = 0.0
        # the option builds' CPU speed / CPU select (`x16` command, hotkeys); step table cached per core
        self.x16cfg = m65x16.Config(self.x16, lambda: self.command("reset"), log=lambda m: print(m, flush=True))
        self.zxn = m65zxn.Next(self.br)          # Next-compatible core (core id 6)
        # its ESP modem on m65io's monitor pipe (bitstreams with STATUS 51 b1)
        self.esp = m65zxn.EspModem(self.args.mon_port, self.args.stats, log=lambda m: print(m, flush=True))
        # X16 NVRAM (the clock chip's 64-byte SRAM): preloaded from this file at core start, written
        # back when the core marks it dirty -- at most once per X16_NV_MIN_S and only if it changed
        # (no continuous writer on the module's flash)
        self.x16_nv_path = os.environ.get("M65_X16_NVRAM", "/root/m65/x16/nvram.bin")
        try:                            # content of the file (as last read / written)
            self.x16_nv_saved = open(self.x16_nv_path, "rb").read()
        except OSError:
            self.x16_nv_saved = None
        self.x16_nv_pending = None      # newer content waiting for the 10 s limit
        self.x16_nv_written = 0.0
        self.x16_nv_check = 0.0
        self.x16_events = None          # STATUS 60 b0 / b1 as last seen (toggle per request)
        self.x16_poweroff = os.environ.get("M65_X16_POWEROFF", "poweroff").strip().lower()
        self.x16_pads_sent = None
        if m65x16card:
            try:
                m65x16card.setup_dirs()
            except OSError as e:
                print("m65d: upload directory: %s" % e, flush=True)
        self.x16q = []                  # X16 core: (due time, IBM key numbers) from type / key / keys
        self.x16_keys_down = set()      # X16 core: key numbers held by the `keys` command
        self.ctl_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.ctl_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.ctl_srv.bind(("0.0.0.0", args.ctl_port))
        self.ctl_srv.listen(4)

    # ---- keyboard / input
    def x16_hold(self, on):
        """X16 core: hold / release the machine (INPUT ctrl b0) and send it at once"""
        self.ctrl = (self.ctrl | 1) if on else (self.ctrl & ~1)
        self.input_dirty = True
        self.push_input()

    # ---- X16 core: the control commands' keys as the SMC's IBM key numbers (the USB path's map)
    X16_MATRIX_EV = None

    def x16_matrix_map(self):
        """MEGA65 matrix position -> Linux key code: the inverse of m65input.KEYMAP (single keys
        only), so a key the viewer sends as a MEGA65 matrix key reaches the X16 as the PC key the
        USB path maps to that MEGA65 key"""
        if Daemon.X16_MATRIX_EV is None:
            inv = {}
            for code, names in sorted(m65input.KEYMAP.items()):
                if len(names) == 1 and names[0] in KEYPOS:
                    inv.setdefault(KEYPOS[names[0]], code)
            Daemon.X16_MATRIX_EV = inv
        return Daemon.X16_MATRIX_EV

    def x16_queue_chars(self, text, hold=0.06, gap=0.04):
        """type on the X16: each character as its US-layout key (+ left Shift), press / release"""
        t = max([time.time()] + [d for d, _ in self.x16q])
        for ch in text:
            code, shift = m65input.US_CHARS[ch]
            k = m65x16.ibm_key(code, True)
            press = ([44] if shift else []) + [k]
            self.x16q.append((t, press))
            self.x16q.append((t + hold, [c | 0x80 for c in reversed(press)]))
            t += hold + gap

    # IBM key numbers of the modifiers (left/right Shift, Ctrl, Alt, GUI): first on press, last on release
    X16_MODS = (44, 57, 58, 64, 60, 62, 59, 63)
    # the X16's own keys by name (`key <name>` on core 5); RUN/STOP is Pause/Break on the X16
    X16_KEYNAMES = {"RUNSTOP": 126, "STOP": 126, "PAUSE": 126, "BREAK": 126, "40/80": 125, "4080": 125,
                    "SCRLK": 125, "MENU": 65, "ESC": 110, "INSERT": 75, "INS": 75, "DELETE": 76, "FWDDEL": 76,
                    "HOME": 80, "END": 81, "PGUP": 85, "PGDN": 86, "UP": 83, "DOWN": 84, "LEFT": 79,
                    "RIGHT": 89, "RETURN": 43, "ENTER": 43, "BACKSPACE": 15, "INST": 15, "DEL": 15,
                    "TAB": 16, "SPACE": 61, "CAPSLOCK": 30, "LSHIFT": 44, "RSHIFT": 57, "CTRL": 58,
                    "ALT": 60, "ALTGR": 62, "WIN": 59, **{"F%d" % i: n for i, n in zip(range(1, 13),
                    (112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123))}}

    X16_FEATURE_VER = {"prg": 3, "nmi": 3, "peek": 5}

    def x16_feature(self, what):
        """1 if the running X16 bitstream has it (STATUS 65 interface version 3: halt / RAM write and the
        NMI button; 5: RAM peek); 0 off core 5 or on an older bitstream"""
        if self.core != m65x16.X16_CORE_ID:
            return 0
        st = self.x16.status()
        return int(bool(st) and st.get("ver", 0) >= self.X16_FEATURE_VER.get(what, 3))

    def x16_order(self, downs, ups):
        """press / release codes in the order the X16 must see them: on press the modifiers first,
        on release the modifiers last; within each group the given order (press order) is kept"""
        mods = self.X16_MODS
        d = [k for k in downs if k in mods] + [k for k in downs if k not in mods]
        u = [k for k in ups if k not in mods] + [k for k in ups if k in mods]
        return d + [k | 0x80 for k in u]

    def x16_keys_state(self, cols, ctrl):
        """`keys` on the X16 (old matrix clients): the matrix state -> presses / releases of the keys
        that changed.  The viewer's composite MEGA65 forms are decoded back to the one PC key:
        dedicated up / left bit (with or without RIGHT SHIFT + DOWN / RIGHT) = cursor up / left,
        RIGHT SHIFT + a key that m65input's KEYMAP makes from LEFT SHIFT + key (Insert, F2..F14) =
        that PC key; RUN/STOP = Pause/Break (the X16's STOP)."""
        inv = self.x16_matrix_map()
        held = {(c, r) for c in range(9) for r in range(8) if cols[c] >> r & 1}
        rs = KEYPOS["RSHIFT"]
        out = []                                       # IBM numbers, in a stable order
        if ctrl & 0x10:
            out.append(83)
            if rs in held and KEYPOS["DOWN"] in held:
                held -= {rs, KEYPOS["DOWN"]}
        if ctrl & 0x20:
            out.append(79)
            if rs in held and KEYPOS["RIGHT"] in held:
                held -= {rs, KEYPOS["RIGHT"]}
        if rs in held:
            for code, names in m65input.KEYMAP.items():
                if len(names) == 2 and names[0] == "LSHIFT" and KEYPOS.get(names[1]) in held:
                    held -= {rs, KEYPOS[names[1]]}
                    out.append(m65x16.ibm_key(code, True))
                    break
        for pos in sorted(held):
            if pos == KEYPOS["RUNSTOP"]:
                out.append(126)
            elif pos in inv:
                k = m65x16.ibm_key(inv[pos], True)
                if k:
                    out.append(k)
        down = set(out)
        prev = getattr(self, "x16_keys_order", [])
        new = [k for k in out if k not in self.x16_keys_down]
        gone = [k for k in prev if k not in down]
        codes = self.x16_order(new, gone)
        self.x16_keys_down = down
        self.x16_keys_order = [k for k in prev if k in down] + new
        if codes:
            self.x16q.append((time.time(), codes))

    X16_REPEAT_DELAY, X16_REPEAT_RATE = 0.5, 30.0     # pckeys typematic (the X16 KERNAL has none)
    X16_NO_REPEAT = (126,)      # Pause/Break (STOP): a PS/2 keyboard sends it once, no typematic; a held
                                # Pause repeating STOP at 30/s put several STOPs into the KERNAL's buffer

    def x16_pckeys(self, evcodes):
        """`pckeys` (viewer, core 5): the PC keys held, as Linux key codes in press order.  Keys that are
        gone are released first (reverse press order, modifiers last), then the new ones pressed in
        list order (modifiers first); an unchanged set does nothing.  The last pressed non-modifier key
        repeats (0.5 s, then 30 per second) while it stays held, as a PS/2 keyboard does."""
        out = []
        for e in evcodes:
            k = m65x16.ibm_key(e, True)
            if k and k not in out:
                out.append(k)
        prev = getattr(self, "x16_pc_order", [])
        new = [k for k in out if k not in prev]
        gone = [k for k in reversed(prev) if k not in out]
        mods = self.X16_MODS
        ups = [k for k in gone if k not in mods] + [k for k in gone if k in mods]
        downs = [k for k in new if k in mods] + [k for k in new if k not in mods]
        codes = [k | 0x80 for k in ups] + downs
        self.x16_pc_order = [k for k in prev if k in out] + new
        rep = getattr(self, "x16_pc_repeat", None)
        if any(k not in mods and k not in self.X16_NO_REPEAT for k in new):
            last = [k for k in new if k not in mods and k not in self.X16_NO_REPEAT][-1]
            self.x16_pc_repeat = [last, time.time() + self.X16_REPEAT_DELAY]
        elif any(k in self.X16_NO_REPEAT for k in new):
            self.x16_pc_repeat = None             # Pause/Break: a PS/2 keyboard never repeats it
        elif rep and rep[0] not in out:
            self.x16_pc_repeat = None
        if codes:
            self.x16q.append((time.time(), codes))
        return len(codes)

    def x16_pc_typematic(self, now):
        rep = getattr(self, "x16_pc_repeat", None)
        if rep and now >= rep[1]:
            self.x16q.append((now, [rep[0]]))
            rep[1] = max(rep[1] + 1.0 / self.X16_REPEAT_RATE, now)

    def x16_run_keys(self, now):
        while self.x16q and self.x16q[0][0] <= now:
            _, codes = self.x16q.pop(0)
            if self.core == m65x16.X16_CORE_ID:
                self.x16.keys(codes, "cmd")

    X16_NV_MIN_S = 10.0     # at most one write per 10 s
    X16_NV_QUIET_S = 3.0    # and only once the NVRAM has not changed for 3 s: the KERNAL writes its
                            # profile in several I2C transactions at start, which gave two saves

    def x16_nv_preload(self):
        """the NVRAM file into the core (before the machine starts), then its dirty flag cleared"""
        try:
            data = open(self.x16_nv_path, "rb").read()
        except OSError:
            data = None
        if data is not None and len(data) == m65x16.NV_SIZE:
            self.x16.nv_write(data)
            self.x16_nv_saved = data
            print("m65d: X16 NVRAM preloaded from %s" % self.x16_nv_path, flush=True)
        elif data is not None:
            print("m65d: X16 NVRAM file %s has %d bytes, not %d: ignored" % (self.x16_nv_path, len(data),
                  m65x16.NV_SIZE), flush=True)
        self.x16.nv_clear()

    def x16_nv_write(self, data, now):
        tmp = self.x16_nv_path + ".tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.x16_nv_path)
            self.x16_nv_saved, self.x16_nv_pending, self.x16_nv_written = data, None, now
            print("m65d: X16 NVRAM saved to %s" % self.x16_nv_path, flush=True)
        except OSError as e:
            print("m65d: X16 NVRAM save: %s" % e, flush=True)
            self.x16_nv_written = now           # retry no sooner than the limit

    def x16_step(self, now):
        """X16 core: load the ROM whenever the core waits for one (configuration, m65d restart);
        NVRAM write-back; the X16's power-off / reset requests"""
        st = self.x16.status()
        if not self.x16.is_x16(st):
            return
        if st["flags"] & 0x20:
            if now < self.x16_retry:
                return
            self.x16_events = None
            self.x16_pads_sent = None             # a fresh core: send the pads again
            if not self.x16.load_rom(self.x16_hold, before_release=self.x16_nv_preload):
                self.x16_retry = now + 5.0
                return
            if ntp_synced():                      # the clock at every machine start (no battery)
                self.x16.rtc()
            self.rtc_due = time.time() + 2.0      # and aligned / hourly through rtc_write
            return
        if st["ver"] < 2:                         # a top-2 bitstream: nothing more to do
            return
        # power-off / reset requests: STATUS 60 b0 / b1 toggle once per request
        ev = st["flags"] & 0x03
        if self.x16_events is None:
            self.x16_events = ev
        elif ev != self.x16_events:
            changed, self.x16_events = ev ^ self.x16_events, ev
            if changed & 0x02:
                print("m65d: X16 reset request (the machine restarted, ROM kept)", flush=True)
            if changed & 0x01:
                print("m65d: X16 power-off request (M65_X16_POWEROFF=%s)" % self.x16_poweroff, flush=True)
                if self.x16_poweroff == "poweroff":
                    self.poweroff()
                    return
        # NVRAM: dirty -> clear the flag first, then read (a write after the clear marks it again)
        if st["flags"] & 0x04 and now >= self.x16_nv_check:
            self.x16.nv_clear()
            self.x16_nv_check = now + 1.0
            data = self.x16.nvram()
            if data is None:                      # torn read: look again soon
                self.x16_nv_check = now + 0.1
            elif data != self.x16_nv_saved:
                self.x16_nv_pending = data
                self.x16_nv_changed = now
            else:
                self.x16_nv_pending = None        # changed back to what the file holds
        if (self.x16_nv_pending is not None and now - self.x16_nv_written >= self.X16_NV_MIN_S
                and now - getattr(self, "x16_nv_changed", 0.0) >= self.X16_NV_QUIET_S):
            self.x16_nv_write(self.x16_nv_pending, now)

    def push_input(self):
        # scripted state OR physical USB keyboards/gamepads
        if self.input_dirty:
            pcols = self.inp.matrix()
            pj1, pj2 = self.inp.joysticks()
            ctrl = self.ctrl | self.key_ctrl | getattr(self, "keys_ctrl", 0) | self.inp.ctrl_bits()
            cols = [a | b for a, b in zip(self.cols, pcols)]
            if self.util_alt_until:
                c, r = KEYPOS["ALT"]
                cols[c] |= 1 << r
            if self.lx is not None:
                # the Amiga menu owns the keyboard while it is open; the open key never reaches
                # the core (mouse and joysticks: unchanged, the core's CSR gates port 2)
                cols, kctrl = self.lx.filter_input(cols, ctrl)
                ctrl = (ctrl & ~0x30) | (kctrl & 0x30)
            state = (ctrl, self.ja | pj1, self.jb | pj2, tuple(cols),
                     self.pots_override or self.inp.pots())
            if self.core == m65x16.X16_CORE_ID:
                codes = self.inp.take_x16_keys()
                if codes:
                    self.x16.keys(codes, "usb")
                pads = self.inp.x16_pads()
                if pads != self.x16_pads_sent:
                    self.x16.pads(*pads)
                    self.x16_pads_sent = pads
                mp = self.inp.take_x16_mouse()
                if mp:
                    self.x16.mouse(mp)
            elif self.core == m65zxn.ZXN_CORE_ID:
                self.zxn.keys(self.inp.take_zxn_keys())
                self.zxn.pads(*self.inp.x16_pads())
                self.zxn.mouse(self.inp.take_zxn_mouse())
            pend = self.inp.take_pending()
            if state != self.sent or (self.core == 1 and time.time() - self.sent_at >= INPUT_KEEPALIVE):
                self.br.set_input(state[0], state[1], state[2], list(state[3]), state[4])
                self.sent = state
                self.sent_at = time.time()
                if pend:      # USB event (kernel timestamp) -> INPUT register written
                    self.lat.append((pend[1], time.monotonic() - pend[0]))
                    del self.lat[:-4000]
            self.input_dirty = False

    def latency(self, arg):
        if arg == "reset":
            self.lat = []
            return "ok"
        out = []
        for kind in ("all", "kbd", "pad", "mouse"):
            v = sorted(l for k, l in self.lat if kind in ("all", k))
            if v:
                q = lambda f: v[min(len(v) - 1, int(f * len(v)))] * 1000
                out.append("%s n=%d p50=%.2f p90=%.2f p99=%.2f max=%.2f ms"
                           % (kind, len(v), q(.5), q(.9), q(.99), v[-1] * 1000))
        return "ok " + ("; ".join(out) or "no samples") + "; syn_dropped=%d" % self.inp.dropped

    def queue_keys(self, combos, hold=0.06, gap=0.04):
        for combo in combos:
            if combo == "UP" or combo == "LEFT":
                # the MEGA65 keyboard's own cursor up / left keys (INPUT ctrl b4 / b5), as a real
                # USB key gives them to cores that read them (C64, Amiga, VIXEN-32)
                self.keyq += [(hold, [0] * 9, 0x10 if combo == "UP" else 0x20), (gap, [0] * 9)]
                continue
            mods = [k for k in combo if k in MODIFIERS]
            cols, mcols = [0] * 9, [0] * 9
            for c, r in combo:
                cols[c] |= 1 << r
            for c, r in mods:
                mcols[c] |= 1 << r
            if mods and len(mods) < len(combo):
                # Like a typist: modifier down first, released last, so the key
                # scanner never sees the key without its modifier.
                self.keyq += [(0.04, mcols), (hold, cols), (0.04, mcols)]
            else:
                self.keyq.append((hold, cols))
            self.keyq.append((gap, [0] * 9))

    def run_keys(self, now):
        if self.keyq and now >= self.key_until:
            item = self.keyq.pop(0)
            dur, cols = item[0], item[1]
            self.key_ctrl = item[2] if len(item) > 2 else 0
            self.cols = cols
            self.input_dirty = True
            self.key_until = now + dur

    # ---- helpers
    def io_stats(self):
        try:
            return open(self.args.stats).read().strip()
        except OSError:
            return "m65io=not-running"

    def temps(self):
        out = []
        for z in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
            try:
                out.append("%s=%.1fC" % (open(z + "/type").read().strip(),
                                         int(open(z + "/temp").read()) / 1000.0))
            except OSError:
                pass
        # FPGA die temperature: $D6DF:$D6DE (12-bit XADC) via the serial monitor -- not while the
        # monitor pipe carries the Next's ESP UART (a monitor command would reach its modem software)
        if self.esp and self.esp.running():
            out.append("fpga=n/a(monitor pipe = ESP UART)")
            return " ".join(out)
        try:
            with socket.create_connection(("127.0.0.1", self.args.mon_port), timeout=2) as s:
                s.sendall(b"mffd36de\r")
                buf, t0 = b"", time.time()
                s.settimeout(0.2)
                while b":0FFD36DE:" not in buf or len(buf.split(b":0FFD36DE:")[1]) < 4:
                    if time.time() - t0 > 2:
                        raise TimeoutError
                    try:
                        buf += s.recv(4096)
                    except socket.timeout:
                        pass
            h = buf.split(b":0FFD36DE:")[1][:4].decode()
            raw = (int(h[2:4], 16) << 4) | (int(h[0:2], 16) & 0x0F)
            out.append("fpga=%.1fC" % (raw * 503.975 / 4096 - 273.15))
        except Exception as e:     # monitor busy or m65io down
            out.append("fpga=n/a(%s)" % type(e).__name__)
        return " ".join(out)

    # ---- cores (flash slots: 0 = MEGA65 at 0x000000, 1 = C64 or Amiga at 0x800000)
    key_ctrl = 0     # class default too: test fixtures build a Daemon with __new__
    kbdmap_proc = None          # the keyboard map's renderer while the map is up (class defaults too)
    kbdmap_shown = False        # ... and it has drawn: the HDMI output shows the Linux picture
    kbdmap_order = ()           # the views in Ctrl+Alt+K order (the one opened first, then the other)
    kbdmap_view = None          # the view shown
    hdmi = "fpga"               # where the module's picture goes (hdmi_mode(); class default: tests)
    hdmi_cfg = ""               # M65_HDMI as configured
    core_cap = 0                # STATUS 51 of the running core, as last read
    esp = None                  # the Next's ESP modem (m65zxn.EspModem; class default: tests)
    reg = None                  # the core registry (m65cores.Registry, made on first use)
    jtag = None                 # a JTAG load in progress: dict (name, entry, proc, t0, est, pct, ...)
    jtag_loaded = None          # (name, id) of the JTAG core whose bitstream runs now
    jtag_last = None            # the last load's outcome (dict) for `cores` / the viewer
    jtag_rate = None            # bytes/s of the last timed load (estimates)
    x16cfg = m65x16.Config(None, lambda: None)   # (class default: test fixtures; __init__ makes the real one)

    CORE_IDS = {"mega65": 1, "c64": 2, "amiga": 3, "x16": 5}
    CORE_NAMES = {1: "mega65", 2: "c64", 3: "amiga", 4: "vixen32", 5: "x16", 6: "next"}
    # cores whose bitstream shows the Rockchip's picture (linux_fb behind the VIDEO register 0x70).
    # The bridge reports no such capability: STATUS 59 echoes the VIDEO register in every build,
    # and STATUS 60..71 carry other diagnostics in other cores (the Amiga's VIDEO register even
    # selects a stall-monitor view).  So by core id: only the MEGA65 (1; 0 = an older MEGA65
    # bitstream, read as 1) has it; the C64 (2), the Amiga (3) and VIXEN-32 (4) do not.
    # Bitstreams since 2026-12 say it in STATUS 51 (b7 valid, b0 receiver; has_linux_picture()); this
    # table is for the older ones (byte 51 = 0).
    LINUX_PICTURE_CORES = {1, 5}        # bitstreams with linux_fb: MEGA65, X16 (board top 3)

    def core_check_picture(self, c):
        """a core has appeared: read its STATUS 51 once; put the VIDEO register right (it survives an
        m65d restart or a module reboot: the FPGA is not reconfigured)"""
        _, self.core_cap = self.br.core_caps()
        pic = has_linux_picture(c, self.core_cap, self.LINUX_PICTURE_CORES)
        if self.hdmi == "own":
            if pic:             # nothing is sent: an old b0 = 1 would show an empty receiver
                self.br.set_video(0)
            return
        if c == 1 and pic:
            # picture = keyboard focus: m65d starts with the keyboard on the MEGA65 -- a Linux
            # picture left on would show Linux to a MEGA65 keyboard
            self.br.set_video((1 if self.inp.linux_focus else 0) | getattr(self, "vid_edge", 0))
        if self.core_cap & CAP_VALID and not pic:
            print("m65d: WARNING the module sends its picture (BT.656/BT1120) to a %s bitstream without "
                  "the receiver: its video pins must be inputs there (README \"HDMI outputs\")"
                  % self.CORE_NAMES.get(c, c), flush=True)

    def linux_picture_cores(self):
        """caps: the cores that can show the module's picture now -- none with the own HDMI port;
        else the table, corrected for the running core by its STATUS 51"""
        if self.hdmi == "own":
            return set()
        cores = set(self.LINUX_PICTURE_CORES)
        if self.jtag:                           # (no bridge while the FPGA is configured)
            return cores
        core, cap = self.br.core_caps()
        if core is not None and cap & CAP_VALID:
            (cores.add if cap & CAP_LINUX_PICTURE else cores.discard)(core)
        return cores

    def picture_core(self):
        """(running core id, True if the carrier's HDMI output can show the module's picture now):
        the module sends it (hdmi fpga) and the bitstream has the receiver"""
        core = self.br.core_id()
        if core is None:
            core, cap = self.core, self.core_cap
        else:
            c2, cap = self.br.core_caps()
            cap = cap if c2 == core else 0      # (another frame: a core switch in between)
        return core, self.hdmi == "fpga" and has_linux_picture(core, cap, self.LINUX_PICTURE_CORES)

    @property
    def slot1(self):
        """name of the core in flash slot 1 (M65_SLOT1 in m65d.env)"""
        n = os.environ.get("M65_SLOT1", "c64").strip().lower()
        return n if n in ("c64", "amiga", "x16") else "c64"

    # ---- the core registry and JTAG cores
    def registry(self):
        if self.reg is None:
            self.reg = m65cores.Registry(slot1=lambda: self.slot1, log=lambda m: print(m, flush=True))
        return self.reg

    def core_name(self, c):
        """the name of a core id: the fixed names first (1..5), else the registry's first core with it"""
        if c in self.CORE_NAMES:
            return self.CORE_NAMES[c]
        k = next((k for k in self.registry().refresh() if k.id == c), None)
        return k.name if k else c

    def jtag_estimate(self, entry):
        """seconds a load of this registry entry should take (None entry: JPROGRAM alone)"""
        if entry is None:
            return 3.0
        try:
            size = os.path.getsize(entry.where)
        except OSError:
            return None
        return round(size / (self.jtag_rate or JTAG_RATE0) + 1.5, 1)

    def jtag_start(self, entry, then=None):
        """start m65jtag.py: load entry's bitstream (entry None: JPROGRAM alone, flash slot 0 loads;
        then = the core to switch to once the MEGA65 runs, via via_mega65)"""
        name = entry.name if entry else "mega65"
        if entry is not None and not os.path.isfile(entry.where):
            return "err core %s: %s is missing" % (name, entry.where)
        if not cable_present():
            return ("err core %s: no JTAG cable on the module's USB ports (a Xilinx Platform Cable, or a "
                    "Digilent / FTDI cable with openFPGALoader)" % name)
        args = [sys.executable, "-B", JTAG_SCRIPT]
        args += (["load", entry.where, "--expect-core", str(entry.id)] if entry
                 else ["reboot", "--expect-core", "1"])

        def child():                            # ordinary scheduling (m65d runs SCHED_FIFO)
            try:
                os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
            except (AttributeError, OSError):
                pass
        try:
            p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, preexec_fn=child)
        except OSError as e:
            return "err core %s: %s" % (name, e)
        os.set_blocking(p.stdout.fileno(), False)
        self.kbdmap_close("JTAG load")
        if self.inp.linux_focus and self.hdmi == "fpga":
            self.inp.set_linux_focus(False)
        self.lx_drop("JTAG load", flush=True)
        est = self.jtag_estimate(entry)
        self.jtag = {"name": name, "entry": entry, "proc": p, "t0": time.time(), "est": est, "pct": 0,
                     "buf": b"", "result": "", "then": then, "kind": "load" if entry else "reboot"}
        self.via_mega65 = None
        self.core_switching = None
        self.jtag_loaded = None
        self.core = None                        # the new core takes the full "core appeared" path
        print("m65d: JTAG %s %s (pid %d, about %.0f s)" % (
            "load of" if entry else "reboot (JPROGRAM) to flash slot 0 for", entry.src if entry else name,
            p.pid, est or 0), flush=True)
        return "ok loading %s over JTAG (about %.0f s)" % (name, est or 0)

    def jtag_busy(self):
        j = self.jtag
        return "err busy: JTAG %s of %s, %.0f s of about %.0f s" % (
            j["kind"], j["name"], time.time() - j["t0"], j["est"] or 0)

    def jtag_step(self, now):
        """follow the loader's output; when it has ended: the outcome, the core check, the queue"""
        j = self.jtag
        try:
            while True:
                d = j["proc"].stdout.read(4096)
                if not d:
                    break
                j["buf"] += d
        except (BlockingIOError, OSError, ValueError):
            pass
        while b"\n" in j["buf"]:
            line, j["buf"] = j["buf"].split(b"\n", 1)
            line = line.decode("utf-8", "replace").strip()
            if line.startswith("progress "):
                try:
                    j["pct"] = int(line.split()[1])
                except (IndexError, ValueError):
                    pass
                continue
            if line.startswith("result "):
                j["result"] = line
            if line:
                print("m65d: jtag: " + line, flush=True)
        rc = j["proc"].poll()
        limit = max(JTAG_TIMEOUT_MIN, 3 * (j["est"] or 0))
        if rc is None and now - j["t0"] > limit:
            print("m65d: JTAG %s of %s: no end after %.0f s, stopped" % (j["kind"], j["name"], limit),
                  flush=True)
            j["proc"].kill()
            rc = j["proc"].wait()
            j["result"] = j["result"] or "result fail why=timeout"
        if rc is None:
            return
        try:
            j["proc"].stdout.close()
        except OSError:
            pass
        secs = now - j["t0"]
        ok = rc == 0
        r = j["result"]
        fields = dict(kv.split("=", 1) for kv in r.split()[2:] if "=" in kv)
        self.jtag_last = {"name": j["name"], "kind": j["kind"], "ok": ok, "rc": rc, "seconds": round(secs, 1),
                          "why": fields.get("why", ""), "recovered": fields.get("recovered") == "1",
                          "at": round(now, 1)}
        e = j["entry"]
        if ok and e is not None:
            self.jtag_loaded = (e.name, e.id)
            try:
                if float(fields.get("data_seconds", 0)) > 1:
                    self.jtag_rate = os.path.getsize(e.where) / float(fields["data_seconds"])
            except (OSError, ValueError):
                pass
        print("m65d: JTAG %s of %s %s after %.1f s (exit %d%s)" % (
            j["kind"], j["name"], "done" if ok else "FAILED", secs, rc,
            ", the FPGA reloaded flash slot 0" if self.jtag_last["recovered"] else ""), flush=True)
        self.jtag = None
        self.sent = None                        # the INPUT register starts at zero in the new core
        self.input_dirty = True
        self.resend_at = now + 1.0
        self.next_core_check = now              # read the core id at once
        if ok and j["then"] and j["then"] != "mega65":
            self.via_mega65 = (j["then"], now + 30.0)   # the second half: from the MEGA65 to slot 1
        q, self.core_queued = getattr(self, "core_queued", None), None
        if q:
            print("m65d: queued " + self.switch_core(q), flush=True)

    def cores_json(self):
        import json as _json
        reg = self.registry()
        cores = []
        for k in reg.refresh():
            c = {"name": k.name, "id": k.id, "source": k.source, "title": k.title,
                 "main": getattr(k, "main", k.source == "flash")}
            if k.jtag:
                c["file"] = os.path.basename(k.where)
                c["present"] = os.path.isfile(k.where)
                c["estimate"] = self.jtag_estimate(k)
            else:
                c["slot"] = k.where
            cores.append(c)
        be = cable_present()
        out = {"cores": cores, "slot1": self.slot1, "cable": bool(be),
               "backend": be if isinstance(be, str) else None, "problems": reg.problems,
               "jtag_loaded": self.jtag_loaded[0] if self.jtag_loaded else None, "last": self.jtag_last}
        j = self.jtag
        if j:
            out["running"] = None
            out["loading"] = {"name": j["name"], "kind": j["kind"], "elapsed": round(time.time() - j["t0"], 1),
                              "estimate": j["est"], "progress": j["pct"]}
        else:
            c = self.br.core_id()
            out["running"] = self.core_name(c) if c is not None else None
            out["loading"] = None
        return "ok " + _json.dumps(out, separators=(",", ":"))

    def monitor(self, line, wait=True):
        with socket.create_connection(("127.0.0.1", self.args.mon_port), timeout=2) as s:
            s.sendall(line.encode() + b"\r")
            if wait:
                time.sleep(0.3)
            # (closing at once is fine: m65io queues what it received for the monitor)

    def sd_report(self):
        """mode (auto / image), the J12 card detect, and which SD bus the MEGA65 uses now ($D680
        bit 7 through the monitor; only on the MEGA65 core)"""
        st = self.br.sd_status()
        card = "?" if st is None else ("present" if st & 1 else "absent")
        bus = "?"
        if self.br.core_id() == 1:
            try:
                d = self.monitor_read(0xFFD3680, 1)
                if d:
                    bus = "1 (J12 card)" if d[0] & 0x80 else "0 (card.img)"
            except OSError:
                pass
        return "ok sd=%s j12card=%s bus=%s" % ("image" if self.ctrl & CTRL_SD_HIDE else "auto", card, bus)

    def monitor_read(self, addr, n):
        """read n <= 256 bytes through the monitor ('M' dumps 256 from addr)"""
        with socket.create_connection(("127.0.0.1", self.args.mon_port), timeout=2) as s:
            s.settimeout(1.0)
            s.sendall(b"M%x\r" % addr)
            out, t0 = b"", time.time()
            while not out.rstrip(b"\r\n ").endswith(b"\n.") and time.time() - t0 < 2:
                try:
                    out += s.recv(65536)
                except socket.timeout:
                    break
        data = b""
        for line in out.decode(errors="replace").splitlines():
            if line.startswith(":") and line.count(":") >= 2:
                data += bytes.fromhex(line.split(":")[2].strip())
        return data[:n]

    # ---- real-time clock: soft_rtc in the MEGA65 bitstream ($FFD7110..), no battery: set it
    # from the Rockchip's NTP-synchronised local time, at a second boundary, in one monitor
    # command starting with the seconds (which restarts the clock's sub-second counter)
    def rtc_schedule(self, delay=0.0):
        self.rtc_due = int(time.time() + delay) + 1

    def m65io_stat(self, key):
        """one integer field of m65io's stats file (RAM, rewritten twice a second); None if unknown"""
        try:
            for f in open(self.args.stats).read().split():
                if f.startswith(key + "="):
                    return int(f.split("=")[1])
        except (OSError, ValueError):
            pass
        return None

    def bridge_down(self):
        """m65io's count of status polls without the bridge (FPGA configuring, link problems)"""
        return self.m65io_stat("bridge_down")

    def follow_rate(self, down):
        """one SPI rate for the bridge: m65d uses the rate m65io has chosen for the loaded bitstream
        (m65io probes it at start, after every outage = reconfiguration, steps down on repeated
        dropouts and up again later, and publishes it as spi_hz in its stats file).  Taken only while
        m65io sees the bridge (its outage counter did not move since the last look), so a rate it is
        still trying out is never copied.  --hz fixes the rate instead (tests).  Called with the
        core check, 4 x per second: one file read in RAM."""
        if self.args.hz:
            return
        hz = self.m65io_stat("spi_hz")
        if hz and hz != self.spi_hz and down is not None and down == self.last_down:
            self.br.spi.max_speed_hz = hz
            self.spi_hz = hz
            print("m65d: SPI rate %d Hz (m65io's)" % hz, flush=True)

    def rtc_write(self, immediate=False):
        # immediate: right now, unaligned (a core just appeared: BASIC prints its banner from the
        # RTC about 4 s after the reconfiguration, so the first write must not wait for a second
        # boundary; the aligned repeat 2 s later restores the sub-second accuracy)
        t = time.time() if immediate else self.rtc_due
        if not immediate:
            self.rtc_due = int(t) + 3600              # and again every hour
        if self.core == m65x16.X16_CORE_ID:
            if ntp_synced():
                self.x16.rtc()
            else:
                self.rtc_due = time.time() + 20
            return
        if self.core != 1:
            return
        if not ntp_synced():
            # no battery clock: until NTP has synchronised, the Rockchip's time is stale
            # (2026-11-07 boot: set the MEGA65 to March) -- try again shortly
            self.rtc_due = time.time() + 20
            return
        if not immediate and abs(time.time() - t) > 1.0:
            # the due second was computed on a clock that has been stepped since (NTP's first
            # sync after a cold boot: +40 s on the Radxa CM3, 2026-11-10 -- it wrote the stale
            # second): write the current time now and an aligned copy 2 s later
            t = time.time()
            self.rtc_schedule(2.0)
        lt = time.localtime(t)
        bcd = lambda v: (v // 10) << 4 | v % 10
        regs = [bcd(lt.tm_sec), bcd(lt.tm_min), bcd(lt.tm_hour) | 0x80, bcd(lt.tm_mday),
                bcd(lt.tm_mon), bcd(lt.tm_year % 100), (lt.tm_wday + 1) % 7]   # 0 = Sunday
        try:
            self.monitor("sffd7110 " + " ".join("%02x" % v for v in regs), wait=False)
            print("m65d: RTC set to %s" % time.strftime("%Y-%m-%d %H:%M:%S", lt), flush=True)
            if self.rtc_repeat:                       # a core start: set it again shortly, in
                self.rtc_repeat = False               # case the first write met the boot
                self.rtc_schedule(5.0)
        except OSError as e:
            print("m65d: RTC set failed: %s" % e, flush=True)

    # ---- safe power off (Ctrl+Alt+End): MEGA65 screen says "shutting down", the Rockchip shuts
    # down; /lib/systemd/system-shutdown/m65-safe.shutdown replays /run/m65-shutdown-msg ("safe
    # to switch off", green border) once all file systems are read-only, just before the halt.
    # With plugd running on the PC that drives the smart plug (--plug-host), the hook also
    # sends it UDP "halted" (/run/m65-plug-host) and plugd cuts the power.
    def screen_text(self, text, border):
        """monitor commands writing text into the top row of the current text screen"""
        r = self.monitor_read(0xFFD3000, 0x80)
        if len(r) < 0x80:
            return []
        scr = r[0x60] | r[0x61] << 8 | r[0x62] << 16
        col = 0xFF80000 + (r[0x64] | r[0x65] << 8)
        chr16 = r[0x54] & 1
        code = lambda c: ord(c) - 64 if "A" <= c <= "Z" else ord(c)
        cells = [code(c) for c in text]
        if chr16:
            scr_b = sum(([c, 0] for c in cells), [])
            col_b = sum(([0, 1] for c in cells), [])
        else:
            scr_b, col_b = cells, [1] * len(cells)
        cmds = ["sffd3020 %02x %02x" % (border, border)]
        for base, data in ((scr, scr_b), (col, col_b)):
            for i in range(0, len(data), 16):        # the monitor takes short lines only
                cmds.append("s%x %s" % (base + i, " ".join("%02x" % v for v in data[i:i + 16])))
        return cmds

    def request_plug(self):
        """ask plugd (on the PC with the smart plug) to cut the power after the halt"""
        if not self.args.plug_host:
            return False
        host, _, port = self.args.plug_host.partition(":")
        port = int(port or 4530)
        try:
            with socket.create_connection((host, port), timeout=2) as c:
                c.sendall(b"poweroff\n")
                ok = c.recv(16).startswith(b"ok")
        except OSError as e:
            print("m65d: plugd at %s: %s" % (self.args.plug_host, e), flush=True)
            return False
        if ok:
            with open("/run/m65-plug-host", "w") as f:
                f.write("%s %d\n" % (host, port))
        return ok

    def poweroff(self):
        self.kbdmap_close("power off")
        if self.inp.linux_focus:                # the halt message is on the MEGA65 picture
            self.view("mega65")
        plug = self.request_plug()
        print("m65d: power off (Ctrl+Alt+End)%s" % (", plugd cuts the power" if plug else ""), flush=True)
        if self.core == 1:
            if plug:
                red, green = "SHUTTING DOWN - POWER OFF FOLLOWS", "ROCKCHIP HALTED - POWER OFF NOW"
            else:
                red, green = "SHUTTING DOWN - WAIT FOR: SAFE TO SWITCH OFF", "ROCKCHIP HALTED - SAFE TO SWITCH OFF"
            try:
                # build BOTH messages first: screen_text reads the VIC registers through the
                # monitor, and a read right after the red commands collided with their replies
                # (empty green message -> the screen stayed red)
                red_cmds = self.screen_text(("  " + red).ljust(50), 2)
                cmds = self.screen_text(("  " + green).ljust(50), 5)
                with open("/run/m65-shutdown-msg", "w") as f:
                    # leading CRs: end whatever half line the monitor still holds, or the
                    # first command (the green border) merges with it and is lost
                    f.write("\r\r" + "".join(c + "\r" for c in cmds))
                print("m65d: halted message: %d monitor commands" % len(cmds), flush=True)
                for c in red_cmds:
                    self.monitor(c, wait=False)
            except OSError as e:
                print("m65d: shutdown message: %s" % e, flush=True)
        subprocess.Popen(["systemctl", "poweroff"])

    CORE_SWITCH_TIMEOUT = 40.0      # a switch not seen finished by then is given up (via the MEGA65: <= 30 s)

    def switch_core(self, target):
        """a core switch; while one is in progress the latest request is queued and applied when it
        has finished (never accepted and dropped: 2026-12-04, a `core slot1` 0.5 s after `core
        mega65` found the old core still answering, said "already" and was lost)"""
        if self.jtag:
            self.core_queued = target
            print("m65d: core %s queued (JTAG %s of %s in progress)" % (target, self.jtag["kind"],
                                                                         self.jtag["name"]), flush=True)
            return "ok queued %s (JTAG %s of %s in progress)" % (target, self.jtag["kind"], self.jtag["name"])
        sw = getattr(self, "core_switching", None)
        if sw and time.time() < sw[1]:
            self.core_queued = target
            print("m65d: core %s queued (switch to %s in progress)" % (target, sw[0]), flush=True)
            return "ok queued %s (core switch to %s in progress)" % (target, sw[0])
        self.core_switching = None
        r = self.switch_core_now(target)
        if r.startswith("ok switching to "):
            final = r[len("ok switching to "):].split()[0]
            self.core_switching = (final, time.time() + self.CORE_SWITCH_TIMEOUT, self.CORE_IDS[final])
        return r

    def core_switch_step(self, c):
        """the running core id was read: a switch in progress has finished when its target runs (or has
        timed out); then a queued request is applied"""
        sw = getattr(self, "core_switching", None)
        if not sw:
            return
        if c == sw[2] or time.time() >= sw[1]:
            if c != sw[2]:
                print("m65d: core switch to %s not seen finished: given up" % sw[0], flush=True)
            self.core_switching = None
            q, self.core_queued = getattr(self, "core_queued", None), None
            if q:
                print("m65d: queued " + self.switch_core(q), flush=True)

    def switch_core_now(self, target):
        entry = self.registry().get(target) if target not in ("toggle", "slot1") else None
        if entry is not None and entry.jtag:
            return self.jtag_start(entry)       # a JTAG core: its bitstream over the cable
        cur = self.br.core_id()
        jt = self.jtag_loaded if cur is not None and self.jtag_loaded and self.jtag_loaded[1] == cur else None
        if cur is None or cur not in JTAG_IPROG_CORES:
            # no bridge (an unconfigured FPGA) or a JTAG core without the bridge's IPROG: JPROGRAM over
            # the cable makes the FPGA load flash slot 0; a slot-1 core follows via the MEGA65
            t = {"toggle": "mega65", "slot1": self.slot1}.get(target, target)
            if t in self.CORE_IDS and t in ("mega65", self.slot1) and cable_present():
                return self.jtag_start(None, then=t)
            if cur is None:
                return "err no bridge answer"
        names = self.CORE_NAMES
        if target == "toggle":
            target = "slot1" if cur == 1 else "mega65"
        if target == "slot1":
            target = self.slot1
        if target not in self.CORE_IDS:
            extra = "".join("|" + k.name for k in self.registry().jtag_cores())
            return "err core mega65|slot1|c64|amiga|x16|toggle" + extra
        if target != "mega65" and target != self.slot1:
            return "err flash slot 1 holds the %s core (M65_SLOT1 in m65d.env)" % self.slot1
        want, addr = self.CORE_IDS[target], (0x000000 if target == "mega65" else 0x800000)
        if want == cur and not jt:              # (a JTAG build with the same id: reload the flash one)
            return "ok already %s" % target
        self.jtag_loaded = None
        if cur == 1 or addr == 0:
            print("m65d: core %s -> %s (flash 0x%06x)" % (names.get(cur, cur), target, addr), flush=True)
        self.via_mega65 = None
        self.kbdmap_close("core switch")
        if self.inp.linux_focus and self.hdmi == "fpga":   # the reload resets the picture to the
            self.inp.set_linux_focus(False)                # core's (own HDMI: Linux keeps its keys)
        self.lx_drop("core switch", flush=True)  # the Amiga's shell: before its bridge goes away
        if cur != 1 and addr != 0:
            # The bridge's IPROG (rk_iprog) to a slot other than 0 lands in slot 0 when the running
            # bitstream was loaded over JTAG (2026-11-13, Radxa rig: JTAG-loaded C64 and Amiga ->
            # slot 1 = the MEGA65, BOOTSTS "VALID IPROG", no fallback: the WBSTAR write is lost; the
            # same IPROG from the flash-loaded Amiga reaches slot 1, and the MEGA65's own reconfig
            # works after a JTAG load).  A core in slot 1 is the only one that can come from the
            # flash without the MEGA65, so the other cores go there via the MEGA65: IPROG to slot 0,
            # then the MEGA65's reconfig (via_mega65_step) once its monitor answers.
            print("m65d: core %s -> %s via the MEGA65 (flash 0x000000, then 0x%06x)"
                  % (names.get(cur, cur), target, addr), flush=True)
            self.via_mega65 = (target, time.time() + 30.0)
            addr = 0
        if cur == 1:
            # MEGA65: its own reconfig ($D6C8..$D6CB = WBSTAR, low byte first; $D6CF <- $42 triggers).
            # WBSTAR is the flash BYTE address (measured 2026-12-11: 0x00800000 starts slot 1 in 1.6 s,
            # 0x006AC000 / 0x00700000 too; the old value addr >> 8 = 0x8000 only worked because the
            # FPGA scanned on from 32 KB through slot 0's data to slot 1's sync word, and fails once a
            # slot 0 build holds the sync pattern by chance: AA995566 at 0x6ABEE6 in rig-2026-12-11's)
            w = addr
            self.monitor("sffd36c8 %02x %02x %02x %02x" % (w & 0xFF, (w >> 8) & 0xFF,
                                                           (w >> 16) & 0xFF, w >> 24))
            self.monitor("sffd36cf 42")
        else:
            self.br.iprog(addr)
        self.sent = None
        self.resend_at = time.time() + 3.0
        self.next_core_check = time.time() + 3.0   # re-read the core id once the new one runs
        return "ok switching to %s%s" % (target, " via the MEGA65" if self.via_mega65 else "")

    def via_mega65_step(self, core, now):
        """second half of a switch via the MEGA65 (switch_core): once the MEGA65 runs and has run for
        a second (m65io's monitor pipe needs the bridge back), switch from there; given up after 30 s"""
        v = getattr(self, "via_mega65", None)
        if not v:
            return
        target, deadline = v
        if now > deadline:
            self.via_mega65 = None
            print("m65d: core switch to %s via the MEGA65: the MEGA65 did not come up, given up" % target,
                  flush=True)
            return
        if core != 1:
            self.via_mega65_seen = None
            return
        if not getattr(self, "via_mega65_seen", None):
            self.via_mega65_seen = now
            return
        if now - self.via_mega65_seen < 1.0:
            return
        self.via_mega65 = self.via_mega65_seen = None
        try:
            print("m65d: " + self.switch_core_now(target), flush=True)   # the second half of this switch
        except OSError as e:                # monitor not there yet: try again on the next check
            self.via_mega65 = (target, deadline)
            self.via_mega65_seen = now
            print("m65d: core switch via the MEGA65: %s, retrying" % e, flush=True)

    def system_action(self, act):
        if act.startswith("jtagmain "):         # Ctrl+Alt+F3..F8: the n-th @main JTAG core (cores.conf)
            n = int(act.split()[1])
            mains = self.registry().main_jtag()
            if n > len(mains):
                print("m65d: hotkey Ctrl+Alt+F%d: no JTAG core marked @main for it in cores.conf" % (n + 2),
                      flush=True)
                return
            act = "core " + mains[n - 1].name   # then as `core NAME` (queued during a load / switch)
        if act in ("kbdmap", "kbdmap off"):     # Ctrl+Alt+K / the key that closes the map
            r = self.kbdmap("toggle" if act == "kbdmap" else "off")
            print("m65d: " + r, flush=True)
            return
        if self.jtag and not (act.startswith("core ") or act == "poweroff"):
            print("m65d: hotkey %s ignored: %s" % (act, self.jtag_busy()[4:]), flush=True)
            return
        self.kbdmap_close("hotkey " + act)      # any other hotkey: the map goes first
        if act == "poweroff":
            self.poweroff()
            return
        if act.startswith("view "):
            r = self.view(act.split()[1])
            if not r.startswith("err no Linux picture"):   # (that one is logged by view())
                print("m65d: " + r, flush=True)
            return
        if act == "reset":
            self.command("reset")
        elif act.startswith("x16 "):            # X16 core hotkeys (m65input.X16_SYSTEM_KEYS)
            print("m65d: hotkey: " + self.command(act), flush=True)
        elif act.startswith("core "):
            print("m65d: " + self.switch_core(act.split()[1]), flush=True)

    # ---- keyboard focus, and with hdmi=fpga the picture: the carrier's HDMI output shows the core's
    # picture or the module's own (linux_fb, fed over BT.656 / BT1120), and the keyboard follows it.
    # hdmi=own: the module's HDMI port shows Linux; only the keyboard and mouse move.
    def view(self, target):
        if target in ("rise", "fall"):          # BT1120 capture edge (bring-up / diagnosis)
            self.vid_edge = 2 if target == "rise" else 0
            self.br.set_video((1 if self.inp.linux_focus and self.hdmi == "fpga" else 0) | self.vid_edge)
            return "ok view capture edge " + target
        if target == "diag":
            a = self.br.video_diag()
            time.sleep(0.2)
            b = self.br.video_diag()
            b["frames_per_s"] = ((b["frames"] - a["frames"]) & 0xFF) * 5
            b["bt_clk_mhz"] = round(((b["clk64k"] - a["clk64k"]) & 0xFFFF) * 65536 * 5 / 1e6, 1)
            core, cap = self.br.core_caps()
            b["receiver"] = int(has_linux_picture(core, cap, self.LINUX_PICTURE_CORES))
            b["hdmi"] = self.hdmi
            return "ok " + " ".join("%s=%s" % kv for kv in b.items())
        asked = target
        if target == "core":                    # the running core's own picture (any core)
            target = "mega65"
        if target == "toggle":
            target = "mega65" if self.inp.linux_focus else "linux"
        if target not in ("linux", "mega65"):
            return "err view linux|core|mega65|toggle|rise|fall|diag"
        self.kbdmap_close("view " + target)
        own = self.hdmi == "own"
        if target == "linux":
            core, pic = self.picture_core()
            if not own and not pic:
                # the keyboard would go to Linux while the HDMI output keeps the core's picture
                # (the user sees a dead keyboard): refuse, picture and keyboard stay with the core
                msg = "err no Linux picture in the %s core (this bitstream has no linux_fb); " \
                      "keyboard stays with the core" % self.CORE_NAMES.get(core, core)
                print("m65d: view linux refused: " + msg[4:], flush=True)
                return msg
            # the keyboard is released: the console sees the hotkey too.  Ctrl+Alt+Insert
            # would type ESC [2~ there (vim: insert mode) -- void it in the console keymap
            try:
                subprocess.run(["loadkeys"], input=b"control alt keycode 110 = VoidSymbol\n",
                               capture_output=True, timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        if not own:
            self.br.set_video((1 if target == "linux" else 0) | getattr(self, "vid_edge", 0))
        self.inp.set_linux_focus(target == "linux")
        name = asked if asked in ("core", "mega65", "linux") else target
        if own:
            # the module's own HDMI port shows Linux: only the keyboard and mouse move
            return "ok view %s: keyboard and mouse to %s (own HDMI: the FPGA output shows the core)" % (
                name, "Linux" if target == "linux" else "the core")
        return "ok view " + name

    # ---- the keyboard map on the HDMI output: m65kbdmap.py (a child process) draws it into the
    # framebuffer and says "shown"; then the Linux picture is switched on, the keyboard stays with
    # the core.  Closing: the core's picture first, then stdin to the renderer is closed (it puts
    # the framebuffer and the console mode back and exits; it also does that if m65d goes away).
    def kbdmap(self, arg):
        views = list(KBDMAP_VIEWS)
        if arg in ("", "toggle"):              # Ctrl+Alt+K: on, the other picture, off
            if not self.kbdmap_proc:
                arg = "on"
            elif self.kbdmap_view == self.kbdmap_order[0] and len(self.kbdmap_order) > 1:
                arg = self.kbdmap_order[1]
            else:
                arg = "off"
        if arg == "off":
            return self.kbdmap_close("off")
        if arg not in ["on"] + views:
            return "err kbdmap [on|off|toggle|%s]" % "|".join(views)
        if self.kbdmap_proc:
            if arg == "on" or arg == self.kbdmap_view:
                return "ok kbdmap already on (%s)" % self.kbdmap_view
            try:                                # the renderer has both pictures: switch
                self.kbdmap_proc.stdin.write(("view %s\n" % arg).encode())
                self.kbdmap_proc.stdin.flush()
            except OSError as e:
                self.kbdmap_close("renderer gone: %s" % e)
                return "err kbdmap: renderer gone"
            self.kbdmap_view = arg
            print("m65d: kbdmap view %s" % arg, flush=True)
            return "ok kbdmap view %s" % arg
        if arg == "on":
            arg = os.environ.get("M65_KBDMAP_VIEW", views[0]).strip().lower()
            arg = arg if arg in views else views[0]
        order = [arg] + [v for v in views if v != arg]
        if self.inp.linux_focus:
            return "err the keyboard is with Linux (view linux): the map shows the core's keyboard"
        own = self.hdmi == "own"
        core, pic = self.picture_core()
        if not own and not pic:
            msg = "err no Linux picture in the %s core: no keyboard map on HDMI" % self.CORE_NAMES.get(core, core)
            print("m65d: kbdmap refused: " + msg[4:], flush=True)
            return msg
        if core is None:
            return "err kbdmap: no core answers"
        if own and not os.path.exists(KBDMAP_FB):
            # the kernel makes the framebuffer when a display is first seen on the HDMI port
            return "err kbdmap: no framebuffer (%s): no display on the module's HDMI port since boot" % KBDMAP_FB
        if core == 5:                           # the X16: one PC-shaped picture (renderer --core 5)
            arg, order = "pc", ["pc"]
        args = [sys.executable, "-B", KBDMAP_SCRIPT, "--fb", KBDMAP_FB, "--wait", "stdin",
                "--core", str(core), "--slot1", self.slot1, "--views", ",".join(order)]
        if own:                                 # the Linux screen: centred, the map stays up while typing
            args += ["--hdmi", "own"]
        args += list(KBDMAP_EXTRA)
        if self.inp.amiga:
            args += ["--amiga-kbd", self.inp.amiga_kbd]

        def child():                            # ordinary scheduling (m65d runs SCHED_FIFO)
            try:
                os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
                os.nice(5)
            except (AttributeError, OSError):
                pass
        try:
            p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, preexec_fn=child)
        except OSError as e:
            return "err kbdmap: %s" % e
        os.set_blocking(p.stdout.fileno(), False)
        self.kbdmap_proc, self.kbdmap_shown, self.kbdmap_t = p, False, time.time()
        self.kbdmap_order, self.kbdmap_view = tuple(order), arg
        # FPGA picture: the map hides the core's picture, the next key closes it (m65input
        # KBDMAP_ANY_KEY).  Own HDMI: it is on the other screen and stays up while the core is used.
        self.inp.kbdmap = not own
        print("m65d: kbdmap drawing %s (pid %d)" % (arg, p.pid), flush=True)
        if own:
            st = hdmi_status()
            return "ok kbdmap on (%s) on the Linux screen%s" % (
                arg, "" if st == "connected" else
                " (HDMI %s: nothing to see until a display is attached)" % (st or "connector missing"))
        return "ok kbdmap on (%s)" % arg

    def kbdmap_step(self):
        p = self.kbdmap_proc
        if p is None:
            return
        try:
            data = os.read(p.stdout.fileno(), 256)
        except BlockingIOError:
            data = None
        except OSError:
            data = b""
        if data and b"shown" in data and not self.kbdmap_shown:
            self.kbdmap_shown = True
            if self.hdmi == "fpga":
                self.br.set_video(1 | getattr(self, "vid_edge", 0))
            print("m65d: kbdmap shown after %.0f ms" % ((time.time() - self.kbdmap_t) * 1000), flush=True)
        if data == b"" or p.poll() is not None:
            self.kbdmap_close("renderer ended")
        elif not self.kbdmap_shown and time.time() - self.kbdmap_t > KBDMAP_TIMEOUT:
            self.kbdmap_close("renderer timeout")

    def kbdmap_close(self, why):
        p = self.kbdmap_proc
        if p is None:
            return "ok kbdmap off"
        self.kbdmap_proc, self.kbdmap_view = None, None
        self.inp.kbdmap = False
        if self.kbdmap_shown and not self.inp.linux_focus and self.hdmi == "fpga":
            self.br.set_video(getattr(self, "vid_edge", 0))     # the core's picture again
        self.kbdmap_shown = False
        try:
            p.stdin.close()                     # the renderer restores the framebuffer and exits
        except OSError:
            pass
        try:
            p.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        try:
            p.stdout.close()
        except OSError:
            pass
        if p.returncode != 0:
            # killed or failed: the console may still be in graphics mode (fbcon not drawing)
            try:
                import fcntl
                fd = os.open("/dev/tty0", os.O_RDWR | os.O_NOCTTY)
                try:
                    fcntl.ioctl(fd, 0x4B3A, 0)  # KDSETMODE KD_TEXT
                finally:
                    os.close(fd)
            except OSError:
                pass
        print("m65d: kbdmap off (%s, renderer exit %s)" % (why, p.returncode), flush=True)
        return "ok kbdmap off"

    # ---- the Amiga core's Linux shell (host-master bitstreams; QNICE bitstreams: nothing changes)
    def lx_check(self, core, reconfigured):
        # Any core other than the Amiga (id 3): nothing at all, not one extra SPI transfer.  The
        # Amiga: one STATUS read per FPGA configuration tells a host-master build (byte 72 != 0)
        # from a QNICE build; a QNICE build is then left alone until the next configuration.
        if reconfigured or core != self.lx_core:
            self.lx_core = core
            self.lx_probed = False
            self.lx_settle = time.time() + 1.0   # m65io's reconfiguration count lags (0.5 s stats)
        if self.lx is not None and (core != 3 or reconfigured):
            self.lx_drop("FPGA reconfigured" if reconfigured else "other core")
        if core != 3 or self.lx is not None or self.lx_probed or time.time() < self.lx_retry \
                or time.time() < self.lx_settle:
            return
        self.lx_retry = time.time() + 2.0
        try:
            from lxcore.bus import SpiLink
            from lxamiga import m2m
            from lxamiga.shell import AmigaShell
            link = SpiLink(self.br.spi)
            if link.status().version == 0:
                self.lx_probed = True   # a QNICE bitstream: the firmware serves the menu
                return
            lx = AmigaShell(m2m.M2MBus(link), self.args.amiga_menus, self.args.amiga_dir,
                                    card_img=self.args.card, state_path=self.args.amiga_state,
                                    log=lambda m: print("m65d: " + m, flush=True))
            lx.attach()
            self.lx = lx
            self.lx_lost = False
        except Exception as e:
            if type(e).__name__ != "BusError":
                traceback.print_exc()
            elif not getattr(self, "lx_lost", False):  # bridge away: one line per outage
                print("m65d: lxshell: %s, retrying" % e, flush=True)
                self.lx_lost = True
            sys.stdout.flush()

    def lx_drop(self, why, flush=False):
        """detach the shell; it attaches again (start or adopt, by the start marker) once the Amiga
        answers.  flush: write the floppy's written tracks back first (before a core switch)"""
        if self.lx is None:
            return
        if flush:
            try:
                for _ in self.lx.flush_all():
                    pass
            except Exception as e:
                print("m65d: lxshell: write-back before the switch: %s" % e, flush=True)
        self.lx.detach()
        self.lx = None
        print("m65d: lxshell detached (%s)" % why, flush=True)

    def lx_step(self):
        # keys to the shell and its poll; returns the seconds it wants until the next call
        if self.lx is None:
            return 1.0
        try:
            cols = [a | b for a, b in zip(self.cols, self.inp.matrix())]
            ctrl = self.ctrl | getattr(self, "keys_ctrl", 0) | self.inp.ctrl_bits()
            self.lx.keys(cols, ctrl, time.monotonic())
            wait = self.lx.poll(time.monotonic())
            mode = self.lx.keyboard_mode()          # the menu's Keyboard radio -> m65input's map
            if mode and mode != self.inp.amiga_kbd:
                self.inp.set_amiga_keyboard(mode)
                self.input_dirty = True
            if self.lx.kbd_to_core != self.lx_kbd:     # menu opened / closed: re-push the keyboard
                self.lx_kbd = self.lx.kbd_to_core
                self.input_dirty = True
            return wait
        except Exception as e:
            if type(e).__name__ == "BusError":     # bridge lost (reconfiguration, link fault)
                self.lx_lost = True
                self.lx_drop("bridge lost: %s" % e)
            else:
                traceback.print_exc()
                sys.stdout.flush()
                self.lx_drop("fault")
            return 0.5

    def amiga(self, arg):
        if arg in ("", "status"):
            if self.lx is None:
                return "ok lxshell=off (core %s)" % self.CORE_NAMES.get(self.core, self.core)
            x = self.lx
            mach = getattr(x, "values", None) is not None and x.values.get("shell:machine")
            return ("ok lxshell=on task=%s menu=%s kbd_to_core=%s adf=%s rtc=%s machine=%s kick=%s cfm=%s bus=%s"
                    % (x.task_kind, x.menu_open, x.kbd_to_core, x.adf, x.rtc_on(), mach or "-",
                       getattr(x, "kick_loaded", None), "".join("%04x" % w for w in getattr(x, "cfm", None) or []),
                       ",".join("%s=%d" % kv for kv in x.bus.stats.items())))
        if arg == "screen":
            if self.lx is None:
                return "err lxshell=off"
            import json as _json
            from lxcore.display import glyph, SA_DIM
            sc = self.lx.scr
            rows = ["".join(glyph(sc.ch[y * sc.dx + x]) for x in range(sc.dx)) for y in range(sc.dy)]
            inv = [y for y in range(sc.dy) if any(sc.at[y * sc.dx + x] & 0x80 for x in range(1, sc.dx - 1))]
            dim = [y for y in range(sc.dy) if any(sc.at[y * sc.dx + x] == SA_DIM for x in range(1, sc.dx - 1))]
            return "ok " + _json.dumps({"menu": self.lx.menu_open, "window": getattr(self.lx, "window_now", None),
                                        "inv": inv, "dim": dim, "rows": rows}, separators=(",", ":"))
        if arg == "import":
            from lxcore import fatimg
            dst = self.args.amiga_dir
            os.makedirs(dst, exist_ok=True)
            img = fatimg.FatImage(self.args.card)
            done = []
            try:
                for name, is_dir, size in img.list("/amiga"):
                    low = name.lower()
                    if is_dir or not (low.endswith((".adf", ".rom")) or low == "aexp_screen.cfg"):
                        continue
                    target = os.path.join(dst, name)
                    if os.path.exists(target):
                        continue          # never overwrite the module's own copy
                    with open(target + ".tmp", "wb") as f:
                        f.write(img.read("/amiga/" + name))
                    os.replace(target + ".tmp", target)
                    done.append(name)
            finally:
                img.close()
            return "ok imported %d file(s): %s" % (len(done), " ".join(done) or "-")
        return "err amiga [status|import|screen]"

    # ---- control commands
    def command(self, line):
        p = line.strip().split(" ", 1)
        if not p or not p[0]:
            return "ok"
        cmd, rest = p[0].lower(), (p[1] if len(p) > 1 else "")
        a = rest.split()
        if self.jtag and cmd not in JTAG_OK_CMDS:
            return self.jtag_busy()
        if cmd == "cores":
            return self.cores_json()
        if cmd == "caps":
            # what this daemon supports (the browser viewer hides the rest)
            return "ok caps " + " ".join([
                "cores=" + ",".join(str(c) for c in sorted(self.CORE_NAMES)),
                "hdmi=" + self.hdmi, "hdmi_cfg=" + (self.hdmi_cfg or "-"),
                "linux_picture=" + ",".join(str(c) for c in sorted(self.linux_picture_cores())),
                "x16card=" + ("ls,df,get,put,rm,mkdir" if m65x16card else "none"),
                "x16upload=" + (m65x16card.UPLOAD if m65x16card else "none"),
                "x16prg=%d" % self.x16_feature("prg"), "x16keys=type,key,keys,pckeys", "pckeys=5",
                "x16nmi=%d" % self.x16_feature("nmi"), "x16pads=1",
                "x16nvram=1", "x16peek=%d" % self.x16_feature("peek"), "x16state=1", "x16keylog=1",
                "x16cardpath=rest", "x16cfg=1", "corelist=1", "jtag=" + ("cable" if cable_present() else "nocable"),
                "zxn=" + ",".join(sorted(list(m65zxn.zxnkeys.SPECIAL) + ["hard_reset"])),
                "zxncard=" + ("ls,df,get,put,rm,mkdir" if m65zxncard else "none")])
        if cmd == "x16peek":
            # x16peek ADDR [N]: N (1..256, default 1) bytes of low RAM from ADDR (hex: $037B, 0x037B,
            # 037B), read from the core's shadow of low RAM: the machine is not touched
            if self.core != m65x16.X16_CORE_ID:
                return "err x16peek: not on this core"
            try:
                addr = m65x16.parse_addr(a[0]) if a else None
                if addr is None:
                    raise ValueError("x16peek ADDR [N]")
                n = int(a[1]) if len(a) > 1 else 1
                data = self.x16.peek(addr, n)
            except (ValueError, RuntimeError) as e:
                return "err x16peek: %s" % e
            return "ok x16peek $%04X %d %s" % (addr, n, data.hex())
        if cmd == "x16state":
            # norom / reset / halted / input (the screen editor waits for a line) / running / unknown
            if self.core != m65x16.X16_CORE_ID:
                return "ok x16state off (core %s)" % self.CORE_NAMES.get(self.core, self.core)
            try:
                state, detail = self.x16.state()
            except (ValueError, RuntimeError) as e:
                return "err x16state: %s" % e
            return "ok x16state %s (%s)" % (state, detail)
        if cmd == "x16":
            # the option builds' CPU speed and CPU select (m65x16.Config)
            if self.core != m65x16.X16_CORE_ID:
                return "err x16: the X16 core is not running (core %s)" % self.CORE_NAMES.get(self.core, self.core)
            return self.x16cfg.command(rest)
        if cmd == "x16keylog":
            # the last 32 IBM key numbers sent to core 5: JSON [{"t", "code", "key", "up", "src"}]
            import json as _json
            log = [{"t": round(t, 3), "code": c, "key": c & 0x7F, "up": bool(c & 0x80), "src": src}
                   for t, c, src in list(self.x16.keylog)]
            return "ok " + _json.dumps(log, separators=(",", ":"))
        if cmd == "x16prg":
            # x16prg NAME [run]: /run/m65/upload/NAME into the X16's RAM (CPU halted, no card), then
            # RUN typed for a BASIC program at $0801, or SYS <address> for another load address
            if self.core != m65x16.X16_CORE_ID:
                return "err x16prg: not on this core"
            st = self.x16.status()
            if not st or st.get("ver", 0) < 3:
                return "err x16prg: this X16 bitstream has no RAM write port (status version < 3)"
            if not a or "/" in a[0] or a[0].startswith("."):
                return "err x16prg NAME [run]"
            up = m65x16card.UPLOAD if m65x16card else "/run/m65/upload"
            try:
                prg = open(os.path.join(up, a[0]), "rb").read()
                la = self.x16.load_prg(prg)
            except (OSError, ValueError, RuntimeError) as e:
                return "err x16prg: %s" % e
            run = len(a) > 1 and a[1] == "run"
            if run:
                self.x16_queue_chars("run\n" if la == m65x16.BASIC_START else "sys %d\n" % la)
            print("m65d: x16prg %s: %d bytes at $%04X%s" % (a[0], len(prg) - 2, la, ", started" if run else ""),
                  flush=True)
            return "ok x16prg %s %d bytes at $%04X%s" % (a[0], len(prg) - 2, la, "; started" if run else "")
        if cmd == "zxncard":
            if not m65zxncard:
                return "err zxncard: m65zxncard.py not installed"
            return m65zxncard.command(os.environ.get("M65_ZXN_IMAGE", "/root/m65/zxnext/card.img"), rest,
                                      self.x16_hold, lambda: self.core == m65zxn.ZXN_CORE_ID)
        if self.core == m65zxn.ZXN_CORE_ID or cmd == "zxn":
            r = m65zxn.zxn_command(self, cmd, rest) if self.core == m65zxn.ZXN_CORE_ID else \
                "err zxn: the Next-compatible core is not running"
            if r is not None:
                return r
        if cmd == "x16card":
            if not m65x16card:
                return "err x16card: m65x16card.py / x16part.py not installed"
            card = os.environ.get("M65_CARD", "")
            # package 4: the rest of the line, so names with blanks work ("get MY GAME.PRG")
            return m65x16card.command(card, rest, self.x16_hold, lambda: self.core == m65x16.X16_CORE_ID)
        if cmd == "status":
            st = self.br.status()
            x = self.x16cfg.status_fields() if self.core == m65x16.X16_CORE_ID else ""
            return ("ok " + " ".join("%s=%s" % kv for kv in st.items()) + x + " " + self.io_stats()
                    + " inputs=" + self.inp.describe())
        if cmd == "temps":
            return "ok " + self.temps()
        if cmd == "amiga":
            return self.amiga(rest.strip())
        if cmd == "latency":
            return self.latency(rest.strip())
        if cmd == "view":
            # view linux|mega65|toggle: keyboard focus (+ the HDMI picture with hdmi=fpga; Ctrl+Alt+Insert)
            # view rise|fall: BT1120 capture edge; view diag: linux_fb receiver state
            return self.view(a[0] if a else "toggle")
        if cmd == "kbdmap":
            return self.kbdmap(rest.strip().lower())
        if cmd == "rtc":
            self.rtc_schedule()
            return "ok RTC set at the next full second"
        if cmd == "poweroff":
            self.poweroff()
            return "ok shutting down"
        if cmd == "inputs":
            # live view of the USB input state, e.g. while pressing pad buttons
            j1, j2 = self.inp.joysticks()
            bits = lambda j: "".join(n if j >> i & 1 else "-" for i, n in enumerate("UDLRF"))
            pads = " ".join("pad@port%d[hat=%d,%d stick=%d,%d dpad=%x fire=%s keys=%s]" % (
                p.port, p.hat[0], p.hat[1], p.stick[0], p.stick[1], p.dpad,
                ",".join("%x" % c for c in sorted(p.fire)) or "-",
                ",".join("%x" % c for c in sorted(p.keys)) or "-") for p in self.inp.pads)
            return "ok port1=%s port2=%s %s pots=%s keys=%s ports=%s devices=%s" % (
                bits(j1), bits(j2), pads, ",".join("%02x" % p for p in self.inp.pots()),
                ",".join(str(k) for k in sorted(self.inp.kbd_keys)) or "-",
                "swapped" if self.inp.joy_swap else "normal", self.inp.describe())
        if cmd == "joyswap":
            self.inp.swap_ports()
            self.input_dirty = True
            return "ok ports %s" % ("swapped" if self.inp.joy_swap else "normal")
        if cmd == "reset":
            self.ctrl |= 1
            self.input_dirty = True
            self.reset_until = time.time() + 0.2
            return "ok"
        if cmd == "utilmenu":
            if self.core != 1:
                return "err the MEGA65 core is not running"
            self.util_alt_until = time.time() + UTILMENU_HOLD
            self.ctrl |= 1                    # ALT goes out with the reset pulse, in one frame
            self.input_dirty = True
            self.reset_until = time.time() + 0.2
            print("m65d: utilmenu: ALT held for %.0f s, CPU reset" % UTILMENU_HOLD, flush=True)
            return "ok ALT held for %.0f s, reset; the menu waits until ALT is released" % UTILMENU_HOLD
        if cmd == "keylog":
            # last USB keyboard events "code:value" (1 press, 0 release, 2 repeat) + matrix
            return "ok %s | matrix %s" % (" ".join(self.inp.keylog),
                                           " ".join("%02x" % c for c in self.inp.matrix()))
        if cmd == "core":
            if not a:
                if self.jtag:                   # the FPGA is being configured: no bridge to ask
                    return "ok core=None slot1=%s loading=%s" % (self.slot1, self.jtag["name"])
                c = self.br.core_id()
                r = "ok core=%s slot1=%s" % (self.core_name(c), self.slot1)
                if c is not None and self.jtag_loaded and self.jtag_loaded[1] == c:
                    r += " jtag=" + self.jtag_loaded[0]
                return r
            return self.switch_core(a[0].lower())
        if cmd == "hold_reset":
            self.ctrl = (self.ctrl | 1) if a and a[0] == "1" else (self.ctrl & ~1)
            self.input_dirty = True
            return "ok"
        if cmd in ("restore", "capslock"):
            bit = 2 if cmd == "restore" else 4
            self.ctrl = (self.ctrl | bit) if a and a[0] == "1" else (self.ctrl & ~bit)
            self.input_dirty = True
            return "ok"
        if cmd == "sd":
            # ctrl b3 (the old "J12 MISO instead of the emulator's" switch) is never set any more
            if a:
                m = a[0].lower()
                if m in ("image", "emu"):
                    self.ctrl = (self.ctrl | CTRL_SD_HIDE) & ~8
                elif m in ("auto", "card", "phys"):
                    self.ctrl = self.ctrl & ~(CTRL_SD_HIDE | 8)
                else:
                    return "err sd [auto|image]"
                self.input_dirty = True
            return self.sd_report()
        if cmd == "ethremote":
            if a:
                if a[0].lower() not in ("on", "off"):
                    return "err ethremote [on|off]"
                self.ctrl = (self.ctrl | CTRL_ETHREMOTE) if a[0].lower() == "on" else (self.ctrl & ~CTRL_ETHREMOTE)
                self.input_dirty = True
            return "ok ethremote=%s" % ("on" if self.ctrl & CTRL_ETHREMOTE else "off")
        if cmd == "joy":
            self.ja, self.jb = int(a[0], 0), int(a[1], 0)
            self.input_dirty = True
            return "ok"
        if cmd == "pots":
            # pots <p1x> <p1y> <p2x> <p2y> (hex SID values) overrides mouse/paddles; "pots off"
            self.pots_override = None if a and a[0] == "off" else tuple(int(v, 16) for v in a[:4])
            self.input_dirty = True
            return "ok"
        if cmd == "mouse":
            # mouse <dx> <dy> [buttons]: counts (dy > 0 = up), buttons b0 left b1 right b2 middle;
            # "mouse off" = no mouse (pots read $FF again)
            if a and a[0] == "off":
                for ax in (self.inp.ax, self.inp.ay):   # in place: keeps the core's rate
                    ax.target = ax.out = 0.0
                for ax in (getattr(self.inp, "zx", None), getattr(self.inp, "zy", None)):
                    if ax is not None:
                        ax.target = ax.out          # the Next: drop what is not out yet
                self.inp.script_buttons = 0
            else:
                self.inp.move_mouse(int(a[0]), int(a[1]), int(a[3]) if len(a) > 3 else 0)
                if len(a) > 2:
                    self.inp.script_buttons = int(a[2], 0)
            self.input_dirty = True
            return "ok pots %s" % " ".join("%02x" % p for p in self.inp.pots())
        if cmd == "pckeys":
            # pckeys <code,code,...> (or none): the held PC keys as Linux key codes in press order
            # (the browser viewer on core 5; no MEGA65 matrix in between)
            if self.core != m65x16.X16_CORE_ID:
                return "err pckeys: not on this core"
            try:
                codes = [int(x) for x in rest.replace(",", " ").split()]
            except ValueError:
                return "err pckeys <linux key codes>"
            self.x16_pckeys(codes)
            return "ok"
        if cmd == "keys" and self.core == m65x16.X16_CORE_ID:
            cols = [int(v, 16) for v in a[:9]] + [0] * (9 - len(a[:9]))
            self.x16_keys_state(cols, int(a[9], 16) if len(a) > 9 else 0)
            return "ok"
        if cmd == "key" and self.core == m65x16.X16_CORE_ID:
            hold = int(a[1]) / 1000.0 if len(a) > 1 else 0.06
            name = a[0]
            if name.upper() in self.X16_KEYNAMES:
                k = self.X16_KEYNAMES[name.upper()]
                t = time.time()
                self.x16q += [(t, [k]), (t + hold, [k | 0x80])]
                return "ok"
            if len(name) == 1 and name in m65input.US_CHARS:
                self.x16_queue_chars(name, hold=hold)
                return "ok"
            try:
                combo = key_combo(name)
            except KeyError:
                return "err no key for %r" % name
            inv = self.x16_matrix_map()
            if any(p not in inv for p in combo):
                return "err no X16 key for %r" % name
            press = [m65x16.ibm_key(inv[p], True) for p in combo]
            t = time.time()
            self.x16q += [(t, press), (t + hold, [k | 0x80 for k in reversed(press)])]
            return "ok"
        if cmd in ("type", "typecase") and self.core == m65x16.X16_CORE_ID:
            # the X16 core: US-layout keys as the SMC sends them (PETSCII upper case from unshifted
            # letters, as on a real X16 at its READY prompt; typecase: capitals with Shift)
            text = rest.replace("\\n", "\n")
            if cmd == "type":
                text = "".join(ch.lower() if ch.isalpha() else ch for ch in text)
            bad = [ch for ch in text if ch not in m65input.US_CHARS]
            if bad:
                return "err no key for %r" % bad[0]
            self.x16_queue_chars(text)
            return "ok %d keys" % len(text)
        if cmd == "keys":
            self.cols = [int(v, 16) for v in a[:9]] + [0] * (9 - len(a[:9]))
            # optional 10th value: the dedicated cursor keys, 10 = up, 20 = left (INPUT ctrl b4 / b5)
            self.keys_ctrl = (int(a[9], 16) & 0x30) if len(a) > 9 else 0
            self.input_dirty = True
            return "ok"
        if cmd == "key":
            hold = int(a[1]) / 1000.0 if len(a) > 1 else 0.06
            if a[0].upper() in ("UP", "LEFT") and not self.inp.matrix_cursor:
                self.queue_keys([a[0].upper()], hold=hold)   # the dedicated key
            else:
                self.queue_keys([key_combo(a[0])], hold=hold)
            return "ok"
        if cmd in ("type", "typecase"):
            text = rest.replace("\\n", "\n")
            combos = []
            if self.core == 3:
                # the Amiga core: through the key map of its keyboard mode, as a US keyboard would
                # type it (the MEGA65 matrix names below mean other characters there)
                mode = getattr(self.inp, "amiga_kbd", "amiga")
                for ch in text:
                    if cmd == "type" and ch.isalpha():
                        ch = ch.lower()
                    if ch not in m65input.US_CHARS:
                        return "err no key for %r" % ch
                    names = m65input.amiga_combo(mode, *m65input.US_CHARS[ch])
                    if not names:
                        return "err no key for %r (Amiga keyboard mode %s)" % (ch, mode)
                    combos.append([KEYPOS[n] for n in names])
                self.queue_keys(combos)
                return "ok %d keys" % len(text)
            try:
                for ch in text:
                    c = key_combo(ch)
                    if cmd == "typecase" and ch.isalpha() and ch.isupper():
                        c = [KEYPOS["LSHIFT"]] + c
                    combos.append(c)
            except KeyError as e:
                return "err no key for %r" % e.args[0]
            self.queue_keys(combos)
            return "ok %d keys" % len(text)
        return "err unknown command"

    def step_loading(self, now):
        """while the FPGA is configured over JTAG: USB input is read (hotkeys: core requests are queued),
        nothing goes to the FPGA, control commands are answered"""
        while self.inp.actions:
            self.system_action(self.inp.actions.pop(0))
        changed, wait = self.inp.maintain(time.monotonic())
        if changed:
            self.input_dirty = True
        evfds = self.inp.fds()
        out = self.jtag["proc"].stdout
        socks = [self.ctl_srv] + list(self.ctl_clients) + evfds + [out]
        r, _, _ = select.select(socks, [], [], min(wait, 0.1))
        for s in r:
            if s is out:
                continue                          # read by jtag_step
            if isinstance(s, int):
                if self.inp.handle(s):
                    self.input_dirty = True
                continue
            self.serve_ctl(s)

    def serve_ctl(self, s):
        """the listening socket or one control client is readable"""
        if s is self.ctl_srv:
            c, _ = s.accept()
            self.ctl_clients[c] = b""
            return
        try:
            d = s.recv(4096)
        except OSError:
            d = b""
        if not d:
            del self.ctl_clients[s]
            s.close()
            return
        buf = self.ctl_clients[s] + d
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            try:
                reply = self.command(line.decode("utf-8", "replace"))
            except Exception as e:  # keep serving
                reply = "err %s" % e
            try:
                s.sendall((reply + "\n").encode())
            except OSError:
                pass
        self.ctl_clients[s] = buf

    # ---- main loop
    def loop(self):
        while True:
            try:
                self.step()
            except Exception:                     # keep the keyboard alive; log and go on
                traceback.print_exc()
                sys.stdout.flush()
                time.sleep(0.1)

    def step(self):
        now = time.time()
        if self.jtag:
            self.jtag_step(now)
        if self.jtag:
            self.step_loading(now)
            return
        if self.reset_until and now >= self.reset_until:
            self.ctrl &= ~1
            self.input_dirty = True
            self.reset_until = 0.0
        self.run_keys(now)
        if self.core == m65x16.X16_CORE_ID and getattr(self, "x16_pc_repeat", None):
            self.x16_pc_typematic(now)
        if self.x16q:
            self.x16_run_keys(now)
        if self.zxn.q and self.core == m65zxn.ZXN_CORE_ID:
            self.zxn.step(now)
        if self.esp:
            self.esp.poll()
        if self.util_alt_until and now >= self.util_alt_until:
            self.util_alt_until = 0.0
            self.input_dirty = True
        if self.core == 1 and now - self.sent_at >= INPUT_KEEPALIVE:
            self.input_dirty = True               # MEGA65 keepalive (push_input sends it)
        if self.resend_at and now >= self.resend_at:     # new core is up: resend inputs
            self.sent = None
            self.input_dirty = True
            self.resend_at = 0.0
        while self.inp.actions:
            self.system_action(self.inp.actions.pop(0))
        self.kbdmap_step()
        if now >= self.next_core_check:        # which core runs: cursor key encoding
            self.next_core_check = now + 0.25
            c = self.br.core_id()
            down = self.bridge_down()
            if c == 1 and down is not None and self.last_down is not None and down > self.last_down:
                self.rtc_write(immediate=True)        # the FPGA was away (reconfigured): set it again
                self.rtc_schedule(2.0)
                self.rtc_repeat = True
            reconf = down is not None and self.last_down is not None and down > self.last_down
            if reconf:                                # the FPGA's INPUT register is zero again
                self.x16cfg.forget()                  # (another bitstream: its own speed steps)
                self.sent = None
                self.input_dirty = True
            self.follow_rate(down)
            if down is not None:
                self.last_down = down
            self.lx_check(c, reconf)
            self.via_mega65_step(c, now)
            if c is not None:
                self.core_switch_step(c)
            if c == m65x16.X16_CORE_ID:
                self.x16_step(now)
            if c is not None and c != self.core:
                self.x16_pc_order, self.x16_pc_repeat = [], None      # the viewer's pckeys set
                self.x16cfg.forget()
                self.zxn.reset_state()
                if self.core is not None:
                    self.kbdmap_close("core change")
                self.core = c
                self.core_check_picture(c)
                if self.esp:
                    self.esp.update(c, self.core_cap)
                if c == 1:
                    self.rtc_write(immediate=True)    # MEGA65 (re)configured: its RTC is unset;
                    self.rtc_schedule(2.0)            # write now, aligned again in 2 s and 5 s
                    self.rtc_repeat = True            # later (BASIC's banner reads the RTC once,
                                                      # ~4 s after the reconfiguration)
                self.inp.set_core(c)        # C64 / Amiga: cursor up/left dedicated keys only;
                self.input_dirty = True     # Amiga: its key map and quadrature mouse
                print("m65d: core %s, cursor up/left %s%s" % (
                    self.CORE_NAMES.get(c, c),
                    "as dedicated keys + RSHIFT/cursor matrix" if self.inp.matrix_cursor
                    else "as dedicated keys only",
                    ", Amiga key map + mouse" if self.inp.amiga else
                    ", Amiga mouse" if self.inp.qmouse else ""), flush=True)
        if self.rtc_due and time.time() >= self.rtc_due:
            self.rtc_write()
        changed, wait = self.inp.maintain(time.monotonic())   # hot-plug, mouse rate limit
        wait = min(wait, self.lx_step())
        if self.rtc_due:
            wait = min(wait, max(0.0, self.rtc_due - time.time()))
        if changed:
            self.input_dirty = True
        self.push_input()
        evfds = self.inp.fds()
        socks = [self.ctl_srv] + list(self.ctl_clients) + evfds
        lead = self.inp.lead_pending()
        if lead:
            self.input_dirty = True          # modifier-first combo: key part follows
        r, _, _ = select.select(socks, [], [], min(wait, 0.005 if self.keyq or lead else 0.05))
        for s in r:
            if isinstance(s, int):                # evdev device
                if self.inp.handle(s):
                    self.input_dirty = True
                continue
            if self.jtag and s is self.jtag["proc"].stdout:
                continue                          # (a load started by a command in this round)
            self.serve_ctl(s)


def main():
    try:      # input latency: run before ordinary processes (the service sets this too)
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(50))
    except (AttributeError, OSError):
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--hz", type=int, default=0,
                    help="fixed SPI rate (tests); default: m65io's rate for the loaded bitstream")
    ap.add_argument("--ctl-port", type=int, default=4511)
    ap.add_argument("--mon-port", type=int, default=4510, help="m65io monitor pipe (for temps)")
    ap.add_argument("--stats", default="/run/m65io.stats")   # m65io writes it twice a second: RAM
    ap.add_argument("--amiga-dir", default=os.environ.get("M65_AMIGA_DIR", "/root/m65/amiga"),
                    help="the Amiga core's files: kick.rom, amiga.settings, ADFs")
    ap.add_argument("--amiga-menus", default=os.environ.get("M65_AMIGA_MENUS", "/root/m65/menus"),
                    help="directory of *.menu files (menu_gen.py); the one matching the FPGA's id is used")
    ap.add_argument("--amiga-state", default="/run/m65/amiga.state",
                    help="the mounted ADF across an m65d restart (RAM: /run)")
    ap.add_argument("--card", default=os.environ.get("M65_CARD", "/root/m65/card.img"),
                    help="card image read (never written) to take over kick.rom / settings / ADFs")
    ap.add_argument("--plug-host", default=os.environ.get("M65_PLUG_HOST", ""),
                    help="plugd (scripts/plugd.py) on the PC with the smart plug; '' = none")
    Daemon(ap.parse_args()).loop()


if __name__ == "__main__":
    main()
