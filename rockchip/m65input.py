#!/usr/bin/env python3
"""m65input.py -- USB keyboard + USB gamepad bridge for m65d (Rockchip side).

Reads Linux evdev devices (/dev/input/event*) directly (no python-evdev needed),
grabs them exclusively (so keystrokes don't also reach the Rockchip console),
and turns them into the MEGA65 keyboard matrix, joystick bits and the
RESTORE / CAPS LOCK lines that m65d writes to rk_bridge's INPUT register.
Devices are hot-plugged: /dev/input is rescanned every couple of seconds.

Keyboard: positional mapping like a C64/MEGA65 keyboard on a PC layout
(close to VICE's positional map).  Specials:
    Esc = RUN/STOP      PgUp = RESTORE     Home = CLR/HOME    Backspace/Del = INST/DEL
    Insert = INST       End = up-arrow     PgDn = pound       PrtSc = HELP
    Tab = TAB  Ctrl = CTRL  Alt = ALT  Win = MEGA  ScrollLock = NO SCROLL
    CapsLock = CAPS LOCK (toggles)     cursor keys (up/left are the MEGA65's dedicated keys, INPUT ctrl b4/b5)
    F1/F3/F5/F7/F9/F11 direct, F2/F4/F6/F8/F10/F12 = SHIFT + the odd key
    ` = left-arrow  - = +  = = -  [ = @  ] = *  ; = :  ' = ;  \\ = =   keypad digits/operators
Gamepad: first pad -> joystick port 2 (most C64 games), second pad -> port 1; a pad keeps its
    port while connected (unplugging pad 1 does not move pad 2).
    D-pad / hat / left stick = directions; A/B/X/Y, shoulders, triggers = fire;
    Start = SPACE, Select = RETURN, Mode/Home = RUN/STOP.
System keys (never passed to the core), Ctrl + Alt + ...:
    Del = reset the core     F1 = MEGA65     F2 = the slot 1 core (C64 or Amiga)     F12 = toggle
    F3 .. F8 = the JTAG cores marked @main in cores.conf, in file order (m65d; no such core: nothing)
    J = swap joystick ports 1 <-> 2 (pads and mouse)
    Insert = HDMI picture + keyboard: Linux (the Rockchip's own display, linux_fb) <-> MEGA65
    End = shut the Rockchip down safely; the MEGA65 screen says when it is safe to switch off
    K = the keyboard map (PC key -> MEGA65 key) on the HDMI output; any other key closes it
    X16 core only (X16_SYSTEM_KEYS): T = the next CPU speed step, Shift+C (Ctrl+Alt+Shift+C) = the other
    CPU (65C02 <-> 65C816) with a machine reset; elsewhere these keys go to the core as usual
Mouse: Commodore 1351 in proportional mode on port 2 (all mice summed): the SID POTX/POTY
    values carry the position mod 64 (bits 6..1), left button = fire, right button = up.
    MOUSE_SCALE divides PC mouse counts (modern mice report far more counts than a 1351).
    The POT values change at most MOUSE_RATE counts/s (burst MOUSE_BURST): a 1351 driver reads
    the position once per frame and takes a change of more than 31 counts as the other direction.
Amiga core (AExp, core id 3; InputHub.set_core): the keyboard is mapped for AExp's "Amiga"
    (positional) keyboard mode, so a US PC keyboard types what its caps say (AMIGA_KEYMAP:
    Win = Left Amiga, Menu/Right Win = Right Amiga, Alt = Left Alt, AltGr = Right Alt, PrtSc =
    Help, Backspace / Delete as on the Amiga, F1..F10 = Amiga F1..F10; no keypad codes: the keypad
    types digits); the mouse is an Amiga quadrature mouse on port 1 (bridge bytes 13..16 = X / Y
    position counters, buttons active low, port: see pots()), pads: first pad -> port 2.
Next-compatible core (core id 6): the mouse goes out as PS/2 movement groups (zxnkeys) that the core
    adds to the Kempston mouse's 8-bit X / Y counters (and the 4-bit wheel); counts 1:1, the change is
    limited to ZXN_MOUSE_RATE counts/s per axis (burst ZXN_MOUSE_BURST) so a program reading the
    counters once per frame never sees a wrap; scripted movement (the viewer) is only delayed, USB
    movement beyond ZXN_MOUSE_BACKLOG is dropped.  The wheel (REL_WHEEL) goes with it.
Devices are classified by capability, one node can be several (keyboard + touchpad combos);
events are dispatched by type.  Hot-plug: inotify on /dev/input (+ a 2 s rescan as fallback).
After an evdev buffer overrun (SYN_DROPPED) and at plug-in the state is re-read from the kernel.
"""
import m65x16                       # x16-k325t: the X16 core (core id 5)
import zxnkeys                      # next-k325t: the Next-compatible core (core id 6)
import ctypes
import errno
import fcntl
import glob
import math
import os
import struct
import time

EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3
REL_X, REL_Y, REL_WHEEL = 0x00, 0x01, 0x08
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 0x110, 0x111, 0x112
MOUSE_SCALE = 2.0                         # PC counts per 1351 count
MOUSE_RATE = 1100.0                       # 1351 counts/s per axis the POTs may move, and ...
MOUSE_BURST = 8.0                         # ... burst: <= 8 + 1100 * 20 ms = 30 counts per PAL frame
MOUSE_BACKLOG = 40.0                      # movement queued beyond the rate; more is dropped
# Amiga mouse (core 3): the FPGA chases 8-bit position counters (1 us per count); the Amiga reads
# the counters once per frame and takes a change of more than 127 as the other direction
AMIGA_MOUSE_RATE = 5000.0                 # counts/s per axis (100 per PAL frame)
AMIGA_MOUSE_BURST = 40.0
AMIGA_MOUSE_BACKLOG = 100.0
# the Next (core 6): Kempston 8-bit counters, read once per frame by its programs: <= 50 + 2500 * 20 ms
# = 100 counts change in any 20 ms (a reader at 50 or 60 Hz never sees more than 127)
ZXN_MOUSE_RATE = 2500.0
ZXN_MOUSE_BURST = 50.0
ZXN_MOUSE_BACKLOG = 200.0                 # USB movement queued beyond the rate; more is dropped
ZXN_MOUSE_WINDOW = 0.02                   # s: zxn_mouse_stats() reports the largest change in one window
SYN_REPORT, SYN_DROPPED = 0, 3
EVENT_FMT = "llHHi"                      # struct input_event (timeval + type/code/value)
EVENT_SIZE = struct.calcsize(EVENT_FMT)
EVIOCGRAB = 0x40044590
EVIOCSCLOCKID = 0x400445a0              # event timestamps in CLOCK_MONOTONIC (= time.monotonic())
CLOCK_MONOTONIC = 1
ABS_X, ABS_Y, ABS_HAT0X, ABS_HAT0Y = 0x00, 0x01, 0x10, 0x11


def EVIOCGABS(axis):
    return 0x80184540 + axis              # _IOR('E', 0x40 + axis, struct input_absinfo)


EVIOCGKEY_96 = 0x80604518                 # _IOR('E', 0x18, 96 bytes): keys currently down (KEY_MAX 0x2ff)
IN_ATTRIB, IN_CREATE, IN_DELETE = 0x4, 0x100, 0x200
_libc = ctypes.CDLL(None, use_errno=True)


def inotify_dev_input():
    """non-blocking inotify fd watching /dev/input, or None"""
    try:
        fd = _libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            return None
        if _libc.inotify_add_watch(fd, b"/dev/input", IN_CREATE | IN_ATTRIB | IN_DELETE) < 0:
            os.close(fd)
            return None
        return fd
    except (AttributeError, OSError):
        return None


def keys_down(fd):
    """set of key/button codes the kernel reports as currently down"""
    try:
        return _bitmap_bytes(fcntl.ioctl(fd, EVIOCGKEY_96, b"\0" * 96))
    except OSError:
        return set()


def abs_value(fd, axis):
    try:
        return struct.unpack("6i", fcntl.ioctl(fd, EVIOCGABS(axis), b"\0" * 24))[0]
    except OSError:
        return None


def _bitmap_bytes(buf):
    return {i * 8 + b for i, v in enumerate(buf) for b in range(8) if v >> b & 1}


def poll_ms(event_path):
    """effective USB polling interval (ms) of an evdev node's device, or None.  xHCI schedules a
    low/full-speed interrupt endpoint at the descriptor's interval rounded down to a power of 2
    (usbhid's kbpoll/mousepoll/jspoll are ignored by xHCI)"""
    try:
        d = os.path.realpath("/sys/class/input/%s/device" % os.path.basename(event_path))
        for _ in range(4):                # input -> (HID device ->) USB interface with ep_8x
            if glob.glob(os.path.join(d, "ep_8*")):
                break
            d = os.path.dirname(d)
        else:
            return None
        speed = open(os.path.join(d, "..", "speed")).read().strip()
        for e in sorted(glob.glob(os.path.join(d, "ep_8*"))):
            if open(os.path.join(e, "type")).read().strip() != "Interrupt":
                continue
            t = open(os.path.join(e, "interval")).read().strip()
            ms = float(t[:-2]) if t.endswith("ms") else float(t[:-2]) / 1000.0
            if speed in ("1.5", "12") and ms >= 1:
                p = 1
                while p * 2 <= ms:
                    p *= 2
                ms = p
            return ms
    except (OSError, ValueError):
        pass
    return None


# Linux keycode -> MEGA65 matrix key names (combos for keys that need SHIFT)
S = "LSHIFT"
KEYMAP = {
    1: ["RUNSTOP"], 59: ["F1"], 60: [S, "F1"], 61: ["F3"], 62: [S, "F3"], 63: ["F5"], 64: [S, "F5"],
    65: ["F7"], 66: [S, "F7"], 67: ["F9"], 68: [S, "F9"], 87: ["F11"], 88: [S, "F11"],
    183: ["F13"], 184: [S, "F13"],                                   # F13/F14 if present
    41: ["LEFTARROW"], 12: ["+"], 13: ["-"], 14: ["INST"], 111: ["INST"], 110: [S, "INST"],
    15: ["TAB"], 26: ["@"], 27: ["*"], 43: ["="], 28: ["RETURN"], 96: ["RETURN"],
    39: [":"], 40: [";"], 51: [","], 52: ["."], 53: ["/"], 57: ["SPACE"],
    42: ["LSHIFT"], 54: ["RSHIFT"], 29: ["CTRL"], 97: ["CTRL"], 56: ["ALT"], 100: ["ALT"],
    125: ["MEGA"], 126: ["MEGA"], 70: ["NOSCRL"], 99: ["HELP"],
    102: ["HOME"], 107: ["UPARROW"], 109: ["POUND"],
    108: ["DOWN"], 106: ["RIGHT"],
    # cursor up / left: the dedicated keys (ctrl_bits), on the MEGA65 core also RIGHT SHIFT +
    # DOWN / RIGHT in the matrix -- its hardware ASCII decoder uses the former, games scanning the
    # CIA matrix the latter.  The C64 core makes RIGHT SHIFT + cursor from the dedicated key itself;
    # there the matrix copy is left out (InputHub.matrix_cursor), else its on-screen menu, which
    # reads the dedicated key as up and the plain CRSR key as down, saw up and then down.
    103: ["RSHIFT", "DOWN"], 105: ["RSHIFT", "RIGHT"],
    55: ["*"], 74: ["-"], 78: ["+"], 98: ["/"], 83: ["."],
    82: ["0"], 79: ["1"], 80: ["2"], 81: ["3"], 75: ["4"], 76: ["5"], 77: ["6"],
    71: ["7"], 72: ["8"], 73: ["9"],
}
for i, ch in enumerate("1234567890"):
    KEYMAP[2 + i] = [ch]
for code, ch in zip([16, 17, 18, 19, 20, 21, 22, 23, 24, 25], "QWERTYUIOP"):
    KEYMAP[code] = [ch]
for code, ch in zip([30, 31, 32, 33, 34, 35, 36, 37, 38], "ASDFGHJKL"):
    KEYMAP[code] = [ch]
for code, ch in zip([44, 45, 46, 47, 48, 49, 50], "ZXCVBNM"):
    KEYMAP[code] = [ch]

# Amiga core (AExp) in its "Amiga" keyboard mode (OSM: Keyboard > Amiga): every MEGA65 key sends
# the Amiga key in its position (AExp doc/keyboard.md).  This map sends, for each PC key, the
# MEGA65 key whose Amiga key sits where the PC key sits (US layouts), so the PC caps are right.
# Lines, not matrix keys (see InputHub.ctrl_bits): F3 = MEGA65 CAPS LOCK (= Amiga F3 in that
# mode), AltGr = RESTORE (= Right Alt).  CapsLock / PgUp / PgDn / Home / End / Insert: nothing
# (the MEGA65 keyboard has no key for Amiga Caps Lock in that mode).
AMIGA_KEYMAP = {code: names for code, names in KEYMAP.items()
                if names and names[0] in "1234567890QWERTYUIOPASDFGHJKLZXCVBNM" + ",./" or
                code in (15, 28, 96, 57, 42, 54, 29, 97, 103, 105, 108, 106)}
AMIGA_KEYMAP.update({
    1: ["RUNSTOP"],                                         # Esc
    59: ["ESC"], 60: ["ALT"], 61: [], 62: ["NOSCRL"],       # F1 F2 (F3 = CAPS line) F4
    63: ["F1"], 64: ["F3"], 65: ["F5"], 66: ["F7"], 67: ["F9"], 68: ["F11"],   # F5..F10
    41: ["LEFTARROW"], 12: ["+"], 13: ["-"], 26: ["@"], 27: ["*"], 43: ["POUND"],  # ` - = [ ] \
    39: [":"], 40: [";"],                                   # ; '
    14: ["HOME"], 111: ["INST"],                            # Backspace, Delete
    56: ["F13"], 100: [],                                   # Left Alt; AltGr = RESTORE line
    125: ["MEGA"], 126: ["="], 127: ["="],                  # Left Amiga, Right Amiga (Win / Menu)
    99: ["HELP"],                                           # PrtSc = Help
    55: [S, "8"], 74: ["+"], 78: [S, "-"], 98: ["/"], 83: ["."],   # keypad * - + / .
})
# Amiga core in its default "MEGA65" keyboard mode (OSM: Keyboard > MEGA65, AExp doc/keyboard.md: "the
# cap is law": a key types its MEGA65 legend, Shift its upper legend, MEGA its front legend).  For each
# PC key (US layout): (combo without Shift, combo with Shift or None).  None = the PC Shift goes
# through with the unshifted combo (letters, ! # $ % , . /); a combo given for Shift replaces the
# PC Shift (it carries LSHIFT itself where the MEGA65 legend needs it).  Lines: Caps Lock = the
# MEGA65 CAPS LOCK (Amiga Caps Lock), Right Win / Menu = RESTORE (Right Amiga).  F1..F10 as on the
# MEGA65 (Shift + F1/F3/F5/F7/F9 = F2..F10).  Home / End / PgUp / PgDn / Insert: nothing.
AMIGA_M65_KEYMAP = {code: (names, None) for code, names in KEYMAP.items()
                    if names and names[0] in "1234567890QWERTYUIOPASDFGHJKLZXCVBNM" + ",./" or
                    code in (15, 28, 96, 57, 42, 54, 29, 97, 103, 105, 108, 106, 59, 60, 61, 62, 63, 64,
                             65, 66, 67, 68, 87, 82, 79, 80, 81, 75, 76, 77, 71, 72, 73)}
AMIGA_M65_KEYMAP.update({
    1: (["ESC"], None), 14: (["INST"], None), 111: (["HOME"], None),   # Esc, Backspace, Delete
    56: (["ALT"], None), 100: (["NOSCRL"], None),                     # Left Alt, AltGr = Right Alt
    125: (["MEGA"], None), 99: (["HELP"], None),                      # Left Win = Left Amiga, PrtSc
    3: (["2"], ["@"]), 7: (["6"], ["UPARROW"]), 8: (["7"], [S, "6"]),   # 2 @  6 ^  7 &
    9: (["8"], ["*"]), 10: (["9"], [S, "8"]), 11: (["0"], [S, "9"]),    # 8 *  9 (  0 )
    12: (["-"], ["LEFTARROW"]), 13: (["="], ["+"]),                   # - _  = +
    26: ([S, ":"], ["MEGA", ":"]), 27: ([S, ";"], ["MEGA", ";"]),     # [ {  ] }
    39: ([";"], [":"]), 40: ([S, "7"], [S, "2"]),                     # ; :  ' "
    41: ([S, "LEFTARROW"], ["MEGA", ","]), 43: (["POUND"], [S, "POUND"]),   # ` ~  \ |
    55: (["*"], None), 74: (["-"], None), 78: (["+"], None), 98: (["/"], None), 83: (["."], None),
})
AMIGA_M65_RIGHT_AMIGA = (126, 127)       # Right Win / Menu -> RESTORE line
# character -> (PC keycode, Shift) on a US layout: m65d's "type" on the Amiga core goes through the
# key map of the core's keyboard mode, like a USB keyboard
US_CHARS = {c: (2 + i, False) for i, c in enumerate("1234567890")}
US_CHARS.update({c: (2 + i, True) for i, c in enumerate("!@#$%^&*()")})
for _row, _first in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)):
    for _i, _c in enumerate(_row):
        US_CHARS[_c], US_CHARS[_c.upper()] = (_first + _i, False), (_first + _i, True)
for _c, _k, _s in (("-", 12, 0), ("_", 12, 1), ("=", 13, 0), ("+", 13, 1), ("[", 26, 0), ("{", 26, 1),
                   ("]", 27, 0), ("}", 27, 1), (";", 39, 0), (":", 39, 1), ("'", 40, 0), ('"', 40, 1),
                   ("`", 41, 0), ("~", 41, 1), ("\\", 43, 0), ("|", 43, 1), (",", 51, 0), ("<", 51, 1),
                   (".", 52, 0), (">", 52, 1), ("/", 53, 0), ("?", 53, 1), (" ", 57, 0), ("\n", 28, 0),
                   ("\t", 15, 0)):
    US_CHARS[_c] = (_k, bool(_s))


def amiga_combo(mode, code, shifted):
    """matrix key names for PC key code (+ Shift) on the Amiga core in keyboard mode "amiga" /
    "mega65" (what m65input sends for that key)"""
    if mode == "mega65":
        e = AMIGA_M65_KEYMAP.get(code)
        if not e:
            return []
        return e[1] if shifted and e[1] is not None else ([S] if shifted else []) + e[0]
    names = AMIGA_KEYMAP.get(code, [])
    return ([S] if shifted and names else []) + names
KEY_CAPSLOCK, KEY_PAGEUP = 58, 104       # handled as lines, not matrix keys
MOD_NAMES = {"LSHIFT", "RSHIFT", "CTRL", "MEGA", "ALT"}
CURSOR_UP_LEFT = (103, 105)              # also sent as dedicated keys (ctrl_bits)
# A PC key mapped to modifier + key (cursor up = SHIFT + CRSR DOWN, Insert, F2, ...) shows only
# the modifier for this long first: both in one update can reach the core's scanner as
# "key without SHIFT" for one scan, and the KERNAL decodes a key only when it changes (so
# cursor up came out as cursor down).
MOD_LEAD = 0.04
# ... and the whole combination then stays in the matrix at least this long, even for a quick
# tap (the KERNAL scans every 16-20 ms; a 60 ms tap left ~20 ms of SHIFT+key)
MOD_HOLD = 0.10
CTRL_KEYS, ALT_KEYS = {29, 97}, {56, 100}
SYSTEM_KEYS = {111: "reset", 59: "core mega65", 60: "core slot1", 88: "core toggle",  # Del F1 F2 F12
               36: "joyswap", 107: "poweroff",                                     # J (local), End
               110: "view toggle",                                                  # Insert
               37: "kbdmap",                                                        # K: key map on HDMI
               # F3 .. F8: the n-th JTAG core marked @main in cores.conf (m65d resolves it at the press)
               61: "jtagmain 1", 62: "jtagmain 2", 63: "jtagmain 3", 64: "jtagmain 4", 65: "jtagmain 5",
               66: "jtagmain 6"}
# (The view hotkey is not an F key: with the keyboard released to Linux, Ctrl+Alt+Fn also
#  switches the Linux console's virtual terminals.)
# With the keyboard released to Linux only these stay MEGA65 hotkeys (Linux sees every key too:
# m65d voids Ctrl+Alt+Insert in the console keymap; Ctrl+Alt+End means nothing there)
LINUX_FOCUS_KEYS = {110, 107}                                                       # Insert, End
# System keys of the X16 core only (m65d `x16 ...`): code -> (action, Shift needed too).  On the other cores
# these keys are ordinary keys.  Ctrl+Alt+C without Shift stays an X16 key: the CPU change resets the machine.
X16_SYSTEM_KEYS = {20: ("x16 speed next", False),                                   # T
                   46: ("x16 cpu toggle reset", True)}                              # Shift+C
SHIFT_KEYS = {42, 54}
# the modifiers the X16 sees released when a hotkey fires (they went to it as pressed) and that stay
# muted until physically released, so the program sees no Ctrl / Alt / Shift / Win held from a hotkey
X16_MUTE_KEYS = CTRL_KEYS | ALT_KEYS | SHIFT_KEYS | {125, 126}
# The keyboard map on the HDMI output (m65d kbdmap, Ctrl+Alt+K; m65kbdmap.py draws it through the
# Linux picture): the keyboard stays with the core.  The next key that is not a modifier closes the
# map and is not sent (nor its autorepeat and release); modifiers go to the core as usual, and the
# Ctrl+Alt hotkeys work (m65d closes the map first).
KBDMAP_ANY_KEY = True
KBDMAP_KEEP = CTRL_KEYS | ALT_KEYS | {42, 54, 125, 126}                             # modifiers


# Gamepad buttons
BTN_FIRE = set(range(0x120, 0x12c)) | {0x130, 0x131, 0x132, 0x133, 0x134, 0x135,
                                       0x136, 0x137, 0x138, 0x139}  # joystick + A B C X Y Z TL TR TL2 TR2
BTN_SELECT, BTN_START, BTN_MODE = 0x13a, 0x13b, 0x13c
BTN_DPAD = {0x220: 0, 0x221: 1, 0x222: 2, 0x223: 3}                  # up down left right -> joy bit
PAD_KEYS = {BTN_START: ["SPACE"], BTN_SELECT: ["RETURN"], BTN_MODE: ["RUNSTOP"]}
# Generic USB pads that call themselves a "joystick" (e.g. DragonRise 0079:0006 "PC TWIN SHOCK")
# report buttons 1..12 as BTN_TRIGGER..BTN_BASE6; their usual layout (SDL gamecontrollerdb) has
# button 9 = Select, 10 = Start.  Applied only to such twin-stick pads (12 buttons, Z/RZ axes),
# so the base buttons of a real joystick stay fire buttons.
JOY_SELECT, JOY_START = 0x128, 0x129
ABS_Z, ABS_RZ = 0x02, 0x05


def _bitmap(hexwords):
    """'/proc/bus/input/devices' bitmap ("B: KEY=...") -> set of bit numbers."""
    bits, words = set(), hexwords.split()
    for i, w in enumerate(reversed(words)):
        v = int(w, 16)
        for b in range(64):
            if v >> b & 1:
                bits.add(i * 64 + b)
    return bits


# X16 core (core id 5): USB pads -> SNES pads (12 buttons; m65x16.SNES_* bit numbers).  Positional,
# as an SNES pad: bottom face button = B, right = A, top = X, left = Y.  Linux gamepads report the
# face buttons by position (BTN_SOUTH 0x130, EAST 0x131, NORTH 0x133, WEST 0x134); shoulders TL/TR
# (0x136/0x137) and TL2/TR2 (0x138/0x139) = L / R.  Generic "joystick" pads (buttons 0x120..): the
# twin-stick layout (Pad.remap set: 1 = top, 2 = right, 3 = bottom, 4 = left, 5..8 shoulders), else a
# plain joystick: trigger 0x120 = B, 0x121 = A, 0x122 = Y, 0x123 = X, 0x124 = L, 0x125 = R.
SNES_GAMEPAD = {0x130: 0, 0x134: 1, 0x131: 8, 0x133: 9, 0x136: 10, 0x138: 10, 0x137: 11, 0x139: 11,
                0x132: 8, 0x135: 9}
SNES_TWIN = {0x120: 9, 0x121: 8, 0x122: 0, 0x123: 1, 0x124: 10, 0x126: 10, 0x125: 11, 0x127: 11}
SNES_STICK = {0x120: 0, 0x121: 8, 0x122: 1, 0x123: 9, 0x124: 10, 0x125: 11}
_pad_seq = [0]


class Pad:
    def __init__(self, fd, port, keys=(), absb=()):
        self.fd = fd
        self.port = port                  # 1 or 2, kept while connected
        _pad_seq[0] += 1
        self.seq = _pad_seq[0]            # arrival order (X16: pad 1 = the first USB pad)
        self.remap = {}                   # button code -> PAD_KEYS code
        if set(range(0x120, 0x12c)) <= set(keys) and not {BTN_SELECT, BTN_START} & set(keys) \
                and {ABS_Z, ABS_RZ} <= set(absb):
            self.remap = {JOY_SELECT: BTN_SELECT, JOY_START: BTN_START}
        self.hat = [0, 0]
        self.stick = [0, 0]
        self.dpad = 0
        self.fire = set()
        self.keys = set()
        self.ranges = {}
        for ax in (ABS_X, ABS_Y):
            try:
                buf = fcntl.ioctl(fd, EVIOCGABS(ax), b"\0" * 24)
                _, mn, mx, _, _, _ = struct.unpack("6i", buf)
                if mx > mn:
                    self.ranges[ax] = (mn, mx)
            except OSError:
                pass

    def key(self, code, down):
        code = self.remap.get(code, code)
        if code in BTN_DPAD:
            bit = 1 << BTN_DPAD[code]
            self.dpad = (self.dpad | bit) if down else (self.dpad & ~bit)
        elif code in PAD_KEYS:
            (self.keys.add if down else self.keys.discard)(code)
        elif code in BTN_FIRE:
            (self.fire.add if down else self.fire.discard)(code)

    def axis(self, code, val):
        if code in (ABS_HAT0X, ABS_HAT0Y):
            self.hat[code - ABS_HAT0X] = (val > 0) - (val < 0)
        elif code in self.ranges:
            mn, mx = self.ranges[code]
            mid, dead = (mn + mx) / 2.0, (mx - mn) * 0.3       # 30 % from centre
            self.stick[code] = (val > mid + dead) - (val < mid - dead)

    def resync(self):
        down = keys_down(self.fd)
        self.dpad, self.fire, self.keys = 0, set(), set()
        for c in down:
            self.key(c, True)
        for ax in (ABS_HAT0X, ABS_HAT0Y, ABS_X, ABS_Y):
            v = abs_value(self.fd, ax)
            if v is not None:
                self.axis(ax, v)

    def snes(self):
        """X16 core: the 12 SNES buttons (bit 0 B, 1 Y, 2 Select, 3 Start, 4 Up, 5 Down, 6 Left,
        7 Right, 8 A, 9 X, 10 L, 11 R; 1 = pressed)"""
        table = SNES_TWIN if self.remap else SNES_STICK
        w = 0
        for c in self.fire:
            b = SNES_GAMEPAD.get(c, table.get(c))
            if b is not None:
                w |= 1 << b
        if BTN_SELECT in self.keys:
            w |= 1 << 2
        if BTN_START in self.keys:
            w |= 1 << 3
        j = self.joy()
        for i, b in enumerate((4, 5, 6, 7)):      # joy bits up down left right
            if j >> i & 1:
                w |= 1 << b
        return w

    def joy(self):
        up = self.hat[1] < 0 or self.stick[1] < 0 or self.dpad & 1
        down = self.hat[1] > 0 or self.stick[1] > 0 or self.dpad & 2
        left = self.hat[0] < 0 or self.stick[0] < 0 or self.dpad & 4
        right = self.hat[0] > 0 or self.stick[0] > 0 or self.dpad & 8
        return (bool(up) | bool(down) << 1 | bool(left) << 2 | bool(right) << 3
                | bool(self.fire) << 4)


class Dev:
    def __init__(self, fd, path, roles, name, poll):
        self.fd, self.path, self.roles, self.name, self.poll = fd, path, roles, name, poll
        self.keys = set()                 # keyboard keys down on this device
        self.buttons = set()              # mouse buttons down on this device
        self.pad = None
        self.skip = False                 # after SYN_DROPPED: ignore events until SYN_REPORT


class Axis:
    """1351 position on one axis, rate-limited (token bucket) so that a driver reading once per
    frame never sees more than ~30 counts of change"""
    def __init__(self):
        self.target = 0.0                 # where the mouse is
        self.out = 0.0                    # what the POTs show
        self.rate, self.burst, self.backlog = MOUSE_RATE, MOUSE_BURST, MOUSE_BACKLOG
        self.tokens = self.burst

    def add(self, d, cap=True):
        self.target += d
        if cap:                           # too fast for a 1351: drop the excess
            self.target = max(self.out - self.backlog, min(self.out + self.backlog, self.target))

    def tick(self, dt):
        self.tokens = min(self.burst, self.tokens + self.rate * dt)
        d = self.target - self.out
        step = max(-self.tokens, min(self.tokens, d))
        self.out += step
        self.tokens -= abs(step)
        return abs(self.target - self.out) > 0.5        # backlog left


class InputHub:
    def __init__(self, keypos, log=print):
        self.keypos = keypos               # MEGA65 key name -> (column, row)
        self.log = log
        self.devs = {}                      # fd -> Dev
        self.paths = {}                     # path -> fd
        self.kbd_keys = set()              # pressed linux keycodes (all keyboards)
        self.ax, self.ay = Axis(), Axis()   # 1351 position (all mice summed)
        self.mouse_t = time.monotonic()
        self.mouse_backlog = False
        self.script_buttons = 0             # scripted mouse buttons (m65d 'mouse' command)
        self.caps = False
        self.restore = False
        self.joy_swap = False
        self.matrix_cursor = True           # cursor up/left also as RSHIFT + cursor in the matrix
        self.amiga = False                  # Amiga core: AMIGA_KEYMAP, quadrature mouse (set_core)
        self.amiga_kbd = "amiga"            # its keyboard mode (m65d from the shell): "amiga" =
                                            # positional (AMIGA_KEYMAP), "mega65" = AMIGA_M65_KEYMAP
        self.latched = {}                   # keycode -> (names, drops the PC Shift), MEGA65 mode
        self.qmouse = False                 # Amiga-style mouse (counters, port 1): Amiga, VIXEN-32
        self.actions = []                   # system-key actions for m65d (reset / core switch)
        self.linux_focus = False            # keyboards released to Linux (view linux)
        self.kbdmap = False                 # m65d: the keyboard map is on the HDMI output
        self.swallow = set()                # the key that closed the map (until released)
        self.lead = {}                      # keycode -> press time (modifier-first combos)
        self.keylog = []                    # last key events (m65ctl keylog)
        self.held = {}                      # keycode -> release time (released early, held)
        self.sys_held = set()               # system keys swallowed while held
        self.x16_mute = set()               # X16 core: modifiers released to it by a hotkey, muted until up
        self.mod_block = False              # a Ctrl+Alt hotkey fired: CTRL / ALT stay out of the
                                            # matrix until both are physically released, so
                                            # Ctrl+Alt+Del is a plain reset (no ALT = utility menu,
                                            # no CTRL = boot hold in the MEGA65's HYPPO)
        self.pending = None                 # (timestamp, kind) of the oldest event not yet sent
        self.watch = inotify_dev_input()
        self.next_scan = 0.0                # periodic fallback rescan
        self.rescan_at = []                 # quick rescans after an inotify event
        self.dropped = 0                    # SYN_DROPPED seen
        self.proc_text = None               # last /proc/bus/input/devices parsed
        self.proc_paths = set()

    # ---- discovery
    @property
    def pads(self):
        return [d.pad for d in self.devs.values() if d.pad]

    @property
    def mice(self):
        return [d for d in self.devs.values() if "mouse" in d.roles]

    def scan(self):
        try:
            text = open("/proc/bus/input/devices").read()
        except OSError:
            return
        if text == self.proc_text and set(self.paths) >= self.proc_paths:
            return                        # nothing new (parsing costs ~2 ms, reading 0.2 ms)
        self.proc_text = text
        info = {}
        blocks = text.split("\n\n")
        for b in blocks:
            name, ev, keys, absb, rel, handler = "", set(), set(), set(), set(), None
            for line in b.splitlines():
                if line.startswith("N: Name="):
                    name = line[8:].strip().strip('"')
                elif line.startswith("H: Handlers="):
                    for h in line[12:].split():
                        if h.startswith("event"):
                            handler = "/dev/input/" + h
                elif line.startswith("B: EV="):
                    ev = _bitmap(line[6:])
                elif line.startswith("B: KEY="):
                    keys = _bitmap(line[7:])
                elif line.startswith("B: ABS="):
                    absb = _bitmap(line[7:])
                elif line.startswith("B: REL="):
                    rel = _bitmap(line[7:])
            if not handler:
                continue
            roles = set()
            if {REL_X, REL_Y} <= rel and BTN_LEFT in keys:
                roles.add("mouse")
            if keys & {0x130, 0x120} or (absb & {ABS_X, ABS_HAT0X} and keys & BTN_FIRE):
                roles.add("pad")
            if EV_KEY in ev and {30, 57, 28} <= keys:     # has A, SPACE, ENTER
                roles.add("kbd")
            if roles:
                info[handler] = (roles, name, keys, absb)
        self.proc_paths = set(info)       # retried until all are open (node may lag the list)
        for path, (roles, name, keys, absb) in info.items():
            if path in self.paths:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            try:
                if not self.linux_focus:
                    fcntl.ioctl(fd, EVIOCGRAB, 1)
            except OSError:
                pass
            try:
                fcntl.ioctl(fd, EVIOCSCLOCKID, struct.pack("i", CLOCK_MONOTONIC))
            except OSError:
                pass
            try:
                self._add(fd, path, roles, name, keys, absb)
            except Exception as e:        # one odd device must not stop the others
                self.paths.pop(path, None)
                self.devs.pop(fd, None)
                os.close(fd)
                self.log("m65input: ! %s (%s) not used: %r" % (path, name, e))

    def _add(self, fd, path, roles, name, keys, absb):
        dev = Dev(fd, path, roles, name, poll_ms(path))
        if "pad" in roles:
            used = {p.port for p in self.pads}
            dev.pad = Pad(fd, 2 if 2 not in used else 1 if 1 not in used else 2, keys, absb)
        self.devs[fd] = dev
        self.paths[path] = fd
        self._resync(dev)
        self.log("m65input: + %s %s (%s)%s%s%s" % (
            "+".join(sorted(roles)), path, name,
            " poll %gms" % dev.poll if dev.poll else "",
            " -> port %d" % dev.pad.port if dev.pad else "",
            " (buttons 9/10 = Select/Start)" if dev.pad and dev.pad.remap else ""))

    def _drop(self, fd):
        dev = self.devs.pop(fd)
        self.paths.pop(dev.path, None)
        os.close(fd)
        self._merge_keys()
        self.log("m65input: - %s %s (%s)" % ("+".join(sorted(dev.roles)), dev.path, dev.name))

    def _merge_keys(self):
        self.kbd_keys = set().union(*(d.keys for d in self.devs.values()))

    def _resync(self, dev):
        """read the device's current state from the kernel (plug-in, after SYN_DROPPED)"""
        down = keys_down(dev.fd)
        if "kbd" in dev.roles:
            dev.keys = {c for c in down if c < 0x100 and c not in (KEY_CAPSLOCK, KEY_PAGEUP)
                        and c not in SYSTEM_KEYS}
            self._merge_keys()
        if "mouse" in dev.roles:
            dev.buttons = {c for c in down if 0x110 <= c < 0x118}
        if dev.pad:
            dev.pad.resync()

    def fds(self):
        return list(self.devs) + ([self.watch] if self.watch is not None else [])

    def describe(self):
        for d in self.devs.values():
            if d.poll is None:            # sysfs may lag the event node at plug-in: look again
                d.poll = poll_ms(d.path)
        return " ".join("%s:%s%s%s" % ("+".join(sorted(d.roles)), d.name.replace(" ", "_"),
                                       "@%gms" % d.poll if d.poll else "",
                                       "@port%d" % d.pad.port if d.pad else "")
                        for d in self.devs.values()) or "none"

    def maintain(self, now):
        """hot-plug rescans + mouse rate limiting; returns (state changed, max seconds to sleep)"""
        changed = False
        if now >= self.next_scan or (self.rescan_at and now >= self.rescan_at[0]):
            n = len(self.devs)
            self.scan()
            changed = len(self.devs) != n
            self.next_scan = now + 2.0
            self.rescan_at = [t for t in self.rescan_at if t > now]
        before = (int(self.ax.out), int(self.ay.out))
        dt, self.mouse_t = now - self.mouse_t, now
        bx, by = self.ax.tick(dt), self.ay.tick(dt)
        self.mouse_backlog = bx or by
        if (int(self.ax.out), int(self.ay.out)) != before:
            changed = True
        if getattr(self, "zxn", False):                 # the Next's own rate limit (take_zxn_mouse)
            zb = (math.floor(self.zx.out), math.floor(self.zy.out))
            if self.zx.tick(dt) | self.zy.tick(dt):
                self.mouse_backlog = True
            if (math.floor(self.zx.out), math.floor(self.zy.out)) != zb:
                changed = True
        wait = 2.0
        if self.mouse_backlog:
            wait = 0.002
        if self.rescan_at:
            wait = min(wait, max(0.0, self.rescan_at[0] - now))
        return changed, wait

    # ---- events
    def handle(self, fd):
        """read pending events from fd; True if the MEGA65-visible state may have changed"""
        if fd == self.watch:
            try:
                os.read(fd, 4096)
            except OSError:
                pass
            now = time.monotonic()            # node permissions / handler lines settle: retry
            self.rescan_at = sorted(set(self.rescan_at) | {now + 0.02, now + 0.25, now + 1.0})
            return False
        try:
            data = os.read(fd, EVENT_SIZE * 64)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return False
            self._drop(fd)
            return True
        if not data:
            self._drop(fd)
            return True
        dev = self.devs[fd]
        pad = dev.pad
        is_kbd, is_mouse = "kbd" in dev.roles, "mouse" in dev.roles
        kchanged = False
        for i in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
            sec, usec, typ, code, val = struct.unpack_from(EVENT_FMT, data, i)
            if typ == EV_SYN:
                if code == SYN_DROPPED:
                    dev.skip = True
                    self.dropped += 1
                elif code == SYN_REPORT and dev.skip:
                    dev.skip = False
                    self._resync(dev)
                    kchanged = True
                continue
            if dev.skip:
                continue
            if self.pending is None:
                self.pending = (sec + usec * 1e-6, "mouse" if typ == EV_REL else
                                "pad" if (pad and (typ == EV_ABS or code >= 0x120)) else
                                "kbd" if code < 0x100 else "mouse")
            if is_mouse and self.linux_focus and (typ == EV_REL or 0x110 <= code < 0x118):
                pass                                         # the mouse belongs to Linux now
            elif typ == EV_REL and is_mouse and getattr(self, "zxn", False):
                if code == REL_X:                            # Next: rate-limited counts (up > 0)
                    self.zx.add(val)
                elif code == REL_Y:
                    self.zy.add(-val)
                elif code == REL_WHEEL:
                    self.zxn_dz += val                       # > 0 = away from the user
            elif typ == EV_REL and is_mouse and getattr(self, "ps2mouse", False):
                if code == REL_X:                            # X16 / Next: PS/2 counts, as sent
                    self.x16_dx += val
                elif code == REL_Y:
                    self.x16_dy -= val                       # PS/2: up = positive
            elif typ == EV_REL and is_mouse:
                if code == REL_X:
                    self.ax.add(val / MOUSE_SCALE)
                elif code == REL_Y:
                    self.ay.add(-val / MOUSE_SCALE)          # 1351: moving up counts up
            elif typ == EV_ABS and pad:
                pad.axis(code, val)
            elif typ == EV_KEY:
                if is_mouse and 0x110 <= code < 0x118:
                    (dev.buttons.add if val else dev.buttons.discard)(code)
                elif pad and code >= 0x120:
                    pad.key(code, val != 0)
                elif is_kbd and code < 0x100:
                    self._kbd_key(dev, code, val)
                    kchanged = True
        if kchanged:
            self._merge_keys()
        return True

    def _sys_action(self, code):
        """the action of a system key: SYSTEM_KEYS, on the X16 core also X16_SYSTEM_KEYS (None: not one)"""
        if code in SYSTEM_KEYS:
            return SYSTEM_KEYS[code]
        x = X16_SYSTEM_KEYS.get(code) if getattr(self, "x16", False) else None
        if x and (not x[1] or self.kbd_keys & SHIFT_KEYS):
            return x[0]
        return None

    def _sys_combo(self, code, val):
        """a system key with Ctrl+Alt held (press), or the release of one that was taken"""
        if val == 0 or code in self.sys_held:   # (an autorepeat of a taken key stays taken too)
            return code in self.sys_held
        return bool(self.kbd_keys & CTRL_KEYS and self.kbd_keys & ALT_KEYS) and self._sys_action(code) is not None

    def _kbd_key(self, dev, code, val):
        self.keylog = (self.keylog + ["%d:%d" % (code, val)])[-20:]
        if self.linux_focus and not (code in LINUX_FOCUS_KEYS and self._sys_combo(code, val)):
            # Linux has the keyboard (released): nothing reaches the MEGA65 (no RESTORE from
            # Page Up, no CAPS LOCK); only the modifiers are watched for the hotkeys
            if code in CTRL_KEYS or code in ALT_KEYS:
                (dev.keys.add if val else dev.keys.discard)(code)
        elif code in self.swallow:              # the key that closed the keyboard map: not sent
            if val == 0:
                self.swallow.discard(code)
        elif self.kbdmap and KBDMAP_ANY_KEY and val == 1 and code not in KBDMAP_KEEP \
                and not self._sys_combo(code, val):
            self.actions.append("kbdmap off")
            self.swallow.add(code)
        elif getattr(self, "zxn", False) and not self._sys_combo(code, val):
            # Next-compatible core (id 6): every key as PS/2 set-2 bytes into the core's own PS/2
            # decoder; autorepeat (2) repeats the make code like a PS/2 keyboard's typematic
            self.zxn_q.append((code, val != 0))
            (dev.keys.add if val else dev.keys.discard)(code)
        elif getattr(self, "x16", False) and code in self.x16_mute:
            # a modifier released to the X16 when a hotkey fired: muted until it is physically released
            if val == 0:
                self.x16_mute.discard(code)
            (dev.keys.add if val else dev.keys.discard)(code)
        elif getattr(self, "x16", False) and not self._sys_combo(code, val):
            # X16 core: every key (Caps Lock and Page Up included) as an IBM key number, as the
            # X16's SMC sends them; autorepeat (2) repeats the press like a PS/2 keyboard
            k = m65x16.ibm_key(code, val != 0)
            if k is not None:
                self.x16_q.append(k)
            (dev.keys.add if val else dev.keys.discard)(code)
        elif code == KEY_CAPSLOCK:
            if val == 1 and (not self.amiga or self.amiga_kbd == "mega65"):
                self.caps = not self.caps       # latching key, like the real one
        elif code == KEY_PAGEUP:
            self.restore = val != 0 and not self.amiga
        elif self._sys_combo(code, val):
            if val == 1:
                self.mod_block = True
                act = self._sys_action(code)
                if act == "joyswap":
                    self.swap_ports()
                else:
                    self.actions.append(act)
                self.sys_held.add(code)
                if getattr(self, "x16", False):
                    # the X16 got the held modifiers as pressed: release them there now, mute the rest
                    for k in sorted(self.kbd_keys & X16_MUTE_KEYS - self.x16_mute):
                        r = m65x16.ibm_key(k, False)
                        if r is not None:
                            self.x16_q.append(r)
                        self.x16_mute.add(k)
            elif val == 0:
                self.sys_held.discard(code)
        elif val:                               # 1 = press, 2 = autorepeat
            if val == 1 and code not in self.kbd_keys:
                self.latched.pop(code, None)
                names = self._names(code)
                if self.amiga and self.amiga_kbd == "mega65":
                    # the combo is chosen with the Shift state at the press and kept until the
                    # release: Shift let go first must not turn ':' into ';' while the key is down
                    drop = self._m65_shifted(code)
                    self.latched[code] = (names, drop)
                    if drop:
                        # the PC Shift goes first, the key MOD_LEAD later (only its own modifier,
                        # MEGA for '{', comes at once): Shift up and the key down in one update
                        # reached the core as Shift + key ('_' came out as '`', ':' as '[')
                        self.lead[code] = time.time()
                        self.held.pop(code, None)
                if any(n in MOD_NAMES for n in names) and \
                   any(n not in MOD_NAMES for n in names):
                    self.lead[code] = time.time()
                    self.held.pop(code, None)
            dev.keys.add(code)
        else:
            if code in self.lead:
                # quick tap of a combination: keep it until lead + hold time
                self.held[code] = self.lead[code] + MOD_LEAD + MOD_HOLD
            dev.keys.discard(code)
            self.lead.pop(code, None)

    def set_linux_focus(self, on):
        """keyboards to Linux (released, the MEGA65 sees no keys) or back to the MEGA65 (grabbed)"""
        self.linux_focus = on
        if on:
            self.restore = False
        for fd, dev in self.devs.items():
            if "kbd" in dev.roles or "mouse" in dev.roles:
                try:
                    fcntl.ioctl(fd, EVIOCGRAB, 0 if on else 1)
                except OSError:
                    pass
            dev.keys.clear()                # nothing stays pressed on either side
            if hasattr(dev, "buttons"):
                dev.buttons.clear()
        self.lead.clear()
        self.held.clear()
        self._merge_keys()
        self.log("m65input: keyboard focus %s" % ("Linux" if on else "MEGA65"))

    def swap_ports(self):
        self.joy_swap = not self.joy_swap
        self.log("m65input: joystick ports %s" % ("swapped" if self.joy_swap else "normal"))

    # ---- state for m65d
    def take_pending(self):
        """(timestamp, kind) of the oldest event since the last call, or None (latency stats)"""
        p, self.pending = self.pending, None
        return p

    def lead_pending(self):
        """True while a modifier-first combo still holds back its key (m65d re-pushes)"""
        now = time.time()
        expired = False
        for code, t in list(self.lead.items()):
            if now - t >= MOD_LEAD:
                del self.lead[code]
                if code in self.kbd_keys:     # still held: from now on it is a normal key
                    self.held.pop(code, None)
                expired = True               # push once more: now with the key part
        for code, t in list(self.held.items()):
            if now >= t:
                del self.held[code]
                expired = True               # push once more: now released
        return bool(self.lead) or bool(self.held) or expired

    def matrix(self):
        cols = [0] * 9
        names = []
        now = time.time()
        # with the keyboard released to Linux the MEGA65 sees no keyboard keys at all
        # (the modifiers are still tracked, only for the view hotkey)
        down = set() if self.linux_focus else set(self.kbd_keys) | set(self.held)
        if self.mod_block:
            if not self.kbd_keys & (CTRL_KEYS | ALT_KEYS):
                self.mod_block = False          # both released: back to normal
            else:
                down -= CTRL_KEYS | ALT_KEYS
        for code in list(self.latched):
            if code not in down:
                del self.latched[code]
        # MEGA65 mode: a key whose shifted legend has its own combo replaces the PC Shift
        no_shift = any(drop for _, drop in self.latched.values())
        for code in down:
            if no_shift and code in (42, 54):
                continue
            k = self.latched[code][0] if code in self.latched else self._names(code)
            if code in self.lead and now - self.lead[code] < MOD_LEAD:
                k = [n for n in k if n in MOD_NAMES]        # modifier first
            names += k
        for p in self.pads:
            for code in p.keys:
                names += PAD_KEYS[code]
        for n in names:
            if n in self.keypos:
                c, r = self.keypos[n]
                cols[c] |= 1 << r
        return cols

    def _m65_shifted(self, code):
        """MEGA65 keyboard mode: True if code has a combo of its own for the shifted legend and a
        PC Shift is down (that combo replaces the Shift)"""
        e = AMIGA_M65_KEYMAP.get(code)
        return bool(e and e[1] is not None and self.kbd_keys & {42, 54})

    def _names(self, code):
        if code in CURSOR_UP_LEFT and not self.matrix_cursor:
            return []                     # dedicated key only (C64 / Amiga core)
        if self.amiga and self.amiga_kbd == "mega65":
            e = AMIGA_M65_KEYMAP.get(code)
            if not e:
                return []
            return e[1] if self._m65_shifted(code) else e[0]
        return (AMIGA_KEYMAP if self.amiga else KEYMAP).get(code, [])

    def set_amiga_keyboard(self, mode):
        """the Amiga core's keyboard mode from its menu ("amiga" positional / "mega65" legends);
        held keys are let go (the next press uses the new map, as on the core)"""
        if mode not in ("amiga", "mega65") or mode == self.amiga_kbd:
            return
        self.amiga_kbd = mode
        self.caps = False
        for dev in self.devs.values():
            dev.keys.clear()
        self.lead.clear()
        self.held.clear()
        self.latched.clear()
        self._merge_keys()
        self.log("m65input: Amiga keyboard mode %s (%s map)" % (
            mode, "positional" if mode == "amiga" else "MEGA65 legends"))

    def take_x16_keys(self):
        """X16 core: IBM key numbers queued since the last call (bit 7 = release)"""
        q, self.x16_q = getattr(self, "x16_q", []), []
        return q

    def x16_pads(self):
        """X16 core: (present mask, [4 x 12-bit SNES words]); pad 1 = the first USB pad connected"""
        pads = sorted(self.pads, key=lambda p: p.seq)[:4]
        words = [p.snes() for p in pads] + [0] * (4 - len(pads))
        return (1 << len(pads)) - 1, words

    def take_zxn_keys(self):
        """Next core: PS/2 set-2 bytes for the key events queued since the last call"""
        q, self.zxn_q = getattr(self, "zxn_q", []), []
        return b"".join(zxnkeys.key_bytes(c, down) for c, down in q)

    def take_zxn_mouse(self, now=None):
        """Next core: MOUSE groups (zxnkeys) for the motion (as far as the rate limit has let it out:
        maintain()), the wheel and the button changes since the last call"""
        if not getattr(self, "zxn", False):
            return b""
        btn = set().union(*(m.buttons for m in self.mice)) if self.mice else set()
        b = (1 if BTN_LEFT in btn else 0) | (2 if BTN_RIGHT in btn else 0) | (4 if BTN_MIDDLE in btn else 0)
        b |= self.script_buttons & 7
        px, py = math.floor(self.zx.out), math.floor(self.zy.out)
        dx, dy, dz = px - self.zxn_pos[0], py - self.zxn_pos[1], self.zxn_dz
        if not (dx or dy or dz or b != self.x16_btn):
            return b""
        out = zxnkeys.mouse_groups(dx, -dy, dz, b)     # rel_y: down > 0 (evdev); dy here: up > 0
        self.zxn_pos = (px, py)
        self.zxn_dz = 0
        self.x16_btn = b
        st = self.zxn_stats
        st["x"] += dx
        st["y"] += dy
        st["z"] -= dz                                    # the core adds -wheel (PS/2 sense)
        st["b"] = b
        st["groups"] += len(out) // 4
        now = time.monotonic() if now is None else now
        win = st["win"]
        win.append((now, dx, dy))
        while win and now - win[0][0] >= ZXN_MOUSE_WINDOW:
            win.pop(0)
        st["peak"] = max(st["peak"], abs(sum(w[1] for w in win)), abs(sum(w[2] for w in win)))
        return out

    def zxn_mouse_stats(self, reset=False):
        """Next core: what take_zxn_mouse has sent since the core start / the last reset: x, y (up > 0),
        z (the wheel as the core counts it), b (buttons), groups, peak = the largest change of one axis
        within ZXN_MOUSE_WINDOW, backlog = counts not yet let out"""
        st = getattr(self, "zxn_stats", None)
        if st is None:
            return {}
        r = {k: st[k] for k in ("x", "y", "z", "b", "groups", "peak")}
        r["backlog"] = "%d,%d" % (round(self.zx.target - self.zx.out), round(self.zy.target - self.zy.out))
        if reset:
            st.update(x=0, y=0, z=0, groups=0, peak=0, win=[])
        return r

    def take_x16_mouse(self):
        """X16 core: PS/2 mouse packets for the motion and button changes since the last call"""
        if not getattr(self, "x16", False):
            return b""
        btn = set().union(*(m.buttons for m in self.mice)) if self.mice else set()
        b = (1 if BTN_LEFT in btn else 0) | (2 if BTN_RIGHT in btn else 0) | (4 if BTN_MIDDLE in btn else 0)
        b |= self.script_buttons & 7                 # m65d 'mouse' command (web viewer)
        out = b""
        while self.x16_dx or self.x16_dy or b != self.x16_btn:
            dx = max(-255, min(255, self.x16_dx))
            dy = max(-255, min(255, self.x16_dy))
            out += m65x16.mouse_packet(dx, dy, b)
            self.x16_dx -= dx
            self.x16_dy -= dy
            self.x16_btn = b
        return out

    def set_core(self, core_id):
        """the running core (rk_bridge core id): 2 C64, 3 Amiga and 4 VIXEN-32 (M2M) read the
        cursor up/left keys as dedicated keys only; 3 = Amiga: AMIGA_KEYMAP + quadrature mouse;
        4 = VIXEN-32: the MEGA65 key map + the Amiga mouse (counters, port 1; VIXEN-32 decodes
        an Amiga mouse on its port 1)"""
        self.matrix_cursor = core_id not in (2, 3, 4)
        self.x16 = core_id == m65x16.X16_CORE_ID        # X16: key numbers through the SMC model
        self.zxn = core_id == zxnkeys.ZXN_CORE_ID       # Next: PS/2 set-2 bytes, its own PS/2 decoder
        self.ps2mouse = self.x16 or self.zxn            # PS/2 mouse counts (not the 1351 / Amiga path)
        self.x16_q = []
        self.x16_mute = set()                           # X16: modifiers muted after a hotkey
        self.zxn_q = []
        self.x16_dx = self.x16_dy = self.x16_btn = 0
        self.zx, self.zy = Axis(), Axis()               # the Next: its own rate limit (counts 1:1)
        for a in (self.zx, self.zy):
            a.rate, a.burst, a.backlog = ZXN_MOUSE_RATE, ZXN_MOUSE_BURST, ZXN_MOUSE_BACKLOG
            a.tokens = a.burst
        self.zxn_pos, self.zxn_dz = (0, 0), 0
        self.zxn_stats = {"x": 0, "y": 0, "z": 0, "b": 0, "groups": 0, "peak": 0, "win": []}
        amiga = core_id == 3
        qmouse = core_id in (3, 4)
        if amiga != self.amiga:
            self.amiga = amiga
            self.caps = self.restore = False
        if qmouse != self.qmouse:
            self.qmouse = qmouse
            for a in (self.ax, self.ay):
                a.rate, a.burst, a.backlog = ((AMIGA_MOUSE_RATE, AMIGA_MOUSE_BURST, AMIGA_MOUSE_BACKLOG)
                                              if qmouse else (MOUSE_RATE, MOUSE_BURST, MOUSE_BACKLOG))

    def _mouse_port(self):
        # C64: 1351 on port 2; Amiga / VIXEN-32: mouse on port 1, joystick on port 2 (like an A500)
        if self.qmouse:
            return 2 if self.joy_swap else 1
        return 1 if self.joy_swap else 2

    def joysticks(self):
        """(port1 bits, port2 bits): first pad -> port 2, second -> port 1; mouse on port 2
        (all swapped with Ctrl+Alt+J)"""
        j = {1: 0, 2: 0}
        for p in self.pads:
            j[(3 - p.port) if self.joy_swap else p.port] |= p.joy()
        if self.qmouse:                     # Amiga mouse: buttons travel with the counters (pots())
            return j[1], j[2]
        btn = set().union(*(m.buttons for m in self.mice)) if self.mice else set()
        mb = (0x10 if BTN_LEFT in btn or self.script_buttons & 1 else 0) | \
             (0x01 if BTN_RIGHT in btn or self.script_buttons & 2 else 0)
        j[self._mouse_port()] |= mb
        return j[1], j[2]

    def move_mouse(self, dx, dy, wheel=0):
        """scripted movement in 1351 counts (dy > 0 = up); rate-limited, never dropped.
        X16 core: PS/2 counts into the next packets (PS/2 counts up as positive, too).
        Next core: counts 1:1 through its rate limit; wheel notches (> 0 = away from the user,
        as evdev REL_WHEEL; the other cores have no wheel: ignored)"""
        if getattr(self, "zxn", False):
            self.zx.add(dx, cap=False)
            self.zy.add(dy, cap=False)
            self.zxn_dz += int(wheel)
            return
        if getattr(self, "ps2mouse", False):
            self.x16_dx += int(dx)
            self.x16_dy += int(dy)
            return
        self.ax.add(dx, cap=False)
        self.ay.add(dy, cap=False)

    def mouse_active(self):
        return bool(self.mice) or self.ax.target != 0 or self.ay.target != 0 or self.script_buttons != 0

    def pots(self):
        """SID values (pot1 x, pot1 y, pot2 x, pot2 y); $FF = nothing connected.
        1351 proportional mode: bits 6..1 = position mod 64, bit 0 = noise (0 here).
        Amiga core: X position, Y position (increasing = down), buttons active low (b0 left,
        b1 right, b2 middle), $01 = mouse on port 2 / $00 = port 1 (AExp K325T amiga_mouse.vhd);
        the same for VIXEN-32 (core id 4)."""
        if self.qmouse:
            btn = set().union(*(m.buttons for m in self.mice)) if self.mice else set()
            b = ((1 if BTN_LEFT in btn or self.script_buttons & 1 else 0) |
                 (2 if BTN_RIGHT in btn or self.script_buttons & 2 else 0) |
                 (4 if BTN_MIDDLE in btn or self.script_buttons & 4 else 0))
            return (int(self.ax.out) & 0xFF, -int(self.ay.out) & 0xFF, ~b & 0xFF,
                    1 if self._mouse_port() == 2 else 0)
        if not self.mouse_active():
            return (0xFF, 0xFF, 0xFF, 0xFF)
        m = ((int(self.ax.out) & 63) << 1, (int(self.ay.out) & 63) << 1)
        return (m + (0xFF, 0xFF)) if self._mouse_port() == 1 else ((0xFF, 0xFF) + m)

    def ctrl_bits(self):
        # b1 RESTORE, b2 CAPS LOCK, b4 / b5 cursor up / left: the MEGA65 keyboard's dedicated
        # keys (MEGA65 core keyup/keyleft, C64 core keyboard keys 73/74); the matrix gets
        # RIGHT SHIFT + DOWN / RIGHT as well (KEYMAP), as from a real MEGA65 keyboard
        if self.amiga and self.amiga_kbd == "mega65":   # Right Win = RESTORE (Right Amiga)
            restore, caps = bool(self.kbd_keys & set(AMIGA_M65_RIGHT_AMIGA)), self.caps
        elif self.amiga:                    # AltGr = RESTORE (Right Alt), F3 = CAPS LOCK (F3)
            restore, caps = 100 in self.kbd_keys, 61 in self.kbd_keys
        else:
            restore, caps = self.restore, self.caps
        return ((2 if restore else 0) | (4 if caps else 0) |
                (0x10 if 103 in self.kbd_keys else 0) | (0x20 if 105 in self.kbd_keys else 0))
