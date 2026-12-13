#!/usr/bin/env python3
"""m65kbdmap.py -- the USB keyboard map (PC key -> MEGA65 key) as a picture for the HDMI output.

Draws the MEGA65 keyboard (the rows of scripts/m65web.py's on-screen keyboard) on a 720x576 picture:
on each key its MEGA65 legend (white) and, on a yellow band, the PC key(s) that m65input sends for it.
Below: the Ctrl+Alt hotkeys and a few notes.  Meant for the Linux picture path (linux_fb: the FPGA
stores the Rockchip's picture as RGB332 and shows it instead of the core's picture), so it uses few,
well separated colours that are exact RGB332 values, a public-domain bitmap font (X11 misc-fixed,
embedded below: the module has no imaging library and no bitmap fonts) and a safe margin.

The map is DERIVED, never copied: the installed m65input.py and m65d.py are imported and every Linux
key code 1..255 is pressed and released on a fresh m65input.InputHub (the daemon's own event code:
_kbd_key -> matrix() / ctrl_bits()); the hotkeys are SYSTEM_KEYS, each checked to fire with
Ctrl+Alt.  So the picture shows what the daemon's code does with each key, for the chosen core.

The X16 core (--core x16 = 5) has a PC keyboard: m65input sends every key as an IBM key number
(m65x16.EVDEV_IBM, again derived through InputHub) to the X16's SMC and the X16 KERNAL decodes it
with its keymap.  That picture is PC-shaped with the X16's legends: the keymap tables (default layout
ABC/X16) and the PETSCII glyphs are read at run time from the X16 ROM file (--x16-rom, default
$M65_X16_ROM or M65DIR/x16/rom.bin; nothing of it is kept); without it the US caps and the
layout-independent keys are drawn, without graphics.  The X16 core shows the Linux picture cropped to
its 640x480 frame (x 40..679, y 48..527 of 720x576): this picture keeps everything inside that window.

usage:
  m65kbdmap.py [--m65dir /root/m65] [--core mega65|c64|amiga|vixen32|x16|1..5] [--amiga-kbd amiga|mega65]
               [--x16-rom FILE|none] [--x16-layout ABC/X16]
               (--out FILE.png|FILE.ppm [--sim] [--crop] | --fb /dev/fb0 [--wait stdin|SECONDS] | --dump)
               [--hdmi fpga|own]
  --out      write the picture to a file (PNG, or PPM); --sim first passes it through a model of the
             HDMI path (RGB -> BT.601 YCbCr 4:2:2 -> the FPGA's bt656_video conversion -> RGB332);
             --crop writes only the part the core shows (X16: its 640x480 window)
  --fb       draw into the framebuffer: saves its contents, puts the foreground console into graphics
             mode (fbcon stops drawing), draws, prints "shown", waits (stdin closed or "close" line,
             or SECONDS, or SIGTERM/SIGINT/SIGHUP), then restores the contents and the console mode
  --hdmi     own: the framebuffer is the module's own HDMI screen (m65d hdmi=own): the picture is
             centred, the hotkey text says the keyboard moves, and no key closes the map
  --dump     JSON on stdout: the derived map, where each label is drawn, hotkeys, notes (tests)
"""
import argparse
import fcntl
import json
import os
import select
import signal
import struct
import sys
import time
import zlib

W, H = 720, 576
MX, MY = 22, 20                  # safe margin (overscan) left/right and top/bottom
CORES = {"mega65": 1, "c64": 2, "amiga": 3, "vixen32": 4, "x16": 5}

# ---- colours: RGB332 bytes (what linux_fb stores), all exact, few and well separated in luma
BG = 0x01        # (0, 0, 85)      dark blue
KEY = 0x49       # (73, 73, 85)    key cap
KEY_NONE = 0x25  # (36, 36, 85)    key without a PC key
WHITE = 0xFF
GREY = 0x92      # (146, 146, 170) legend of a key without a PC key, notes
LIGHT = 0xB6     # (182, 182, 170) shifted legend
YELLOW = 0xF8    # (255, 219, 0)   band with the PC key
INK = 0x01       # band text (dark blue: not 0x00, which a colour-key overlay would treat as clear)

# ---- the MEGA65 keyboard: rows of (name, legend, shifted legend, width in key units), name None =
# a gap.  Same rows as scripts/m65web.py's LAYOUT (tests compare them).  Names are matrix names plus
# RESTORE, CAPS (lines), UP, LEFT (the dedicated cursor keys) and SHIFTLOCK (a latched LEFT SHIFT).
LAYOUT = [
    # as on the MEGA65: RUN STOP alone, then ESC ALT CAPS LOCK NO SCROLL, F1-F7, and F9 F11 F13 HELP
    [("RUNSTOP", "RUN STOP", "", 1), (None, "", "", 1), ("ESC", "ESC", "", 1), ("ALT", "ALT", "", 1),
     ("CAPS", "CAPS LOCK", "", 1), ("NOSCRL", "NO SCRL", "", 1), (None, "", "", 1), ("F1", "F1", "F2", 1),
     ("F3", "F3", "F4", 1), ("F5", "F5", "F6", 1), ("F7", "F7", "F8", 1), (None, "", "", 1),
     ("F9", "F9", "F10", 1), ("F11", "F11", "F12", 1), ("F13", "F13", "F14", 1), ("HELP", "HELP", "", 1)],
    [("LEFTARROW", "\u2190", "", 1), ("1", "1", "!", 1), ("2", "2", "\"", 1), ("3", "3", "#", 1), ("4", "4", "$", 1),
     ("5", "5", "%", 1), ("6", "6", "&", 1), ("7", "7", "'", 1), ("8", "8", "(", 1), ("9", "9", ")", 1),
     ("0", "0", "", 1), ("+", "+", "", 1), ("-", "-", "", 1), ("POUND", "\u00a3", "", 1),
     ("HOME", "CLR HOME", "", 1), ("INST", "INST DEL", "", 1)],
    [("TAB", "TAB", "", 1.5), ("Q", "Q", "", 1), ("W", "W", "", 1), ("E", "E", "", 1), ("R", "R", "", 1),
     ("T", "T", "", 1), ("Y", "Y", "", 1), ("U", "U", "", 1), ("I", "I", "", 1), ("O", "O", "", 1),
     ("P", "P", "", 1), ("@", "@", "", 1), ("*", "*", "", 1), ("UPARROW", "\u2191", "\u03c0", 1),
     ("RESTORE", "RESTORE", "", 1.5)],
    [("CTRL", "CTRL", "", 1), ("SHIFTLOCK", "SHIFT LOCK", "", 1), ("A", "A", "", 1), ("S", "S", "", 1),
     ("D", "D", "", 1), ("F", "F", "", 1), ("G", "G", "", 1), ("H", "H", "", 1), ("J", "J", "", 1),
     ("K", "K", "", 1), ("L", "L", "", 1), (":", ":", "[", 1), (";", ";", "]", 1), ("=", "=", "", 1),
     ("RETURN", "RETURN", "", 2)],
    [("MEGA", "MEGA", "", 1), ("LSHIFT", "SHIFT", "", 1.5), ("Z", "Z", "", 1), ("X", "X", "", 1), ("C", "C", "", 1),
     ("V", "V", "", 1), ("B", "B", "", 1), ("N", "N", "", 1), ("M", "M", "", 1), (",", ",", "<", 1),
     (".", ".", ">", 1), ("/", "/", "?", 1), ("RSHIFT", "SHIFT", "", 1.5), ("UP", "\u25b2", "", 1), (None, "", "", 1)],
    [(None, "", "", 3), ("SPACE", "", "", 9), (None, "", "", 1), ("LEFT", "\u25c0", "", 1), ("DOWN", "\u25bc", "", 1),
     ("RIGHT", "\u25b6", "", 1)],
]
SUBST = {"▲": "↑", "▼": "↓", "◀": "←", "▶": "→"}  # not in the fonts

# ---- PC key names (Linux input key codes; the caps of a US keyboard, the names m65web.py shows):
# code -> (label, symbol compared with the MEGA65 legend for "same key", keypad)
PC_KEYS = {1: ("Esc", "Esc"), 12: ("-", "-"), 13: ("=", "="), 14: ("Bksp", "Bksp"), 15: ("Tab", "Tab"),
           26: ("[", "["), 27: ("]", "]"), 28: ("Enter", "Enter"), 29: ("Ctrl", "Ctrl"), 39: (";", ";"),
           40: ("'", "'"), 41: ("`", "`"), 42: ("Shift", "Shift"), 43: ("\\", "\\"), 51: (",", ","),
           52: (".", "."), 53: ("/", "/"), 54: ("Shift", "Shift"), 56: ("Alt", "Alt"), 57: ("Space", "Space"),
           58: ("Caps", "Caps"), 69: ("NumLk", "NumLk"), 70: ("ScrLk", "ScrLk"), 86: ("<>", "<>"),
           97: ("RCtrl", "Ctrl"), 99: ("PrtSc", "PrtSc"), 100: ("AltGr", "Alt"), 102: ("Home", "Home"),
           103: ("↑", "↑"), 104: ("PgUp", "PgUp"), 105: ("←", "←"), 106: ("→", "→"),
           107: ("End", "End"), 108: ("↓", "↓"), 109: ("PgDn", "PgDn"), 110: ("Ins", "Ins"),
           111: ("Del", "Del"), 119: ("Pause", "Pause"), 125: ("Win", "Win"), 126: ("RWin", "Win"),
           127: ("Menu", "Menu")}
for _i, _c in enumerate("1234567890"):
    PC_KEYS[2 + _i] = (_c, _c)
for _row, _first in (("QWERTYUIOP", 16), ("ASDFGHJKL", 30), ("ZXCVBNM", 44)):
    for _i, _c in enumerate(_row):
        PC_KEYS[_first + _i] = (_c, _c)
for _i in range(10):
    PC_KEYS[59 + _i] = ("F%d" % (_i + 1), "F%d" % (_i + 1))
PC_KEYS.update({87: ("F11", "F11"), 88: ("F12", "F12"), 183: ("F13", "F13"), 184: ("F14", "F14"),
                185: ("F15", "F15"), 186: ("F16", "F16")})
for _code, _sym in ((71, "7"), (72, "8"), (73, "9"), (74, "-"), (75, "4"), (76, "5"), (77, "6"), (78, "+"),
                    (79, "1"), (80, "2"), (81, "3"), (82, "0"), (83, "."), (55, "*"), (98, "/"), (96, "Enter")):
    PC_KEYS[_code] = ("Kp" + _sym if _sym != "Enter" else "KpEnt", _sym, True)
SAME = {"Enter": "RETURN", "Ctrl": "CTRL", "Alt": "ALT", "Shift": "SHIFT", "Space": "SPACE", "Tab": "TAB"}


# ---- the PC view: a tenkeyless ANSI keyboard, rows of (KeyboardEvent.code or None for a gap, width in
# key units) -- the same rows as scripts/m65web.py's PC_LAYOUT (tests compare them); the content of each
# key is derived from the daemon like everything else, through EVDEV
def _run(prefix, chars):
    return [(prefix + c, 1) for c in chars]


PC_LAYOUT = [
    [("Escape", 1), (None, 1)] + [("F%d" % i, 1) for i in (1, 2, 3, 4)] + [(None, 0.5)]
    + [("F%d" % i, 1) for i in (5, 6, 7, 8)] + [(None, 0.5)] + [("F%d" % i, 1) for i in (9, 10, 11, 12)]
    + [(None, 0.25), ("PrintScreen", 1), ("ScrollLock", 1), ("Pause", 1)],
    [("Backquote", 1)] + _run("Digit", "1234567890") + [("Minus", 1), ("Equal", 1), ("Backspace", 2),
                                                        (None, 0.25), ("Insert", 1), ("Home", 1), ("PageUp", 1)],
    [("Tab", 1.5)] + _run("Key", "QWERTYUIOP") + [("BracketLeft", 1), ("BracketRight", 1), ("Backslash", 1.5),
                                                  (None, 0.25), ("Delete", 1), ("End", 1), ("PageDown", 1)],
    [("CapsLock", 1.75)] + _run("Key", "ASDFGHJKL") + [("Semicolon", 1), ("Quote", 1), ("Enter", 2.25), (None, 3.25)],
    [("ShiftLeft", 2.25)] + _run("Key", "ZXCVBNM") + [("Comma", 1), ("Period", 1), ("Slash", 1), ("ShiftRight", 2.75),
                                                      (None, 1.25), ("ArrowUp", 1), (None, 1)],
    [("ControlLeft", 1.25), ("MetaLeft", 1.25), ("AltLeft", 1.25), ("Space", 6.25), ("AltRight", 1.25),
     ("MetaRight", 1.25), ("ContextMenu", 1.25), ("ControlRight", 1.25), (None, 0.25), ("ArrowLeft", 1),
     ("ArrowDown", 1), ("ArrowRight", 1)],
]
# KeyboardEvent.code -> Linux input key code (the one table between the two worlds; tests check it is
# complete for PC_LAYOUT and that PC_KEYS names each code as m65web.py does)
EVDEV = {"Escape": 1, "Backquote": 41, "Minus": 12, "Equal": 13, "Backspace": 14, "Tab": 15,
         "BracketLeft": 26, "BracketRight": 27, "Backslash": 43, "CapsLock": 58, "Semicolon": 39, "Quote": 40,
         "Enter": 28, "ShiftLeft": 42, "Comma": 51, "Period": 52, "Slash": 53, "ShiftRight": 54,
         "ControlLeft": 29, "MetaLeft": 125, "AltLeft": 56, "Space": 57, "AltRight": 100, "MetaRight": 126,
         "ContextMenu": 127, "ControlRight": 97, "PrintScreen": 99, "ScrollLock": 70, "Pause": 119,
         "Insert": 110, "Home": 102, "PageUp": 104, "Delete": 111, "End": 107, "PageDown": 109,
         "ArrowUp": 103, "ArrowLeft": 105, "ArrowDown": 108, "ArrowRight": 106, "F11": 87, "F12": 88}
EVDEV.update({"F%d" % (i + 1): 59 + i for i in range(10)})
EVDEV.update({"Digit" + c: 2 + i for i, c in enumerate("1234567890")})
for _row, _first in (("QWERTYUIOP", 16), ("ASDFGHJKL", 30), ("ZXCVBNM", 44)):
    EVDEV.update({"Key" + c: _first + i for i, c in enumerate(_row)})
MAIN_BLOCK = set(range(2, 14)) | set(range(16, 28)) | set(range(30, 42)) | {43} | set(range(44, 54))
VIEW_TITLE = {"pc": "what each PC key sends", "mega65": "the PC key for each MEGA65 key"}
VIEW_NAME = {"pc": "PC-shaped", "mega65": "MEGA65-shaped"}


def pc_key(code):
    e = PC_KEYS.get(code)
    if not e:
        return "K%d" % code, "K%d" % code, False
    return e[0], e[1], len(e) > 2


# ---- hotkey actions (SYSTEM_KEYS values) in words; an unknown action is shown as it is
ACTION_TEXT = {"reset": "reset the core", "core mega65": "MEGA65 core", "core slot1": "slot 1 core ({slot1})",
               "core toggle": "MEGA65 <-> slot 1 core", "joyswap": "swap joystick ports 1 <-> 2",
               "poweroff": "power off safely", "view toggle": "Linux <-> MEGA65 picture",
               "kbdmap": "this keyboard map on / off", "jtagmain 1": "JTAG cores marked @main (cores.conf order)"}
# the module with its own HDMI port (--hdmi own): Linux is on that screen, the hotkey moves the keyboard
ACTION_TEXT_OWN = {"view toggle": "keyboard: Linux <-> core"}
# Core behaviour the daemon does not decide (static, keep short)
CORE_NOTES = {1: ["RESTORE held about 1 s: the freezer"]}
CORE_TITLE = {1: "MEGA65 core", 2: "C64 core", 3: "Amiga core", 4: "VIXEN-32 core", 5: "X16 core"}

# ---- the PETSCII graphics on the key fronts (left: with MEGA, right: with SHIFT, as on the real caps)
# PETSCII code of each matrix key: (plain, with SHIFT, with MEGA, with CTRL), the MEGA65 core's own
# tables (matrix_to_ascii.vhdl: matrix_petscii_normal / _shifted / _mega / _control), the same table as
# scripts/m65web.py's KEY_PETSCII (tests compare it with both).  The glyphs are not stored here: they
# are read at run time from the running MEGA65's character ROM through the monitor port.
KEY_PETSCII = {
    "INST": (0x14, 0x94, 0x94, 0xFF), "RETURN": (0x0D, 0x8D, 0x8D, 0xFF), "RIGHT": (0x1D, 0x9D, 0x9D, 0xFF), "F7": (0x88, 0x8C, 0x8C, 0x88),
    "F1": (0x85, 0x89, 0x89, 0x85), "F3": (0x86, 0x8A, 0x8A, 0x86), "F5": (0x87, 0x8B, 0x8B, 0x87), "DOWN": (0x11, 0x91, 0x91, 0xFF),
    "3": (0x33, 0x23, 0x96, 0x1C), "W": (0x57, 0xD7, 0xB3, 0x17), "A": (0x41, 0xC1, 0xB0, 0x01), "4": (0x34, 0x24, 0x97, 0x9F),
    "Z": (0x5A, 0xDA, 0xAD, 0x1A), "S": (0x53, 0xD3, 0xAE, 0x13), "E": (0x45, 0xC5, 0xB1, 0x05), "LSHIFT": (0xFF, 0xFF, 0xFF, 0xFF),
    "5": (0x35, 0x25, 0x98, 0x9C), "R": (0x52, 0xD2, 0xB2, 0x12), "D": (0x44, 0xC4, 0xAC, 0x04), "6": (0x36, 0x26, 0x99, 0x1E),
    "C": (0x43, 0xC3, 0xBC, 0x03), "F": (0x46, 0xC6, 0xBB, 0x06), "T": (0x54, 0xD4, 0xA3, 0x14), "X": (0x58, 0xD8, 0xBD, 0x18),
    "7": (0x37, 0x27, 0x9A, 0x1F), "Y": (0x59, 0xD9, 0xB7, 0x19), "G": (0x47, 0xC7, 0xA5, 0x07), "8": (0x38, 0x28, 0x9B, 0x9E),
    "B": (0x42, 0xC2, 0xBF, 0x02), "H": (0x48, 0xC8, 0xB4, 0x08), "U": (0x55, 0xD5, 0xB8, 0x15), "V": (0x56, 0xD6, 0xBE, 0x16),
    "9": (0x39, 0x29, 0x29, 0x12), "I": (0x49, 0xC9, 0xA2, 0x09), "J": (0x4A, 0xCA, 0xB5, 0x0A), "0": (0x30, 0x30, 0x30, 0x92),
    "M": (0x4D, 0xCD, 0xA7, 0x0D), "K": (0x4B, 0xCB, 0xA1, 0x0B), "O": (0x4F, 0xCF, 0xB9, 0x0F), "N": (0x4E, 0xCE, 0xAA, 0x0E),
    "+": (0x2B, 0xDB, 0xA6, 0xFF), "P": (0x50, 0xD0, 0xAF, 0x10), "L": (0x4C, 0xCC, 0xB6, 0x0C), "-": (0x2D, 0xDD, 0xDC, 0xFF),
    ".": (0x2E, 0x3E, 0x7C, 0xFF), ":": (0x3A, 0x5B, 0x7B, 0x1B), "@": (0x40, 0xBA, 0xA4, 0x00), ",": (0x2C, 0x3C, 0x7E, 0xFF),
    "POUND": (0x5C, 0xA9, 0xA8, 0x1C), "*": (0x2A, 0xC0, 0xDF, 0xFF), ";": (0x3B, 0x5D, 0x7D, 0x1D), "HOME": (0x13, 0x93, 0x93, 0xFF),
    "RSHIFT": (0xFF, 0xFF, 0xFF, 0xFF), "=": (0x3D, 0x3D, 0x5F, 0xFF), "UPARROW": (0x5E, 0xDE, 0xDE, 0x1E), "/": (0x2F, 0x3F, 0x5C, 0xFF),
    "1": (0x31, 0x21, 0x81, 0x90), "LEFTARROW": (0x5F, 0x5F, 0x60, 0x60), "CTRL": (0xFF, 0xFF, 0xFF, 0xFF), "2": (0x32, 0x22, 0x95, 0x05),
    "SPACE": (0x20, 0xA0, 0xA0, 0xFF), "MEGA": (0xFF, 0xFF, 0xFF, 0xFF), "Q": (0x51, 0xD1, 0xAB, 0x11), "RUNSTOP": (0x03, 0x83, 0x03, 0xFF),
    "NOSCRL": (0xFF, 0xFF, 0xFF, 0xFF), "TAB": (0x09, 0x1A, 0x18, 0x09), "ALT": (0xFF, 0xFF, 0xFF, 0xFF), "HELP": (0x84, 0x84, 0x84, 0x84),
    "F9": (0x10, 0x15, 0x15, 0x10), "F11": (0x16, 0x17, 0x17, 0x16), "F13": (0x19, 0x1A, 0x1A, 0x19), "ESC": (0x1B, 0x1B, 0x1B, 0x1B),
}
GREEN = 0x5D     # (73, 255, 85)   PETSCII graphics
TILE = INK       # the character cell behind each graphic (two neighbours never merge into one shape)
# The digit keys' front legends: with CTRL (left) and with MEGA (right) they send colour codes (1..8),
# CTRL + 9 / 0 = reverse on / off.  Colour code -> colour number, names and the page's colours as in
# scripts/m65web.py (COLCODE / COLNAME / COLRGB); COL332 = the RGB332 value drawn for each: the
# nearest to COLRGB, except light red, light blue and light grey, moved one step so that no two are
# close (orange / light red and medium grey / light blue were one blue step apart)
COLCODE = {0x90: 0, 0x05: 1, 0x1c: 2, 0x9f: 3, 0x9c: 4, 0x1e: 5, 0x1f: 6, 0x9e: 7, 0x81: 8, 0x95: 9, 0x96: 10,
           0x97: 11, 0x98: 12, 0x99: 13, 0x9a: 14, 0x9b: 15}
COLNAME = ["black", "white", "red", "cyan", "purple", "green", "blue", "yellow", "orange", "brown", "light red",
           "dark grey", "medium grey", "light green", "light blue", "light grey"]
COLRGB = ["#000", "#fff", "#f00", "#0ff", "#f0f", "#0f0", "#00f", "#ff0", "#f60", "#a40", "#f77", "#555", "#888",
          "#9f9", "#99f", "#bbb"]
COL332 = [0x00, 0xFF, 0xE0, 0x1F, 0xE3, 0x1C, 0x03, 0xFC, 0xEC, 0xA8, 0xF2, 0x49, 0x92, 0x9E, 0x73, 0xDA]
RVS = {0x12: ("RVS", "ON"), 0x92: ("RVS", "OFF")}
SW = 14          # colour square: 1 px white frame, 1 px dark ring, 10 x 10 colour
CHARGEN_ADDR = 0x2D000           # upper-case / graphics set, 2 KB
CHARGEN_PAGES = (0, 2, 3)        # screen code 1 ("A": a set is there) and 0x40..0x7F (the graphics)
MONITOR = ("127.0.0.1", 4510)    # m65io's pipe to the MEGA65 serial monitor


def screen_code(p):
    """PETSCII -> screen code of the upper-case / graphics set; -1 = no symbol (as m65web's page:
    $FF = no character, letters, digits, punctuation, control and colour codes get none)"""
    if p == 0xFF:
        return -1
    if 0xC0 <= p <= 0xDF:
        return p - 0x80
    if 0xA0 <= p <= 0xBF:
        return p - 0x40
    if 0x60 <= p <= 0x7F:
        return p - 0x20
    return -1


def read_chargen(addr=CHARGEN_ADDR, pages=CHARGEN_PAGES, host=MONITOR[0], port=MONITOR[1], timeout=2.0):
    """2048 bytes (pages not read are zero) through the monitor's M command, or None.  Each M dumps
    256 bytes as 16 lines ':<address>:<32 hex>'; m65io sends every client all monitor output, so only
    lines with the expected addresses count."""
    import re
    import socket
    data = bytearray(2048)
    try:
        with socket.create_connection((host, port), timeout=1.0) as s:
            for pg in pages:
                a = addr + 256 * pg
                s.sendall(b"M%x\r" % a)
                s.settimeout(0.2)
                out, t0, rows = b"", time.monotonic(), {}
                want = [a + 16 * i for i in range(16)]
                while time.monotonic() - t0 < timeout and any(w not in rows for w in want):
                    try:
                        chunk = s.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    out += chunk
                    rows = {int(x, 16): bytes.fromhex(y) for x, y in
                            re.findall(r":([0-9A-Fa-f]{8}):([0-9A-Fa-f]{32})", out.decode("latin-1"))}
                if any(w not in rows for w in want):
                    raise OSError("monitor read of $%x incomplete" % a)
                data[256 * pg:256 * pg + 256] = b"".join(rows[w] for w in want)
    except (OSError, ValueError) as e:
        sys.stderr.write("m65kbdmap: no character set (%s): map without the graphics\n" % e)
        return None
    if data[8:16] == bytes(8):                     # screen code 1 ("A") must not be empty
        sys.stderr.write("m65kbdmap: no character set at $%x: map without the graphics\n" % addr)
        return None
    return bytes(data)


# ------------------------------------------------------------------------------------------------
# deriving the map from the installed daemon
def load_daemon(m65dir):
    sys.dont_write_bytecode = True        # never leave __pycache__ files on the module
    sys.path.insert(0, m65dir)
    import m65input                       # noqa: E402
    import m65d                           # noqa: E402  (needs no spidev at import)
    return m65input, m65d


def derive(mi, keypos, matrix, core_id, amiga_kbd="amiga", md=None):
    """press every key code on a fresh InputHub of the given m65input module; returns
    {"keys": {code: {"keys": [matrix names], "lines": [RESTORE CAPS UP LEFT], "latching": [...]}},
     "hotkeys": [{"code", "action", "fired", "linux_view"}], "any_key_closes": bool}"""
    hub = mi.InputHub(keypos, log=lambda m: None)
    if getattr(hub, "watch", None) is not None:
        os.close(hub.watch)
        hub.watch = None
    hub.set_core(core_id)
    if hub.amiga and amiga_kbd != hub.amiga_kbd:
        hub.set_amiga_keyboard(amiga_kbd)
    dev = mi.Dev(-1, "kbdmap", {"kbd"}, "kbdmap", None)
    hub.devs = {-1: dev}
    at = {(c, r): name for c, col in enumerate(matrix) for r, name in enumerate(col)}

    x16 = bool(getattr(hub, "x16", False))   # X16 core: IBM key numbers (take_x16_keys), no matrix

    def clear():
        if x16:
            hub.take_x16_keys()
        dev.keys.clear()
        hub.caps = hub.restore = False
        for a in ("held", "lead", "latched"):
            getattr(hub, a, {}).clear()
        hub.sys_held.clear()
        del hub.actions[:]
        for a, v in (("mod_block", False), ("kbdmap", False)):    # newer m65input versions
            if hasattr(hub, a):
                setattr(hub, a, v)
        getattr(hub, "swallow", set()).clear()
        hub._merge_keys()

    def key(code, v):
        hub._kbd_key(dev, code, v)
        hub._merge_keys()

    def state():
        hub.lead.clear()                  # past the modifier-first moment: the whole combination
        hub.held.clear()
        cols, ctrl = hub.matrix(), hub.ctrl_bits()
        keys = sorted(at[(c, r)] for c in range(9) for r in range(8) if cols[c] >> r & 1)
        lines = [n for b, n in ((2, "RESTORE"), (4, "CAPS"), (0x10, "UP"), (0x20, "LEFT")) if ctrl & b]
        return keys, lines

    out = {}
    shift = min(c for c in (42, 54) if c in getattr(mi, "KEYMAP", {42: 0}))
    for code in range(1, 256):
        clear()
        if x16:
            key(code, 1)
            down = hub.take_x16_keys()
            key(code, 0)
            up = hub.take_x16_keys()
            if down or up:
                out[code] = {"keys": [], "lines": [], "latching": [], "ibm": down, "ibm_up": up}
            continue
        key(code, 1)
        keys, lines = state()
        key(code, 0)
        _, after = state()
        if not (keys or lines):
            continue
        out[code] = {"keys": keys, "lines": lines, "latching": [n for n in after if n in lines]}
        # with the PC Shift held: normally SHIFT + the same; a key map with combinations of its own
        # for shifted keys (the Amiga core's MEGA65 mode) sends something else
        if code in (42, 54) or set(keys) <= set(mi.MOD_NAMES):
            continue
        clear()
        key(shift, 1)
        key(code, 1)
        skeys, slines = state()
        key(code, 0)
        key(shift, 0)
        if (sorted(set(keys) | {"LSHIFT"}), lines) != (skeys, slines):
            out[code]["shift"] = {"keys": skeys, "lines": slines}
    hot = []
    c0, a0 = min(mi.CTRL_KEYS), min(mi.ALT_KEYS)
    for code in sorted(mi.SYSTEM_KEYS):
        clear()
        swap0 = hub.joy_swap
        key(c0, 1)
        key(a0, 1)
        key(code, 1)
        fired = bool(hub.actions) or hub.joy_swap != swap0
        at_fire, _ = state()              # what the core sees while the hotkey is down
        sees_x16 = hub.take_x16_keys() if x16 else None   # X16: the key numbers sent up to then
        key(code, 0)
        key(a0, 0)
        key(c0, 0)
        hub.joy_swap = swap0
        hot.append({"code": code, "action": mi.SYSTEM_KEYS[code], "fired": fired, "core_sees": at_fire,
                    "linux_view": code in getattr(mi, "LINUX_FOCUS_KEYS", ())})
        if x16:
            hot[-1]["x16_sees"] = sees_x16
    # the reset hotkey with both Shifts held: which of HYPPO's utility-menu keys (ALT, both SHIFTs)
    # are in the matrix when the reset fires
    reset_keys = None
    for code, act in mi.SYSTEM_KEYS.items():
        if act == "reset":
            clear()
            for c in (42, 54, c0, a0, code):
                key(c, 1)
            fired = "reset" in hub.actions
            ks, _ = state()
            for c in (code, a0, c0, 54, 42):
                key(c, 0)
            reset_keys = {"code": code, "fired": fired, "alt": "ALT" in ks,
                          "shifts": "LSHIFT" in ks and "RSHIFT" in ks}
    clear()
    us = {v: ch for ch, v in getattr(mi, "US_CHARS", {}).items()}
    return {"core": core_id, "amiga_kbd": hub.amiga_kbd if hub.amiga else None, "keys": out, "x16": x16,
            "shift_char": {c: us[(c, True)] for c in out if (c, True) in us},
            "hotkeys": hot, "any_key_closes": bool(getattr(mi, "KBDMAP_ANY_KEY", False)),
            "reset_keys": reset_keys,
            "utilmenu_cmd": bool(md is not None and "utilmenu" in (md.__doc__ or "")),
            "views": list(getattr(md, "KBDMAP_VIEWS", ())) if md is not None else [],
            "mods": sorted(mi.MOD_NAMES)}


def place(d):
    """which MEGA65 key each PC key is drawn on: {layout name: {"show": [labels], "same": [...]}},
    plus {code: [targets]} and the list of targets missing from the layout"""
    legend = {}
    for row in LAYOUT:
        for name, leg, sh, w in row:
            if name:
                legend[name] = (leg, sh)
    mods = set(d["mods"])
    keys = {n: {"show": [], "same": []} for n in legend}
    where, missing = {}, []
    entries = []
    for code, e in sorted(d["keys"].items()):
        label, sym, keypad = pc_key(code)
        entries.append((code, label, sym, keypad, e))
        if "shift" in e:                  # a shifted PC key with a combination of its own
            ch = d.get("shift_char", {}).get(code)
            entries.append((code, ch or "Sh+" + label, ch or "Sh+" + label, keypad, e["shift"]))
    for code, label, sym, keypad, e in entries:
        lines, names = e["lines"], e["keys"]
        if "UP" in lines or "LEFT" in lines:      # the dedicated key (the matrix copy is RSHIFT+cursor)
            targets, emods = [n for n in lines if n in ("UP", "LEFT")], []
        else:
            nonmod = [n for n in names if n not in mods]
            emods = [n for n in names if n in mods] if nonmod else []
            targets = [n for n in lines] + (nonmod or names)
        shifted = any(m in ("LSHIFT", "RSHIFT") for m in emods)
        other = [m for m in emods if m not in ("LSHIFT", "RSHIFT")]
        text = "".join({"CTRL": "C+", "MEGA": "M+", "ALT": "A+"}[m] for m in other) + label
        where.setdefault(code, []).extend(t for t in targets if t not in where.get(code, []))
        for t in targets:
            if t not in legend:
                missing.append((code, t))
                continue
            leg, sh = legend[t]
            leg = "".join(SUBST.get(c, c) for c in leg)
            s = SAME.get(sym, sym).upper()
            same = not other and ((not shifted and s in (leg.upper(), t.upper()))
                                  or (shifted and sh and s == sh.upper()))
            keys[t]["same" if same else "show"].append((keypad, code, text))
    # a keypad key next to its main-block twin (same symbol, same MEGA65 key) is not drawn either
    for t, k in keys.items():
        main_syms = {pc_key(c)[1] for kp, c, _ in k["show"] + k["same"] if not kp}
        keep = []
        for kp, c, text in k["show"]:
            if kp and pc_key(c)[1] in main_syms:
                k["same"].append((kp, c, text))
            else:
                keep.append((kp, c, text))
        k["show"] = keep
        k["show"].sort()
        k["same"].sort()
    return keys, where, missing


# ------------------------------------------------------------------------------------------------
# drawing (one byte per pixel = the RGB332 value)
class Canvas:
    def __init__(self, w=W, h=H, fill=BG):
        self.w, self.h = w, h
        self.px = bytearray([fill]) * (w * h)
        self.glyph_cache = {}

    def rect(self, x, y, w, h, c):
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.w, x + w), min(self.h, y + h)
        if x1 <= x0:
            return
        row = bytes([c]) * (x1 - x0)
        for yy in range(y0, y1):
            o = yy * self.w
            self.px[o + x0:o + x1] = row

    def glyph(self, font, ch):
        font = BASEFONT.get(font, font)
        k = (font, ch)
        g = self.glyph_cache.get(k)
        if g is None:
            fw, fh, tab = FONTS[font]
            s = tab.get(SUBST.get(ch, ch)) or tab.get("?")
            nb = (fw + 7) // 8
            g = []
            for y in range(fh):
                v = int(s[y * 2 * nb:(y + 1) * 2 * nb], 16)
                g.append([x for x in range(fw) if v >> (nb * 8 - 1 - x) & 1])
            self.glyph_cache[k] = g
        return g

    def text(self, x, y, s, c, font="b6"):
        fw = ADVANCE.get(font) or FONTS[font][0]
        for i, ch in enumerate(s):
            for gy, xs in enumerate(self.glyph(font, ch)):
                yy = y + gy
                if 0 <= yy < self.h:
                    o = yy * self.w + x + i * fw
                    for gx in xs:
                        if 0 <= x + i * fw + gx < self.w:
                            self.px[o + gx] = c
        return x + len(s) * fw


BASEFONT = {"s5t": "s5"}     # 5x8 glyphs ...
ADVANCE = {"s5t": 4}         # ... 4 px apart (their right column is mostly blank): the last resort


def tw(s, font):
    if font in ADVANCE:
        return len(s) * ADVANCE[font] + (FONTS[BASEFONT[font]][0] - ADVANCE[font] if s else 0)
    return len(s) * FONTS[font][0]


def fh(font):
    return FONTS[BASEFONT.get(font, font)][1]


def wrap(words, width, font):
    lines, cur = [], ""
    for wd in words:
        t = (cur + " " + wd) if cur else wd
        if tw(t, font) <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    return lines


def glyph_bits(chargen, sc):
    """the 8 rows of screen code sc, or None when it is blank"""
    g = chargen[sc * 8:sc * 8 + 8] if chargen and len(chargen) >= sc * 8 + 8 else b""
    return g if len(g) == 8 and any(g) else None


def draw_glyph(cv, x, y, rows, scale, c):
    for gy, v in enumerate(rows):
        for gx in range(8):
            if v & (0x80 >> gx):
                cv.rect(x + gx * scale, y + gy * scale, scale, scale, c)


def draw_front(cv, info, name, kx, ky, kw, kh, zt, zb, m65, chargen, pet=None):
    """the MEGA65 key m65's front legends inside the zone zt..zb of a key: digit keys 1-8 the colours
    with CTRL (left) / MEGA (right), 9 / 0 RVS ON / OFF; other keys the PETSCII graphics with MEGA
    (left) / SHIFT (right), 16x16 when there is room (1 px apart at the least), else 8x8.
    pet: (plain, SHIFT, MEGA, CTRL) PETSCII codes instead of KEY_PETSCII[m65] (the X16: ALT for MEGA)"""
    glyphs, colours, rvs = [], [], []
    if pet is None:
        pet = KEY_PETSCII.get(m65) if m65 else None
    if not pet:
        return glyphs, colours, rvs
    if m65 and m65 in "0123456789" and len(pet) > 3:
        sy = zt + (zb - zt - SW) // 2
        for side, code in (("ctrl", pet[3]), ("mega", pet[2])):
            if code in COLCODE:
                sx = (kx + 2) & ~1 if side == "ctrl" else (kx + kw - 1 - SW) & ~1
                c = COLCODE[code]
                cv.rect(sx, sy, SW, SW, WHITE)
                cv.rect(sx + 1, sy + 1, SW - 2, SW - 2, INK)
                cv.rect(sx + 2, sy + 2, SW - 4, SW - 4, COL332[c])
                colours.append([side, code, c, sx, sy])
            elif side == "ctrl" and code in RVS:
                ty = zt + (zb - zt - 2 * fh("s6")) // 2
                for i, t in enumerate(RVS[code]):
                    cv.text(kx + 2, ty + i * fh("s6"), t, LIGHT, "s6")
                    rvs.append([kx + 2, ty + i * fh("s6"), t])
        if zb - zt < SW:
            info["overflow"].append(name + ":colours")
    if chargen:
        want = [("mega", pet[2])] + ([("shift", pet[1])] if pet[1] != pet[2] else [])
        want = [(side, p, screen_code(p)) for side, p in want]
        want = [(side, p, sc, glyph_bits(chargen, sc)) for side, p, sc in want if sc >= 0]
        want = [w for w in want if w[3]]
        if want:
            for sc_ in (2, 1):
                if zb - zt >= 8 * sc_ and kw - 2 >= 16 * sc_ + 1:
                    break
            else:
                sc_ = 0
                info["overflow"].append(name + ":graphics")
            if sc_:
                gy = zt + (zb - zt - 8 * sc_) // 2
                for side, p, sc, rows in want:
                    pad = max(0, min(2, (kw - 16 * sc_ - 1) // 2))     # >= 1 px between the two cells
                    gx = kx + pad if side == "mega" else kx + kw - pad - 8 * sc_
                    cv.rect(gx, gy, 8 * sc_, 8 * sc_, TILE)       # the character cell, as on a screen
                    draw_glyph(cv, gx, gy, rows, sc_, GREEN)
                    glyphs.append([side, p, sc, gx, gy, sc_])
    return glyphs, colours, rvs


def legend_lines(leg, inner):
    """(font, lines) for a legend: bold in one line, bold over two lines, then smaller fonts"""
    for font in ("b6", "s6", "s5", "s5t"):
        if tw(leg, font) <= inner:
            return font, [leg]
        lines = wrap(leg.split(), inner, font)
        if len(lines) <= 2 and all(tw(t, font) <= inner for t in lines):
            return font, lines
    return "s5t", [leg]


def pc_content(d, code, legend, mods):
    """what PC key `code` is on the picture: (kind, MEGA65 key for the front legends, legend, shifted)
    kind: dead (sends nothing), key (one MEGA65 key), line (RESTORE / CAPS LOCK / dedicated cursor key),
    combo (SHIFT + a key: shows what it types), other (any other combination, spelled out)"""
    e = d["keys"].get(code)
    if not e:
        return "dead", None, "", ""
    lines, names = e["lines"], e["keys"]
    for ln in ("UP", "LEFT", "RESTORE", "CAPS"):
        if ln in lines:
            return "line", ln, legend[ln][0], legend[ln][1]
    nonmod = [n for n in names if n not in mods]
    inmods = [n for n in names if n in mods]
    if len(nonmod) == 1 and not inmods:
        return "key", nonmod[0], legend[nonmod[0]][0], legend[nonmod[0]][1]
    if not nonmod and len(inmods) == 1:
        return "key", inmods[0], legend[inmods[0]][0], legend[inmods[0]][1]
    if len(nonmod) == 1 and set(inmods) <= {"LSHIFT", "RSHIFT"}:
        base = legend[nonmod[0]]
        return "combo", None, base[1] or base[0].split()[0], ""
    return "other", None, "+".join(names), ""


def header(cv, info, d, view, chargen):
    core = d["core"]
    title = "USB keyboard on the %s: %s" % (CORE_TITLE.get(core, "core %s" % core), VIEW_TITLE[view])
    if d.get("amiga_kbd"):
        title += " (mode %s)" % d["amiga_kbd"]
    y = MY
    cv.text(MX, y, title, WHITE, "b9")
    x = MX
    y += fh("b9") + 3
    if view == "mega65":
        cv.rect(x, y, 26, 12, YELLOW)
        cv.text(x + 4, y + 1, "PC", INK, "s6")
        x = cv.text(x + 30, y, "= PC key (no band: same key)", WHITE, "b6")
        cv.rect(x + 12, y, 26, 12, KEY_NONE)
        x = cv.text(x + 44, y, "= no PC key", GREY, "b6")
    else:
        x = cv.text(x, y, "Big: the MEGA65 key", WHITE, "b6")
        x = cv.text(x + 12, y, "Pause", YELLOW, "s6")
        x = cv.text(x + 6, y, "= PC name", WHITE, "b6")
        cv.rect(x + 12, y, 26, 12, KEY_NONE)
        x = cv.text(x + 44, y, "= sends nothing", GREY, "b6")
    info["graphics"] = bool(chargen)
    if chargen:
        sample = [glyph_bits(chargen, screen_code(KEY_PETSCII["A"][i])) for i in (2, 1)]
        if all(sample):
            draw_glyph(cv, x + 12, y + 2, sample[0], 1, GREEN)
            draw_glyph(cv, x + 24, y + 2, sample[1], 1, GREEN)
            x = cv.text(x + 36, y, "= MEGA / SHIFT" + (" graphics" if view == "mega65" else ""), GREEN, "b6")
    for i, c in enumerate((COL332[COLCODE[KEY_PETSCII["1"][3]]], COL332[COLCODE[KEY_PETSCII["1"][2]]])):
        sx = (x + 12 + i * 12) & ~1
        cv.rect(sx, y + 1, 10, 10, WHITE)
        cv.rect(sx + 1, y + 2, 8, 8, INK)
        cv.rect(sx + 2, y + 3, 6, 6, c)
    x = cv.text(x + 38, y, "= CTRL / MEGA" + (" colours" if view == "mega65" else ""), WHITE, "b6")
    info["legend_right"] = x
    if x > W - MX:
        info["overflow"].append("legend line")
    return y + fh("b6") + 8


def draw_mega65_view(cv, info, d, top, chargen):
    keys, where, missing = place(d)
    info["missing"] = missing
    unit = (W - 2 * MX) / 16.0
    pitch, kh, gap = 52, 49, 3
    for ri, row in enumerate(LAYOUT):
        u = 0.0
        ky = top + ri * pitch
        for name, leg, sh, w in row:
            kx, kw = MX + int(round(u * unit)), int(round((u + w) * unit)) - int(round(u * unit)) - gap
            u += w
            if not name:
                continue
            k = keys[name]
            reach = bool(k["show"] or k["same"])
            cv.rect(kx, ky, kw, kh, KEY if reach else KEY_NONE)
            inner = kw - 4
            leg = "".join(SUBST.get(c, c) for c in leg)
            lines = [leg] if tw(leg, "b6") <= inner else wrap(leg.split(), inner, "b6")
            for i, t in enumerate(lines):
                cv.text(kx + 2, ky + 1 + i * fh("b6"), t, WHITE if reach else GREY, "b6")
            if sh and tw(lines[0] + " " + sh, "b6") <= inner:
                cv.text(kx + kw - 2 - tw(sh, "b6"), ky + 1, sh, LIGHT if reach else GREY, "b6")
            # PC keys on a yellow band at the bottom: bold 6x13 in one line, else 6x10 in up to two
            # lines, else 5x8 in three
            labels = [t for _, _, t in k["show"]]
            band, pos, bh = None, [], 0
            if labels:
                for font, maxl in (("b6", 1), ("s6", 2), ("s5", 3)):
                    bl = wrap(labels, inner, font)
                    if len(bl) <= maxl and all(tw(t, font) <= inner for t in bl):
                        band = (font, bl)
                        break
                if band is None:
                    band = ("s5", wrap(labels, inner, "s5"))
                    info["overflow"].append(name)
                font, bl = band
                bh = len(bl) * fh(font) + 2
                if ky + kh - bh < ky + 1 + len(lines) * fh("b6"):
                    info["overflow"].append(name)
                cv.rect(kx, ky + kh - bh, kw, bh, YELLOW)
                for i, t in enumerate(bl):
                    tx, ty = kx + 2, ky + kh - bh + 1 + i * fh(font)
                    cv.text(tx, ty, t, INK, font)
                    pos.append([tx, ty, t, font])
            zt = ky + 1 + len(lines) * fh("b6") + 1               # between legend and band
            zb = (ky + kh - bh - 1) if pos else ky + kh - 1
            glyphs, colours, rvs = draw_front(cv, info, name, kx, ky, kw, kh, zt, zb, name, chargen)
            info["keys"][name] = {"rect": [kx, ky, kw, kh], "legend": leg, "reach": reach,
                                  "show": [[c, t] for _, c, t in k["show"]],
                                  "same": [[c, t] for _, c, t in k["same"]], "band": pos,
                                  "glyphs": glyphs, "colours": colours, "rvs": rvs}
    info["where"] = {str(c): t for c, t in where.items()}
    return top + len(LAYOUT) * pitch + 4


def draw_pc_view(cv, info, d, top, chargen):
    legend = {n: ("".join(SUBST.get(c, c) for c in leg), sh) for row in LAYOUT for n, leg, sh, w in row if n}
    mods = set(d["mods"])
    unit = (W - 2 * MX) / sum(w for _, w in PC_LAYOUT[0])
    pitch, kh, gap = 52, 49, 2
    used = set()
    info["pc"] = {}
    for ri, row in enumerate(PC_LAYOUT):
        u = 0.0
        ky = top + ri * pitch
        for kc, w in row:
            kx, kw = MX + int(round(u * unit)), int(round((u + w) * unit)) - int(round(u * unit)) - gap
            u += w
            if not kc:
                continue
            code = EVDEV[kc]
            kind, m65, leg, sh = pc_content(d, code, legend, mods)
            if m65:
                used.add(m65)
            cv.rect(kx, ky, kw, kh, KEY_NONE if kind == "dead" else KEY)
            inner = kw - 4
            name, sym, _ = pc_key(code)
            # the PC key's own name: only outside the letter / digit / punctuation block, and only
            # when it says something the legend does not
            show_name = kind == "dead" or (code not in MAIN_BLOCK and SAME.get(sym, sym).upper()
                                           not in (leg.upper(), (m65 or "").upper()))
            font, lines = legend_lines(leg, inner) if leg else ("b6", [])
            for i, t in enumerate(lines):
                cv.text(kx + 2, ky + 1 + i * fh(font), t, WHITE, font)
            lb = ky + 1 + max(1, len(lines)) * fh(font)
            sh_drawn = bool(sh) and len(lines) == 1 and tw(lines[0], font) + 4 + tw(sh, "b6") <= inner
            if sh_drawn:
                cv.text(kx + kw - 2 - tw(sh, "b6"), ky + 1, sh, LIGHT, "b6")
            npos = None
            if show_name:
                nfont = "s6" if tw(name, "s6") <= inner else "s5t"
                if not sh_drawn and len(lines) <= 1 and tw(lines[0] if lines else "", font) + 4 + tw(name, nfont) <= inner:
                    npos = [kx + kw - 2 - tw(name, nfont), ky + 2, name, nfont]       # top right
                else:
                    npos = [kx + kw - 2 - tw(name, nfont), ky + kh - 1 - fh(nfont), name, nfont]   # bottom right
                cv.text(npos[0], npos[1], name, YELLOW if kind != "dead" else GREY, nfont)
            zb = ky + kh - 1 - (fh(npos[3]) + 1 if npos and npos[1] > ky + 2 else 0)
            glyphs, colours, rvs = draw_front(cv, info, kc, kx, ky, kw, kh, lb + 1, zb, m65 if kind == "key" else None,
                                              chargen)
            if lb > ky + kh or (npos and npos[1] > ky + 2 and npos[1] < lb):
                info["overflow"].append(kc)
            info["pc"][kc] = {"code": code, "rect": [kx, ky, kw, kh], "kind": kind, "m65": m65, "legend": leg,
                              "sh": sh if sh_drawn else "", "font": font, "lines": lines, "name": npos,
                              "glyphs": glyphs, "colours": colours, "rvs": rvs}
    # the MEGA65 keys this keyboard does not reach (some only through PC keys it does not have)
    y = top + len(PC_LAYOUT) * pitch + 2
    reach_elsewhere = {}
    for code, e in d["keys"].items():
        if code not in EVDEV.values():
            for n in e["keys"] + e["lines"]:
                reach_elsewhere.setdefault(n, []).append(pc_key(code)[0])
    missing = [n for row in LAYOUT for n, _, _, _ in row if n and n not in used]
    x = cv.text(MX, y + 1, "Not on this keyboard:", GREY, "b6")
    info["unreached"] = []
    for n in missing:
        leg = legend[n][0]
        via = [v for v in reach_elsewhere.get(n, []) if not v.startswith("Kp")]
        t = leg + (" (PC %s)" % "/".join(via) if via else "")
        bw = tw(t, "b6") + 8
        cv.rect(x + 8, y, bw, 15, KEY_NONE if not via else KEY)
        cv.text(x + 12, y + 1, t, GREY if not via else WHITE, "b6")
        info["unreached"].append(t)
        x += 8 + bw
    if x > W - MX:
        info["overflow"].append("unreached line")
    return y + 15 + 4


def draw_hotkeys(cv, info, d, slot1, x0, y, width):
    """the Ctrl+Alt hotkeys (SYSTEM_KEYS) in two columns from (x0, y); returns the y below them"""
    cv.text(x0, y, "Hold Ctrl+Alt and press:", WHITE, "b7")
    y += fh("b7") + 3
    hk = []
    jm = [h for h in d["hotkeys"] if h["action"].startswith("jtagmain ")]
    for h in d["hotkeys"]:
        label = pc_key(h["code"])[0]
        if h["action"].startswith("jtagmain "):     # F3..F8: one line for the group
            if h is not jm[0]:
                continue
            label = "%s-%s" % (label, pc_key(jm[-1]["code"])[0])
            h = dict(h, fired=all(j["fired"] for j in jm))
        text = (d.get("own_hdmi") and ACTION_TEXT_OWN.get(h["action"])
                or ACTION_TEXT_CORE.get(d["core"], {}).get(h["action"]) or ACTION_TEXT.get(h["action"], h["action"]))
        text = text.format(slot1={"c64": "C64", "amiga": "Amiga", "x16": "X16"}.get(slot1, slot1))
        if h["linux_view"]:
            text += " (also in Linux)"
        if not h["fired"]:
            text += " (DOES NOT FIRE)"
        hk.append((label, text))
        info["hotkeys"].append([h["code"], label, text])
    colw = width // 2
    for i, (label, text) in enumerate(hk):
        cx, cy = x0 + (i % 2) * colw, y + (i // 2) * 16
        bw = max(30, tw(label, "s6") + 6)
        cv.rect(cx, cy, bw, 13, YELLOW)
        cv.text(cx + 3, cy + 2, label, INK, "s6")
        cv.text(cx + bw + 6, cy, text, WHITE, "b6")
        if cx + bw + 6 + tw(text, "b6") > x0 + (i % 2 + 1) * colw - (6 if i % 2 == 0 else 0):
            info["overflow"].append("hotkey " + label)
    return y + ((len(hk) + 1) // 2) * 16 + 4


def render(d, slot1="c64", chargen=None, view="pc", order=None):
    """the picture (Canvas) and a description of what was drawn where (for --dump / tests).
    chargen: the MEGA65's upper-case / graphics set (2 KB) for the PETSCII graphics, or None.
    view: pc | mega65; order: the views in the order Ctrl+Alt+K steps through them (for the note)"""
    if d["core"] == X16_CORE:
        return render_x16(d, slot1, chargen, view, order)
    cv = Canvas()
    info = {"core": d["core"], "view": view, "keys": {}, "missing": [], "overflow": [], "notes": [], "hotkeys": []}
    if d["core"] != 1:
        chargen = None                    # KEY_PETSCII and the monitor are the MEGA65 core's
    core = d["core"]
    top = header(cv, info, d, view, chargen)
    if view == "pc":
        y = draw_pc_view(cv, info, d, top, chargen)
        keys = None
    else:
        y = draw_mega65_view(cv, info, d, top, chargen)
        keys = place(d)[0]

    # ---- below the keyboard: hotkeys (Ctrl+Alt+key) and notes
    y = draw_hotkeys(cv, info, d, slot1, MX, y, W - 2 * MX)
    notes = []
    caps = [c for c, e in d["keys"].items() if "CAPS" in e["lines"]]
    if caps and all("CAPS" in d["keys"][c]["latching"] for c in caps):
        notes.append("%s latches CAPS LOCK: press it again to release" % "/".join(pc_key(c)[0] for c in caps))
    if keys is not None:
        hidden_kp = sorted({pc_key(c)[1] for k in keys.values() for kp, c, _ in k["same"] if kp},
                           key=lambda s: ("0123456789+-*/.Enter".find(s[0]), s))
        if hidden_kp:
            notes.append("Keypad %s: the same MEGA65 keys" % " ".join(hidden_kp))
    notes += CORE_NOTES.get(core, [])
    rk = d.get("reset_keys")
    if core == 1 and rk and rk["fired"]:
        # HYPPO opens the utility menu when ALT or both SHIFTs are held at a reset (core behaviour);
        # which of them a USB keyboard can hold through Ctrl+Alt+<reset key> is derived
        how = "hold %s, press Ctrl+Alt+%s" % ("ALT (or both SHIFTs)" if rk["alt"] else "both SHIFTs" if
                                             rk["shifts"] else "?", pc_key(rk["code"])[0])
        notes.append("Utility menu = ALT or both SHIFTs held at a reset: %s%s" % (
            how, "  (or: m65ctl utilmenu)" if d.get("utilmenu_cmd") else ""))
    if view == "mega65":
        notes.append("PC key names: US layout (the key in that position)")
    UTIL = "Utility menu"
    if any(h["action"] == "kbdmap" for h in d["hotkeys"]):
        kb = [pc_key(h["code"])[0] for h in d["hotkeys"] if h["action"] == "kbdmap"][0]
        anyk = " or any other key (not sent)" if d.get("any_key_closes") else ""
        order = list(order or [view])
        if d.get("views") and len(order) > 1 and order[0] == view:
            notes.append("Ctrl+Alt+%s: the %s picture;  %s: %s" % (
                kb, VIEW_NAME[order[1]], "any other key (not sent)" if anyk else "Ctrl+Alt+%s again" % kb,
                "map off" if d.get("own_hdmi") else "back to the MEGA65"))
        else:
            notes.append("%s: Ctrl+Alt+%s%s" % ("Map off" if d.get("own_hdmi") else "Back to the MEGA65",
                                               kb, anyk))
    for t in notes:
        if y + fh("b6") > H - MY:
            info["overflow"].append("notes")
            break
        cv.text(MX, y, t, GREY if t in CORE_NOTES.get(core, []) or t.startswith(UTIL) else LIGHT, "b6")
        info["notes"].append(t)
        y += fh("b6") + 1
    info["bottom"] = y
    if y > H - MY:
        info["overflow"].append("bottom")
    return cv, info


# ------------------------------------------------------------------------------------------------
# the X16 core (core id 5): a PC keyboard.  m65input sends each key as an IBM System/2 key number
# (m65x16.EVDEV_IBM, derived through InputHub like the other cores); the X16 KERNAL decodes it with
# the keymap tables of its ROM (read at run time, below) and with a few keys handled in its code.
X16_CORE = 5
X16_WIN = (40, 48, 640, 480)     # what the X16 core shows of the 720x576 Linux picture: its 640x480 frame
X16_MX, X16_MY = 6, 6            # margin inside that window
X16_UNIT, X16_GAP = 36, 1        # main-block key unit and the gap between keys (1-unit key: 35 px)
X16_LAYOUT = "ABC/X16"           # the KERNAL's first keymap = its default (keymap/keymap.s)
# where things are in the 256 KB ROM (x16-rom inc/banks.inc, cfg/keymap-x16.cfgtpl, cfg/charset-x16.cfgtpl):
# bank 1 = keymaps: at $C000 16-byte entries (14-byte name, 0 = end; address of an LZSA2 block); bank 6 =
# character sets, the first ($C000) the PETSCII upper-case / graphics set (128 x 8 bytes)
X16_ROM_SIZE, X16_BANK = 0x40000, 0x4000
X16_BANK_KEYBD, X16_BANK_CHARSET = 1, 6
X16_KEYMAP_LEN = 11 * 128 + 16 + 224 + 14       # 11 tables, CAPS bits, dead keys, name (ps2kbd.s KEYMAP)
X16_LETTERS = (set(range(0x11, 0x1B)) | set(range(0x1F, 0x28)) | set(range(0x2E, 0x35)))   # IBM Q..P A..L Z..M
# modifier keys and their shflag bits (kernal/drivers/x16/ps2kbd.s modifier_key_codes / _shift_states);
# a table is chosen by the shflag value (PETSCII mode): 0 plain, 1 SHIFT, 2 ALT (the C64's C= key),
# 4 CTRL, 6 CTRL+ALT (= AltGr)
X16_MODIFIERS = {0x2C: 1, 0x3C: 2, 0x3A: 4, 0x3B: 8, 0x39: 1, 0x3E: 6, 0x40: 4, 0x3F: 8, 0x7D: 32}
X16_MOD_TEXT = {1: ("SHIFT", ""), 2: ("ALT", "C="), 4: ("CTRL", ""), 8: ("WIN", ""), 6: ("ALT GR", ""),
                32: ("40/80", "")}
X16_CAPS, X16_NUMLOCK, X16_PAUSE = 0x1E, 0x5A, 0x7E   # handled in ps2kbd.s's code, not by the tables
X16_KEYPAD = [0x5B, 0x5C, 0x5D, 0x5F, 0x60, 0x61, 0x62, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6A, 0x6C]
# the keys every layout gets regardless of the .klc file (keymap/klc_to_asm.py "stamp in ..."): only used
# when the ROM cannot be read.  IBM key -> (plain, SHIFT) PETSCII; then CTRL / ALT on the digits
X16_STAMPS = {0x0F: (0x14, 0x94), 0x10: (0x09, 0x18), 0x2B: (0x0D, 0x8D), 0x3D: (0x20, 0xA0), 0x50: (0x13, 0x93),
              0x51: (0x04, 0x84), 0x53: (0x91, 0x91), 0x54: (0x11, 0x11), 0x4F: (0x9D, 0x9D), 0x59: (0x1D, 0x1D),
              0x55: (0x82, 0x82), 0x56: (0x02, 0x02), 0x4B: (0x94, 0x94), 0x4C: (0x19, 0x19), 0x7E: (0x03, 0x03),
              0x6E: (0x1B, 0x1B), 0x41: (0x06, 0x06), 0x70: (0x85, 0x85), 0x71: (0x89, 0x89), 0x72: (0x86, 0x86),
              0x73: (0x8A, 0x8A), 0x74: (0x87, 0x87), 0x75: (0x8B, 0x8B), 0x76: (0x88, 0x88), 0x77: (0x8C, 0x8C),
              0x78: (0x10, 0x10), 0x79: (0x15, 0x15), 0x7A: (0x16, 0x16), 0x7B: (0x17, 0x17)}
X16_STAMP_CTRL = dict(zip(range(2, 12), (0x90, 0x05, 0x1C, 0x9F, 0x9C, 0x1E, 0x1F, 0x9E, 0x12, 0x92)))
X16_STAMP_ALT = dict(zip(range(2, 10), (0x81, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9A, 0x9B)))
# PETSCII codes as key legends (the X16 Programmer's Reference Guide's names, shortened)
X16_CODE_TEXT = {0x03: "STOP", 0x83: "RUN", 0x0D: "RETURN", 0x14: "DEL", 0x94: "INST", 0x13: "HOME", 0x93: "CLR",
                 0x09: "TAB", 0x1B: "ESC", 0x04: "END", 0x91: "↑", 0x11: "↓", 0x9D: "←", 0x1D: "→",
                 0x82: "PG UP", 0x02: "PG DN", 0x19: "FWD DEL", 0x06: "MENU", 0x85: "F1", 0x89: "F2",
                 0x86: "F3", 0x8A: "F4", 0x87: "F5", 0x8B: "F6", 0x88: "F7", 0x8C: "F8", 0x10: "F9", 0x15: "F10",
                 0x16: "F11", 0x17: "F12"}
X16_CHAR = {0x5C: "£", 0x5E: "↑", 0x5F: "←"}
X16_SHIFT_SHOWN = {0x94, 0x93, 0x83}            # shifted control codes worth a legend (INST, CLR, RUN)
# the screen editor's F-key texts (kernal/cbm/editor.s fkeydtb, shortened; tests compare): F1 LIST:, F2
# SAVE"@:, F3 LOAD ", F4 SCREEN -1 (40/80), F5 RUN:, F6 MONITOR, F7 DOS"$, F8 DOS"
X16_FKEY = {0x85: "LIST", 0x89: "SAVE", 0x86: "LOAD", 0x8A: "40/80", 0x87: "RUN", 0x8B: "MON", 0x88: "DIR",
            0x8C: "DOS"}
# keyboard joystick 0 (kernal/drivers/x16/joystick.s intab0/1 -> outtab0/1): IBM key -> SNES button
X16_JOY = [(0x59, "RIGHT"), (0x4F, "LEFT"), (0x54, "DOWN"), (0x53, "UP"), (0x2B, "START"), (0x2C, "SELECT"),
           (0x1F, "Y"), (0x2E, "B"), (0x3C, "B"), (0x30, "R"), (0x21, "L"), (0x20, "X"), (0x2F, "A"), (0x3A, "A")]
ACTION_TEXT_CORE = {X16_CORE: {"view toggle": "Linux <-> X16 picture"}}


def lzsa2(src, pos=0):
    """a raw LZSA2 block (the KERNAL's memory_decompress, kernal/lzsa.s) from src[pos:] -> bytes"""
    out, p, nib = bytearray(), [pos], []

    def byte():
        p[0] += 1
        return src[p[0] - 1]

    def nibble():
        if nib:
            return nib.pop()
        v = byte()
        nib.append(v & 15)
        return v >> 4
    off = 0
    while True:
        tok = byte()
        lit = tok >> 3 & 3
        if lit == 3:
            lit = 3 + nibble()
            if lit == 18:
                lit = 18 + byte()
                if lit == 18 + 239:
                    lit = byte() | byte() << 8
        out += src[p[0]:p[0] + lit]
        p[0] += lit
        xyz, z = tok >> 5, (tok >> 5 & 1) ^ 1
        if xyz < 2:
            off = 0xFFE0 | nibble() << 1 | z
        elif xyz < 4:
            off = 0xFE00 | z << 8 | byte()
        elif xyz < 6:
            off = ((0xE000 | nibble() << 9 | z << 8) - 512 + byte()) & 0xFFFF
        elif xyz == 6:
            off = byte() << 8
            off |= byte()
        ml = (tok & 7) + 2
        if ml == 9:
            ml += nibble()
            if ml == 24:
                b = byte()
                if b == 232:
                    return bytes(out)
                ml = byte() | byte() << 8 if b == 233 else 24 + b
        s = len(out) - (0x10000 - off)
        if s < 0:
            raise ValueError("LZSA2 offset before the start")
        for i in range(ml):
            out.append(out[s + i])


def load_x16_rom(path, layout=X16_LAYOUT):
    """{"charset": the upper-case / graphics set (1 KB), "tables": {shflag: 128 bytes}, "caps": 16 bytes,
    "layout": name, "layouts": [names]} from the X16 ROM file, or None.  Nothing of it is kept."""
    try:
        with open(path, "rb") as f:
            rom = f.read(X16_ROM_SIZE + 1)
    except OSError as e:
        sys.stderr.write("m65kbdmap: no X16 ROM (%s): map without the X16 keymap and graphics\n" % e)
        return None
    if len(rom) != X16_ROM_SIZE:
        sys.stderr.write("m65kbdmap: %s: %d bytes, not an X16 ROM: map without the X16 keymap and graphics\n"
                         % (path, len(rom)))
        return None
    out = {"path": path, "layouts": []}
    cs = rom[X16_BANK_CHARSET * X16_BANK:X16_BANK_CHARSET * X16_BANK + 1024]
    if glyph_bits(cs, 1) and glyph_bits(cs, 0x40) and not glyph_bits(cs, 0x20):    # A, the - line; space blank
        out["charset"] = cs
    bank = rom[X16_BANK_KEYBD * X16_BANK:(X16_BANK_KEYBD + 1) * X16_BANK]
    for i in range(32):
        e = bank[16 * i:16 * i + 16]
        if not e[0]:
            break
        name = e[:14].split(b"\0")[0].decode("latin-1")
        out["layouts"].append(name)
        if name != layout:
            continue
        try:
            data = lzsa2(bank, (e[14] | e[15] << 8) - 0xC000)
        except (IndexError, ValueError):
            data = b""
        tabs = {data[128 * k]: data[128 * k:128 * k + 128] for k in range(11)
                if len(data) == X16_KEYMAP_LEN and data[128 * k] != 0xFF}
        if data[-14:].split(b"\0")[0] == e[:14].split(b"\0")[0] and 0 in tabs and 1 in tabs:
            out.update(tables=tabs, caps=data[11 * 128:11 * 128 + 16], layout=name)
    if "tables" not in out:
        sys.stderr.write("m65kbdmap: %s: keymap %s not found: US caps, layout-independent X16 keys only\n"
                         % (path, layout))
    if "charset" not in out:
        sys.stderr.write("m65kbdmap: %s: no PETSCII character set in bank %d: map without the graphics\n"
                         % (path, X16_BANK_CHARSET))
    return out if ("tables" in out or "charset" in out) else None


def x16_text(p):
    """PETSCII code p as a key legend: a word, a character, or None (graphics: drawn as a glyph)"""
    if p in X16_CODE_TEXT:
        return X16_CODE_TEXT[p]
    if 0x21 <= p <= 0x5F:
        return X16_CHAR.get(p, chr(p))
    return None


def x16_caps_letters(rom):
    """True when the keymap's CAPS bits are exactly the 26 letters (CAPS LOCK = SHIFT for them)"""
    caps = rom.get("caps") if rom else None
    if not caps:
        return False
    on = {k for k in range(128) if caps[k >> 3] & (0x80 >> (k & 7))}
    return on == X16_LETTERS


def x16_key(d, code, rom):
    """what the X16 makes of PC key `code`: {"kind": dead (m65input sends nothing) | none (the KERNAL types
    nothing) | mod | key | us (no keymap: the US cap), "ibm", "legend", "sub" (second legend), "pet":
    (plain, SHIFT, ALT, CTRL) PETSCII or None}"""
    e = d["keys"].get(code) or {}
    ibm = [k for k in e.get("ibm", []) if k < 0x80]
    c = {"kind": "dead", "ibm": None, "legend": "", "sub": "", "pet": None}
    if not ibm:
        return c
    k = c["ibm"] = ibm[0]
    tabs = rom.get("tables") if rom else None
    if k in X16_MODIFIERS:
        c["kind"] = "mod"
        c["legend"], c["sub"] = X16_MOD_TEXT[X16_MODIFIERS[k]]
        return c
    if k == X16_CAPS:
        c.update(kind="mod", legend="CAPS LOCK")
        return c
    if k == X16_NUMLOCK:
        c.update(kind="mod", legend="NUM LOCK")
        return c
    if k == X16_PAUSE:                 # STOP; with SHIFT RUN (ps2kbd.s is_reg_key)
        c.update(kind="key", legend=X16_CODE_TEXT[0x03], sub=X16_CODE_TEXT[0x83], pet=(0x03, 0x83, 0, 0))
        return c
    if tabs:
        pet = tuple(tabs[t][k] if t in tabs else 0 for t in (0, 1, 2, 4))
    elif k in X16_STAMPS:
        pet = X16_STAMPS[k] + (0, 0)
    elif k in X16_STAMP_CTRL:
        pet = (0, 0, X16_STAMP_ALT.get(k, 0), X16_STAMP_CTRL[k])
    else:
        pet = None
    if pet is not None and not any(pet):
        c["kind"] = "none"
        return c
    c["kind"], c["pet"] = "key", pet
    if pet is None or not tabs and not pet[0]:
        c.update(kind="us", legend=pc_key(code)[0])
        return c
    c["legend"] = "" if pet[0] == 0x20 else (x16_text(pet[0]) or "")
    if pet[0] in X16_FKEY:
        c["sub"] = X16_FKEY[pet[0]]
    elif pet[1] != pet[0] and (pet[1] in X16_SHIFT_SHOWN or 0x21 <= pet[1] <= 0x5F):
        c["sub"] = x16_text(pet[1])
    return c


def _norm(t):
    return t.upper().replace(" ", "")


def render_x16(d, slot1="x16", rom=None, view="pc", order=None):
    """the X16 core's picture: a PC keyboard with what the X16 types on each key, inside X16_WIN"""
    cv = Canvas()
    ox, oy, ow, oh = X16_WIN
    x0, x1, ybot = ox + X16_MX, ox + ow - X16_MX, oy + oh - X16_MY
    tabs = rom.get("tables") if rom else None
    charset = rom.get("charset") if rom else None
    info = {"core": d["core"], "view": view, "keys": {}, "missing": [], "overflow": [], "notes": [], "hotkeys": [],
            "pc": {}, "window": list(X16_WIN), "layout": rom.get("layout") if tabs else None,
            "graphics": bool(charset), "keymap": bool(tabs)}
    y = oy + X16_MY
    cv.text(x0, y, "USB keyboard on the X16 core: what each PC key types", WHITE, "b9")
    tag = ("keymap %s" % rom["layout"]) if tabs else "no X16 ROM: US caps"
    cv.text(x1 - tw(tag, "s6"), y + 4, tag, GREY, "s6")
    y += fh("b9") + 3
    # the legend line
    x = cv.text(x0, y, "Big: the X16 key", WHITE, "b6")
    x = cv.text(x + 10, y, "Pause", YELLOW, "s6")
    x = cv.text(x + 6, y, "= PC name", WHITE, "b6")
    cv.rect(x + 10, y, 22, 12, KEY_NONE)
    x = cv.text(x + 38, y, "= types nothing", GREY, "b6")
    a = x16_key(d, EVDEV["KeyA"], rom)["pet"] or (0, 0, 0, 0)
    sample = [glyph_bits(charset, screen_code(a[i])) for i in (2, 1)] if charset else []
    if sample and all(sample):
        draw_glyph(cv, x + 10, y + 2, sample[0], 1, GREEN)
        draw_glyph(cv, x + 21, y + 2, sample[1], 1, GREEN)
        x = cv.text(x + 33, y, "= ALT / SHIFT", GREEN, "b6")
    one = x16_key(d, EVDEV["Digit1"], rom)["pet"] or (0, 0, 0, 0)
    if one[3] in COLCODE and one[2] in COLCODE:
        for i, p in enumerate((one[3], one[2])):
            sx = (x + 10 + i * 12) & ~1
            cv.rect(sx, y + 1, 10, 10, WHITE)
            cv.rect(sx + 1, y + 2, 8, 8, INK)
            cv.rect(sx + 2, y + 3, 6, 6, COL332[COLCODE[p]])
        x = cv.text(x + 36, y, "= CTRL / ALT", WHITE, "b6")
    info["legend_right"] = x
    if x > x1:
        info["overflow"].append("legend line")
    y += fh("b6") + 6

    # the keyboard: the main block (15 units) gets X16_UNIT per unit, so that a 1-unit key carries two 16x16
    # glyphs 1 px apart; the cursor / navigation block (3.25 units) the rest of the width
    total = sum(w for _, w in PC_LAYOUT[0])
    unit2 = (x1 - x0 - 15 * X16_UNIT) / (total - 15)

    def kxpos(u):
        return x0 + int(round(u * X16_UNIT if u <= 15 else 15 * X16_UNIT + (u - 15) * unit2))
    kh, gap, pitch = 38, X16_GAP, 41
    top = y
    for ri, row in enumerate(PC_LAYOUT):
        u = 0.0
        ky = top + ri * pitch + (5 if ri else 0)          # the F-key row a little apart, as on the keyboard
        for kc, w in row:
            kx = kxpos(u)
            kw = kxpos(u + w) - kx - gap
            u += w
            if not kc:
                continue
            code = EVDEV[kc]
            c = x16_key(d, code, rom)
            kind = c["kind"]
            name, sym, _ = pc_key(code)
            dark = kind in ("dead", "none")
            cv.rect(kx, ky, kw, kh, KEY_NONE if dark else KEY)
            inner = kw - 2
            leg = name if dark else c["legend"]
            font, lines = legend_lines(leg, inner) if leg else ("b6", [])
            col = GREY if dark else WHITE
            for i, t in enumerate(lines):
                cv.text(kx + 1, ky + 1 + i * fh(font), t, col, font)
            lb = ky + 1 + max(1, len(lines)) * fh(font)
            sub, spos = c["sub"], None
            if sub:
                if len(lines) == 1 and tw(lines[0], font) + 4 + tw(sub, "b6") <= inner:
                    spos = [kx + kw - 1 - tw(sub, "b6"), ky + 1, sub, "b6"]
                else:
                    sf = "b6" if tw(sub, "b6") <= inner else "s6" if tw(sub, "s6") <= inner else "s5t"
                    spos = [kx + 1, lb, sub, sf]
                    lb += fh(sf)
                cv.text(spos[0], spos[1], sub, LIGHT, spos[3])
            npos = None
            if not dark and code not in MAIN_BLOCK and not (c["pet"] and c["pet"][0] == 0x20) \
                    and not (_norm(leg).startswith(_norm(sym)) or
                                                            _norm(SAME.get(sym, sym)) == _norm(leg)):
                nfont = "s6" if tw(name, "s6") <= inner else "s5t"
                npos = [kx + kw - 1 - tw(name, nfont), ky + kh - 1 - fh(nfont), name, nfont]
                cv.text(npos[0], npos[1], name, YELLOW, nfont)
                if npos[1] < lb:
                    info["overflow"].append(kc)
            zb = ky + kh - 1 - (fh(npos[3]) + 1 if npos else 0)
            glyphs, colours, rvs = [], [], []
            if kind in ("key", "us") and c["pet"]:
                digit = c["legend"] if c["legend"] in tuple("0123456789") else "-"
                glyphs, colours, rvs = draw_front(cv, info, kc, kx, ky, kw, kh, lb + 1, zb, digit, charset,
                                                  pet=c["pet"])
            if lb > ky + kh:
                info["overflow"].append(kc)
            info["pc"][kc] = {"code": code, "ibm": c["ibm"], "rect": [kx, ky, kw, kh], "kind": kind,
                              "legend": leg, "font": font, "lines": lines, "sub": spos, "name": npos,
                              "pet": list(c["pet"]) if c["pet"] else None,
                              "glyphs": glyphs, "colours": colours, "rvs": rvs}
    y = top + len(PC_LAYOUT) * pitch + 5 + 2

    # ---- the X16's own rules (its KERNAL), then the hotkeys
    notes = ["ALT = the C64's C= key: ALT / SHIFT + key = left / right graphic;  ALT+SHIFT: upper / lower case"]
    n2 = "CTRL / ALT + 1-8: the colours;  CTRL+9 / 0: reverse on / off"
    if x16_caps_letters(rom):
        n2 += ";  CAPS LOCK: letters as with SHIFT"
    notes.append(n2)
    notes.append("F1-F8: editor shortcuts;  SHIFT+STOP: load and run the first file;  SHIFT+40/80: next video "
                 "output")
    if tabs and all(len({tabs[t][k] for t in tabs if t < 0x80}) == 1 for k in X16_KEYPAD):
        notes.append("Keypad: the same characters as the main keys;  NUM LOCK: only its light")
    ibm_pc = {}
    for code, e in sorted(d["keys"].items()):
        for k in e.get("ibm", []):
            if k < 0x80 and code in EVDEV.values():
                ibm_pc.setdefault(k, {29: "LCtrl", 42: "LShift", 56: "LAlt"}.get(code, pc_key(code)[0]))
    joy = {}
    for k, b in X16_JOY:
        if k in ibm_pc:
            joy.setdefault(b, []).append(ibm_pc[k])
    if joy:
        arrows = all(b in joy for b in ("UP", "DOWN", "LEFT", "RIGHT"))
        parts = (["cursor keys"] if arrows else []) + ["%s=%s" % ("/".join(joy[b]), b) for b in
                                                       ("A", "B", "X", "Y", "L", "R", "START", "SELECT")
                                                       + (() if arrows else ("UP", "DOWN", "LEFT", "RIGHT"))
                                                       if b in joy]
        notes.append("Keyboard joystick 0: " + ", ".join(parts))
    # the notes are in the order of importance: the last ones go when the hotkeys need the room
    lines = [wrap(t.split(" "), x1 - x0, "b6") for t in notes]
    nhot = len([h for h in d["hotkeys"] if h["action"] in ("jtagmain 1",) or not h["action"].startswith("jtagmain ")])
    need = fh("b7") + 3 + ((nhot + 1) // 2) * 16 + 4 + (fh("b6") + 1) * 1 + 4
    while lines and y + sum(len(ls) for ls in lines) * (fh("b6") + 1) + need > ybot:
        info.setdefault("notes_dropped", []).append(" ".join(lines.pop()))
    for ls in lines:
        for ln in ls:
            cv.text(x0, y, ln, LIGHT, "b6")
            info["notes"].append(ln)
            y += fh("b6") + 1
    y += 4
    y = draw_hotkeys(cv, info, d, slot1, x0, y, x1 - x0)
    if any(h["action"] == "kbdmap" for h in d["hotkeys"]):
        kb = [pc_key(h["code"])[0] for h in d["hotkeys"] if h["action"] == "kbdmap"][0]
        anyk = d.get("any_key_closes")
        order = list(order or [view])
        first = d.get("views") and len(order) > 1 and order[0] == view
        back = "Map off" if d.get("own_hdmi") else "Back to the X16"
        if first:
            t = back + (": any other key (not sent)" if anyk else ": Ctrl+Alt+%s twice" % kb)
        else:
            t = "%s: Ctrl+Alt+%s%s" % (back, kb, " or any other key (not sent)" if anyk else "")
        cv.text(x0, y, t, LIGHT, "b6")
        info["notes"].append(t)
        y += fh("b6") + 1
    info["bottom"] = y
    if y > ybot:
        info["overflow"].append("bottom")
    return cv, info


# ------------------------------------------------------------------------------------------------
# output
def exp3(v):
    return (v << 5 | v << 2 | v >> 1) & 0xFF


def exp2(v):
    return v * 0x55


def rgb_of(c):
    """the colour linux_fb shows for RGB332 value c (its exp3/exp2 bit replication)"""
    return exp3(c >> 5), exp3(c >> 2 & 7), exp2(c & 3)


def centre_of(c):
    """the colour to put into the Rockchip's framebuffer for RGB332 value c: the middle of its bin,
    so the BT.656 YCbCr round trip (a few counts) cannot move it into the next bin"""
    return (c >> 5) * 32 + 16, (c >> 2 & 7) * 32 + 16, (c & 3) * 64 + 32


def to_rgb(px, colour=rgb_of):
    tab = [colour(c) for c in range(256)]
    out = bytearray(len(px) * 3)
    for ch in range(3):
        out[ch::3] = px.translate(bytes(t[ch] for t in tab))
    return out


def simulate_hdmi(px, w=W):
    """RGB (bin centres, as written to the framebuffer) -> BT.601 limited YCbCr, chroma averaged per
    pixel pair (4:2:2) -> bt656_video.v's integer conversion -> RGB332 (linux_fb) -> shown RGB"""
    rgb = to_rgb(px, centre_of)
    out = bytearray(len(px))
    n = len(px)

    def ycc(i):
        r, g, b = rgb[3 * i], rgb[3 * i + 1], rgb[3 * i + 2]
        return (16 + (65.481 * r + 128.553 * g + 24.966 * b) / 255,
                128 + (-37.797 * r - 74.203 * g + 112.0 * b) / 255,
                128 + (112.0 * r - 93.786 * g - 18.214 * b) / 255)
    clip = lambda v: 0 if v < 0 else 255 if v > 255 else v
    for i in range(0, n - 1, 2):
        y0, cb0, cr0 = ycc(i)
        y1, cb1, cr1 = ycc(i + 1)
        cb, cr = int(round((cb0 + cb1) / 2)), int(round((cr0 + cr1) / 2))
        for j, yy in ((i, y0), (i + 1, y1)):
            yc, cbc, crc = int(round(yy)) - 16, cb - 128, cr - 128
            r = clip((298 * yc + 409 * crc + 128) >> 8)
            g = clip((298 * yc - 100 * cbc - 208 * crc + 128) >> 8)
            b = clip((298 * yc + 516 * cbc + 128) >> 8)
            out[j] = (r >> 5) << 5 | (g >> 5) << 2 | b >> 6
    return out


def crop(px, win, w=W):
    """the window (x, y, w, h) of a picture w pixels wide"""
    x, y, cw, ch = win
    if (x, y, cw) == (0, 0, w):
        return px[:cw * ch]
    return b"".join(bytes(px[(y + r) * w + x:(y + r) * w + x + cw]) for r in range(ch))


def write_png(path, rgb, w=W, h=H):
    raw = b"".join(b"\0" + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))

    def chunk(t, data):
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def write_ppm(path, rgb, w=W, h=H):
    with open(path, "wb") as f:
        f.write(b"P6 %d %d 255\n" % (w, h) + bytes(rgb))


# ---- framebuffer + console
FBIOGET_VSCREENINFO = 0x4600
KDGETMODE, KDSETMODE, KD_TEXT, KD_GRAPHICS = 0x4B3B, 0x4B3A, 0, 1


class Framebuffer:
    def __init__(self, path, geom=None):
        self.f = open(path, "r+b", buffering=0)
        if geom:                          # a plain file standing in for the device (tests): WxHx32
            self.xres, self.yres, self.bpp = (int(v) for v in geom.split("x"))
            self.xoff = self.yoff = 0
            self.red, self.green, self.blue = (16, 8, 0), (8, 8, 0), (0, 8, 0)
            self.stride = self.xres * self.bpp // 8
        else:
            v = fcntl.ioctl(self.f, FBIOGET_VSCREENINFO, b"\0" * 160)
            (self.xres, self.yres, _, _, self.xoff, self.yoff, self.bpp, _) = struct.unpack_from("8I", v, 0)
            self.red, self.green, self.blue = (struct.unpack_from("3I", v, o) for o in (32, 44, 56))
            try:
                self.stride = int(open("/sys/class/graphics/%s/stride" % os.path.basename(path)).read())
            except (OSError, ValueError):
                self.stride = self.xres * self.bpp // 8
        self.base = self.yoff * self.stride + self.xoff * self.bpp // 8
        self.size = self.yres * self.stride

    def read(self):
        self.f.seek(self.base)
        return self.f.read(self.size)

    def write_raw(self, data):
        self.f.seek(self.base)
        self.f.write(data)

    def frame(self, px, w=W, h=H, center=False):
        """the picture in the framebuffer's own pixel format (top-left, or centred in a larger
        framebuffer; cropped / padded)"""
        bypp = self.bpp // 8
        tab = []
        for c in range(256):
            r, g, b = centre_of(c)
            v = 0
            for val, (off, ln, _) in ((r, self.red), (g, self.green), (b, self.blue)):
                v |= (val >> (8 - ln)) << off
            tab.append(v.to_bytes(bypp, "little"))
        line = bytearray(self.stride)
        out = bytearray()
        cw = min(w, self.xres)
        x0 = (self.xres - cw) // 2 * bypp if center else 0
        y0 = max(0, self.yres - h) // 2 if center else 0
        out += bytes(y0 * self.stride)
        planes = [px.translate(bytes(t[i] for t in tab)) for i in range(bypp)]
        for y in range(min(h, self.yres - y0)):
            row = bytearray(cw * bypp)
            for i in range(bypp):
                row[i::bypp] = planes[i][y * w:y * w + cw]
            line[x0:x0 + len(row)] = row
            out += line
        out += bytes(self.size - len(out))
        return bytes(out)


class Console:
    """the foreground virtual console in graphics mode while the picture is up (fbcon neither draws
    text nor the cursor), back to its mode afterwards (KD_TEXT makes the kernel redraw it)"""
    def __init__(self):
        self.fd, self.mode = None, None
        try:
            self.fd = os.open("/dev/tty0", os.O_RDWR | os.O_NOCTTY)
            self.mode = struct.unpack("i", fcntl.ioctl(self.fd, KDGETMODE, b"\0" * 4))[0]
            if self.mode == KD_TEXT:
                fcntl.ioctl(self.fd, KDSETMODE, KD_GRAPHICS)
        except OSError as e:
            sys.stderr.write("m65kbdmap: console mode unchanged (%s)\n" % e)

    def restore(self):
        if self.fd is not None and self.mode == KD_TEXT:
            try:
                fcntl.ioctl(self.fd, KDSETMODE, KD_TEXT)
            except OSError:
                pass


def show_on_fb(pictures, path, wait, geom=None, console=True, center=False):
    """pictures: [(view, px), ...], the first is shown; a line "view NAME" on stdin shows another
    (answer "shown NAME"); "close" or the end of stdin ends it"""
    fb = Framebuffer(path, geom)
    saved = fb.read()
    frames = {v: fb.frame(px, center=center) for v, px in pictures}
    data = frames[pictures[0][0]]
    con = Console() if console else None
    stop = []

    def on_signal(sig, frm):
        stop.append(sig)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, on_signal)
    try:
        fb.write_raw(data)
        print("shown %s" % pictures[0][0], flush=True)
        t_end = time.monotonic() + float(wait) if wait != "stdin" else None
        while not stop:
            if t_end is not None:
                if time.monotonic() >= t_end:
                    break
                time.sleep(0.05)
                continue
            try:
                r, _, _ = select.select([sys.stdin], [], [], 0.5)
            except InterruptedError:
                continue
            if r:
                line = sys.stdin.readline()
                if not line or line.strip() == "close":
                    break
                w = line.split()
                if len(w) == 2 and w[0] == "view" and w[1] in frames:
                    fb.write_raw(frames[w[1]])
                    print("shown %s" % w[1], flush=True)
    finally:
        fb.write_raw(saved)
        if con:
            con.restore()
    print("closed", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--m65dir", default=os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument("--core", default="mega65")
    ap.add_argument("--amiga-kbd", default="amiga", choices=("amiga", "mega65"))
    ap.add_argument("--slot1", default=None, help="core in flash slot 1 (default: M65_SLOT1 from the "
                    "environment or m65d.env in --m65dir, else c64, as m65d)")
    ap.add_argument("--chargen", default="monitor",
                    help="the PETSCII glyphs: 'monitor' (read from the running MEGA65 through m65io, "
                    "localhost:4510; nothing is kept), a 2 KB file, or 'none'")
    ap.add_argument("--view", default="pc", choices=("pc", "mega65"),
                    help="the picture: a PC keyboard with the MEGA65 key on each key (default), or the "
                    "MEGA65 keyboard with the PC key(s) for each key")
    ap.add_argument("--views", help="--fb: the views in the order Ctrl+Alt+K steps through them, e.g. "
                    "pc,mega65 (all drawn at the start; the first is shown; 'view NAME' on stdin switches)")
    ap.add_argument("--x16-rom", default=None,
                    help="the X16 core: the ROM file for its keymap and PETSCII glyphs (read, nothing kept), or "
                    "'none' (default: $M65_X16_ROM, else M65DIR/x16/rom.bin)")
    ap.add_argument("--x16-layout", default=X16_LAYOUT, help="the X16 keymap to show (default %(default)s, the "
                    "KERNAL's first and default layout)")
    ap.add_argument("--out")
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--crop", action="store_true", help="--out: only the part of the picture the core shows "
                    "(X16: the 640x480 window)")
    ap.add_argument("--fb")
    ap.add_argument("--wait", default="stdin")
    ap.add_argument("--fb-geom", help="WxHxBPP: --fb is a plain file (tests), no ioctl")
    ap.add_argument("--no-console", action="store_true", help="leave the console mode alone (tests)")
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--hdmi", default="fpga", choices=("fpga", "own"),
                    help="where the framebuffer is seen: fpga = the carrier's HDMI output through linux_fb "
                    "(the map hides the core; the next key closes it), own = the module's own HDMI port "
                    "(centred; the keyboard stays with the core, Ctrl+Alt+K closes it)")
    ap.add_argument("--time", action="store_true", help="print the time taken to stderr")
    a = ap.parse_args()
    t0 = time.monotonic()
    core = CORES.get(a.core.lower()) if not a.core.isdigit() else int(a.core)
    if core is None:
        ap.error("--core mega65|c64|amiga|vixen32|x16|1..5")
    if a.slot1 is None:
        a.slot1 = os.environ.get("M65_SLOT1")
        try:
            for ln in open(os.path.join(a.m65dir, "m65d.env")):
                if a.slot1 is None and ln.strip().startswith("M65_SLOT1="):
                    a.slot1 = ln.split("=", 1)[1].strip()
        except OSError:
            pass
        a.slot1 = (a.slot1 or "c64").lower()
        a.slot1 = a.slot1 if a.slot1 in ("c64", "amiga", "x16") else "c64"
    mi, md = load_daemon(a.m65dir)
    d = derive(mi, md.KEYPOS, md.MATRIX, core, a.amiga_kbd, md)
    if a.hdmi == "own":
        d["own_hdmi"], d["any_key_closes"] = True, False
    chargen = None
    if core == 1 and a.chargen != "none":
        if a.chargen == "monitor":
            chargen = read_chargen()
        else:
            chargen = open(a.chargen, "rb").read()
    if core == X16_CORE:
        rom = a.x16_rom or os.environ.get("M65_X16_ROM") or os.path.join(a.m65dir, "x16", "rom.bin")
        chargen = None if rom == "none" else load_x16_rom(rom, a.x16_layout)
    t1 = time.monotonic()
    order = a.views.split(",") if a.views else [a.view]
    if any(v not in VIEW_NAME for v in order):
        ap.error("--views pc,mega65")
    if not a.fb:
        order = [a.view] + [v for v in order if v != a.view]
    pictures = []
    for v in order if a.fb else order[:1]:
        cv, info_v = render(d, a.slot1, chargen, v, order)
        pictures.append((v, cv.px))
        if v == order[0]:
            info = info_v
        if info_v["overflow"] or info_v["missing"]:
            sys.stderr.write("m65kbdmap: WARNING %s view: overflow=%s missing=%s\n"
                             % (v, info_v["overflow"], info_v["missing"]))
    cv = Canvas()
    cv.px = pictures[0][1]
    t2 = time.monotonic()
    if a.dump:
        info["derived"] = {str(c): e for c, e in d["keys"].items()}
        info["hotkeys_raw"] = d["hotkeys"]
        info["reset_keys_raw"] = d.get("reset_keys")
        json.dump(info, sys.stdout, indent=1, ensure_ascii=False)
        print()
    if a.out:
        px = simulate_hdmi(cv.px) if a.sim else cv.px
        win = X16_WIN if a.crop and core == X16_CORE else (0, 0, W, H)
        px = crop(px, win)
        rgb = to_rgb(px)
        (write_ppm if a.out.endswith(".ppm") else write_png)(a.out, rgb, win[2], win[3])
    if a.fb:
        show_on_fb(pictures, a.fb, a.wait, a.fb_geom, not a.no_console, center=a.hdmi == "own")
    if a.time:
        sys.stderr.write("m65kbdmap: derive %.0f ms, render %.0f ms, total %.0f ms\n"
                         % ((t1 - t0) * 1e3, (t2 - t1) * 1e3, (time.monotonic() - t0) * 1e3))


# ---- FONTS BEGIN
# generated by tools/mkfont.py from the X11 misc-fixed fonts (public domain:
# "Public domain font.  Share and enjoy."); rows top to bottom, MSB = leftmost pixel
FONTS = {
    'b6': (6, 13, {
        ' ': '00000000000000000000000000', '!': '00003030303030303000300000',
        '"': '0000d8d8d80000000000000000', '#': '0000007878fc78fc7878000000',
        '$': '0000003078f0783c7830000000', '%': '00006cfc7818306078fcd80000',
        '&': '0000000060f0f060fcd87c0000', "'": '00003030300000000000000000',
        '(': '00183030606060606030301800', ')': '00603030181818181830306000',
        '*': '00000000cc78fc78cc00000000', '+': '000000003030fc303000000000',
        ',': '00000000000000000038306000', '-': '000000000000fc000000000000',
        '.': '00000000000000000030783000', '/': '00000c0c1818306060c0c00000',
        '0': '00003078cccccccccc78300000', '1': '00003070f03030303030fc0000',
        '2': '000078cccc0c183060c0fc0000', '3': '0000fc0c1830780c0ccc780000',
        '4': '00001818387858d8fc18180000', '5': '0000fcc0c0f8ec0c0ccc780000',
        '6': '00003860c0c0f8eccccc780000', '7': '0000fc0c181830306060600000',
        '8': '000078cccccc78cccccc780000', '9': '000078ccccdc7c0c0c18700000',
        ':': '00000030783000003078300000', ';': '00000000307830000038306000',
        '<': '00000c183060c06030180c0000', '=': '0000000000fc0000fc00000000',
        '>': '0000c06030180c183060c00000', '?': '000078cccc0c18303000300000',
        '@': '000078ccccdcfcfcf8c07c0000', 'A': '00003078ccccccfccccccc0000',
        'B': '0000f86c6c6c786c6c6cf80000', 'C': '000078ccc0c0c0c0c0cc780000',
        'D': '0000f86c6c6c6c6c6c6cf80000', 'E': '0000fcc0c0c0f8c0c0c0fc0000',
        'F': '0000fcc0c0c0f8c0c0c0c00000', 'G': '000078ccc0c0c0dccccc780000',
        'H': '0000ccccccccfccccccccc0000', 'I': '00007830303030303030780000',
        'J': '00003c0c0c0c0c0c0ccc780000', 'K': '0000ccccd8f0e0f0d8cccc0000',
        'L': '0000c0c0c0c0c0c0c0c0fc0000', 'M': '0000ccccfcfcfccccccccc0000',
        'N': '0000ccececfcfcdcdccccc0000', 'O': '000078cccccccccccccc780000',
        'P': '0000f8ccccccf8c0c0c0c00000', 'Q': '000078ccccccccccccfc780c00',
        'R': '0000f8ccccccf8f0d8cccc0000', 'S': '000078ccc0c0780c0ccc780000',
        'T': '0000fc30303030303030300000', 'U': '0000cccccccccccccccc780000',
        'V': '0000cccccccc78787830300000', 'W': '0000ccccccccfcfcfcfccc0000',
        'X': '0000cccc7878307878cccc0000', 'Y': '0000cccc787830303030300000',
        'Z': '0000fc0c1818306060c0fc0000', '[': '00786060606060606060607800',
        '\\': '0000c0c060603018180c0c0000', ']': '00781818181818181818187800',
        '^': '00003078cc0000000000000000', '_': '0000000000000000000000fc00',
        '`': '00603000000000000000000000', 'a': '0000000000780c7cccdc6c0000',
        'b': '0000c0c0c0d8ecccccecd80000', 'c': '000000000078ccc0c0cc780000',
        'd': '00000c0c0c6cdcccccdc6c0000', 'e': '000000000078ccfcc0c0780000',
        'f': '0000386c6060f8606060600000', 'g': '00000000007cd8d870c078cc78',
        'h': '0000c0c0c0d8eccccccccc0000', 'i': '00003030007030303030780000',
        'j': '00001818003818181818d8d870', 'k': '0000c0c0c0d8f0e0f0d8cc0000',
        'l': '00007030303030303030780000', 'm': '0000000000f8fcfcfcfccc0000',
        'n': '0000000000d8eccccccccc0000', 'o': '000000000078cccccccc780000',
        'p': '0000000000d8ecccecd8c0c0c0', 'q': '00000000006cdcccdc6c0c0c0c',
        'r': '0000000000d8ecc0c0c0c00000', 's': '000000000078cc7018cc780000',
        't': '0000006060f86060606c380000', 'u': '0000000000ccccccccdc6c0000',
        'v': '0000000000cccccc7878300000', 'w': '0000000000ccccfcfcfc480000',
        'x': '0000000000cc78303078cc0000', 'y': '0000000000ccccccdc6c0ccc78',
        'z': '0000000000fc183060c0fc0000', '{': '003860606030e0306060603800',
        '|': '00003030303030303030300000', '}': '00e0303030603860303030e000',
        '~': '000068f8900000000000000000', '£': '0000386c6060f8606064f80000',
        '←': '00000000002060fcfc60200000', '↑': '000000003078fc303030300000',
        '→': '00000000001018fcfc18100000', '↓': '0000000030303030fc78300000',
        'π': '0000000000fccccccccccc0000', '·': '00000000003030000000000000',
    }),
    's6': (6, 10, {
        ' ': '00000000000000000000', '!': '00202020202000200000', '"': '00505050000000000000',
        '#': '005050f850f850500000', '$': '002070a0702870200000', '%': '0048a8502050a8900000',
        '&': '0040a0a040a890680000', "'": '00202020000000000000', '(': '00102040404020100000',
        ')': '00402010101020400000', '*': '00008850f85088000000', '+': '00002020f82020000000',
        ',': '00000000000030204000', '-': '00000000f80000000000', '.': '00000000000020702000',
        '/': '00080810204080800000', '0': '00205088888850200000', '1': '002060a0202020f80000',
        '2': '00708808304080f80000', '3': '00f80810300888700000', '4': '0010305090f810100000',
        '5': '00f880b0c80888700000', '6': '00304080b0c888700000', '7': '00f80810102040400000',
        '8': '00708888708888700000', '9': '00708898680810600000', ':': '00002070200020702000',
        ';': '00002070200030204000', '<': '00081020402010080000', '=': '000000f800f800000000',
        '>': '00402010081020400000', '?': '00708810202000200000', '@': '00708898a8b080700000',
        'A': '0020508888f888880000', 'B': '00f04848704848f00000', 'C': '00708880808088700000',
        'D': '00f04848484848f00000', 'E': '00f88080f08080f80000', 'F': '00f88080f08080800000',
        'G': '00708880809888700000', 'H': '00888888f88888880000', 'I': '00702020202020700000',
        'J': '00381010101090600000', 'K': '008890a0c0a090880000', 'L': '00808080808080f80000',
        'M': '008888d8a88888880000', 'N': '008888c8a89888880000', 'O': '00708888888888700000',
        'P': '00f08888f08080800000', 'Q': '007088888888a8700800', 'R': '00f08888f0a090880000',
        'S': '00708880700888700000', 'T': '00f82020202020200000', 'U': '00888888888888700000',
        'V': '00888888505050200000', 'W': '00888888a8a8d8880000', 'X': '00888850205088880000',
        'Y': '00888850202020200000', 'Z': '00f80810204080f80000', '[': '00704040404040700000',
        '\\': '00808040201008080000', ']': '00701010101010700000', '^': '00205088000000000000',
        '_': '0000000000000000f800', '`': '20100000000000000000', 'a': '00000070087888780000',
        'b': '008080b0c888c8b00000', 'c': '00000070888088700000', 'd': '00080868988898680000',
        'e': '0000007088f880700000', 'f': '00304840f04040400000', 'g': '00000078888878088870',
        'h': '008080b0c88888880000', 'i': '00200060202020700000', 'j': '00080018080808484830',
        'k': '0080808890e090880000', 'l': '00602020202020700000', 'm': '000000d0a8a8a8880000',
        'n': '000000b0c88888880000', 'o': '00000070888888700000', 'p': '000000b0c888c8b08080',
        'q': '00000068988898680808', 'r': '000000b0c88080800000', 's': '00000070807008f00000',
        't': '004040f0404048300000', 'u': '00000088888898680000', 'v': '00000088885050200000',
        'w': '0000008888a8a8500000', 'x': '00000088502050880000', 'y': '00000088889868088870',
        'z': '000000f8102040f80000', '{': '00182010601020180000', '|': '00202020202020200000',
        '}': '00601020182010600000', '~': '0048a890000000000000', '£': '00304840e04048b00000',
        '←': '0000002040fc40200000', '↑': '002070a8202020200000', '→': '0000001008fc08100000',
        '↓': '0020202020a870200000', 'π': '000000f8505050500000', '▲': '000020207070f8f80000',
        '▼': '0000f8f8707020200000', '·': '00000000200000000000',
    }),
    's5': (5, 8, {
        ' ': '0000000000000000', '!': '0020202020002000', '"': '0050505000000000', '#': '5050f850f8505000',
        '$': '2070a07028702000', '%': '0040502050100000', '&': '40a0a040a0a05000', "'": '0020202000000000',
        '(': '0020404040402000', ')': '0040202020204000', '*': '00009060f0609000', '+': '00002020f8202000',
        ',': '0000000000302040', '-': '00000000f0000000', '.': '0000000000207020', '/': '0010102040808000',
        '0': '0020505050502000', '1': '0020602020207000', '2': '006090106080f000', '3': '00f0206010906000',
        '4': '002060a0f0202000', '5': '00f080e010906000', '6': '006080e090906000', '7': '00f0102020404000',
        '8': '0060906090906000', '9': '0060909070106000', ':': '0000606000606000', ';': '0000303000302040',
        '<': '0010204040201000', '=': '000000f000f00000', '>': '0040201010204000', '?': '0020501020002000',
        '@': '304898a8a8904030', 'A': '00609090f0909000', 'B': '00e090e09090e000', 'C': '0060908080906000',
        'D': '00e090909090e000', 'E': '00f080e08080f000', 'F': '00f080e080808000', 'G': '00609080b0906000',
        'H': '009090f090909000', 'I': '0070202020207000', 'J': '0070202020a04000', 'K': '0090a0c0a0a09000',
        'L': '008080808080f000', 'M': '0090f0f090909000', 'N': '0090d0f0b0b09000', 'O': '0060909090906000',
        'P': '00e09090e0808000', 'Q': '00609090d0b06010', 'R': '00e09090e0909000', 'S': '0060904020906000',
        'T': '0070202020202000', 'U': '0090909090906000', 'V': '0090909090606000', 'W': '00909090f0f09000',
        'X': '0090906060909000', 'Y': '0088885020202000', 'Z': '00f010204080f000', '[': '0070404040407000',
        '\\': '0080804020101000', ']': '0070101010107000', '^': '0020500000000000', '_': '00000000000000f0',
        '`': '0040200000000000', 'a': '0000007090907000', 'b': '008080e09090e000', 'c': '0000003040403000',
        'd': '0010107090907000', 'e': '00000060b0c06000', 'f': '00205040e0404000', 'g': '0000006090701060',
        'h': '008080e090909000', 'i': '0020006020207000', 'j': '0010001010105020', 'k': '00808090e0909000',
        'l': '0060202020207000', 'm': '000000d0a8a8a800', 'n': '000000e090909000', 'o': '0000006090906000',
        'p': '000000e090e08080', 'q': '0000007090701010', 'r': '000000a0d0808000', 's': '0000003060106000',
        't': '004040e040502000', 'u': '0000009090907000', 'v': '0000005050502000', 'w': '00000088a8a85000',
        'x': '0000009060609000', 'y': '0000009090709060', 'z': '000000f02040f000', '{': '304020c020403000',
        '|': '0020202020202000', '}': 'c02040304020c000', '~': '0050a00000000000', '£': '002050e04050a000',
        '←': '00002040f8402000', '↑': '002070a820202000', '→': '00002010f8102000', '↓': '00202020a8702000',
        'π': '000000f850505000', '▲': '0020207070f8f800', '▼': '00f8f87070202000', '◀': '0010307070301000',
        '▶': '0040607070604000', '⇧': '002050d850507000', '·': '0000000020000000',
    }),
    'b7': (7, 13, {
        ' ': '00000000000000000000000000', '!': '00003030303030300030300000',
        '"': '00006c6c6c0000000000000000', '#': '000028287c7c287c7c28280000',
        '$': '00003078b4b07834b478300000', '%': '0000e4ace81830605cd49c0000',
        '&': '000070d8d8d870d4dcd8740000', "'": '00003030303000000000000000',
        '(': '00001830306060603030180000', ')': '00006030301818183030600000',
        '*': '000000004830fcfc3048000000', '+': '000000003030fcfc3030000000',
        ',': '00000000000000003838306000', '-': '00000000000000fc0000000000',
        '.': '00000000000000000030783000', '/': '00000c0c1818306060c0c00000',
        '0': '00003048cccccccccc48300000', '1': '00003070b03030303030fc0000',
        '2': '000078cccc0c3860c0c0fc0000', '3': '0000fc0c1830780c0ccc780000',
        '4': '00000c1c3c6cccccfc0c0c0000', '5': '0000fcc0c0f8cc0c0ccc780000',
        '6': '000078ccc0c0f8cccccc780000', '7': '0000fc0c0c1818303060600000',
        '8': '000078cccccc78cccccc780000', '9': '000078cccccc7c0c0ccc780000',
        ':': '00000000307830000030783000', ';': '00000000307830003838306000',
        '<': '00000c183060c06030180c0000', '=': '0000000000fc0000fc00000000',
        '>': '0000c06030180c183060c00000', '?': '000078cccc0c38300030300000',
        '@': '0000788c8cbcacbc808c780000', 'A': '000078ccccccfccccccccc0000',
        'B': '0000f8ccccccf8ccccccf80000', 'C': '000078ccc0c0c0c0c0cc780000',
        'D': '0000f8ccccccccccccccf80000', 'E': '0000fcc0c0c0f8c0c0c0fc0000',
        'F': '0000fcc0c0c0f8c0c0c0c00000', 'G': '000078ccc0c0dccccccc7c0000',
        'H': '0000ccccccccfccccccccc0000', 'I': '0000fc30303030303030fc0000',
        'J': '00000c0c0c0c0c0c0ccc780000', 'K': '0000c4ccd8f0e0f0d8ccc40000',
        'L': '0000c0c0c0c0c0c0c0c0fc0000', 'M': '000084ccfcfccccccccccc0000',
        'N': '0000ccccececfcdcdccccc0000', 'O': '000078cccccccccccccc780000',
        'P': '0000f8ccccccf8c0c0c0c00000', 'Q': '000078ccccccccccecdc780c00',
        'R': '0000f8ccccccf8f0d8ccc40000', 'S': '000078ccc0c0780c0ccc780000',
        'T': '0000fc30303030303030300000', 'U': '0000cccccccccccccccc780000',
        'V': '0000cccccc4848783030300000', 'W': '0000ccccccccccfcfccc840000',
        'X': '000084cc4878307848cc840000', 'Y': '0000cccc787830303030300000',
        'Z': '0000fc0c0c183060c0c0fc0000', '[': '00007860606060606060780000',
        '\\': '0000c0c060603018180c0c0000', ']': '00007818181818181818780000',
        '^': '00003078cc8400000000000000', '_': '00000000000000000000fcfc00',
        '`': '00603018000000000000000000', 'a': '0000000000780c7ccccc7c0000',
        'b': '0000c0c0c0f8ccccccccf80000', 'c': '000000000078ccc0c0cc780000',
        'd': '00000c0c0c7ccccccccc7c0000', 'e': '000000000078ccfcc0cc780000',
        'f': '0000386c6060f0606060600000', 'g': '000000000074cccc78c078cc78',
        'h': '0000c0c0c0f8cccccccccc0000', 'i': '00003030007030303030fc0000',
        'j': '00000c0c000c0c0c0c0c0ccc78', 'k': '0000c0c0c0ccd8f0f0d8cc0000',
        'l': '00007030303030303030fc0000', 'm': '0000000000d8fcfccccccc0000',
        'n': '0000000000f8cccccccccc0000', 'o': '000000000078cccccccc780000',
        'p': '0000000000f8ccccccf8c0c0c0', 'q': '00000000007ccccccc7c0c0c0c',
        'r': '0000000000f8ccc0c0c0c00000', 's': '000000000078cc6018cc780000',
        't': '0000006060f86060606c380000', 'u': '0000000000cccccccccc7c0000',
        'v': '0000000000cccccc7878300000', 'w': '0000000000ccccccfcfc480000',
        'x': '0000000000cccc7878cccc0000', 'y': '0000000000cccccccc7c0ccc78',
        'z': '0000000000fc0c1860c0fc0000', '{': '00003860603060306060380000',
        '|': '00003030303030303030300000', '}': '00007018183018301818700000',
        '~': '000064fc980000000000000000', '£': '0000386c6060f860606cb80000',
        '←': '0000002060fcfc602000000000', '↑': '00003078fc3030303030300000',
        '→': '0000001018fcfc181000000000', '↓': '0000303030303030fc78300000',
        'π': '0000000000fccccccccccc0000', '·': '00000000003030000000000000',
    }),
    'b9': (9, 15, {
        ' ': '000000000000000000000000000000000000000000000000000000000000',
        '!': '000000001800180018001800180018001800180000001800000000000000',
        '"': '000000003600360036000000000000000000000000000000000000000000',
        '#': '000000000000360036007f00360036007f00360036000000000000000000',
        '$': '0000000008003e006b00680078003e000f000b006b003e00080000000000',
        '%': '000000004300e600e6004c0018001800320067006700c200000000000000',
        '&': '0000000038006c006c00780030007900cf00c600ce007b00000000000000',
        "'": '000000001800180018001800000000000000000000000000000000000000',
        '(': '000006000c00180018003000300030003000180018000c00060000000000',
        ')': '0000300018000c000c0006000600060006000c000c001800300000000000',
        '*': '0000000000000000000036001c007f001c00360000000000000000000000',
        '+': '0000000000000000180018001800ff001800180018000000000000000000',
        ',': '00000000000000000000000000000000000000001c001c000c000c001800',
        '-': '0000000000000000000000000000ff000000000000000000000000000000',
        '.': '000000000000000000000000000000000000000018003c00180000000000',
        '/': '000000000300060006000c0018001800300060006000c000000000000000',
        '0': '0000000018003c006600c300c300c300c30066003c001800000000000000',
        '1': '000000001800380078001800180018001800180018007e00000000000000',
        '2': '000000003c006600c300030006000c00180030006000ff00000000000000',
        '3': '000000007c00c600030006001c00060003000300c6007c00000000000000',
        '4': '0000000006000e001e0036006600c600ff00060006000600000000000000',
        '5': '00000000fe00c000c000dc00e60003000300c30066003c00000000000000',
        '6': '000000003c006600c200c000dc00e600c300c30066003c00000000000000',
        '7': '00000000ff000300030006000c000c001800180018001800000000000000',
        '8': '000000003c006600c30066003c006600c300c30066003c00000000000000',
        '9': '000000003c006600c300c30067003b000300430066003c00000000000000',
        ':': '0000000000000000000018003c0018000000000018003c00180000000000',
        ';': '0000000000000000000018003c001800000000001c001c000c000c001800',
        '<': '0000000006000c001800300060006000300018000c000600000000000000',
        '=': '000000000000000000000000ff0000000000ff0000000000000000000000',
        '>': '000000006000300018000c00060006000c00180030006000000000000000',
        '?': '000000003e0063006300030006000c001800000018001800000000000000',
        '@': '000000003c006600c300cf00db00db00ce00c00063003e00000000000000',
        'A': '0000000018003c006600c300c300c300ff00c300c300c300000000000000',
        'B': '00000000fc00c600c300c600fc00c600c300c300c600fc00000000000000',
        'C': '000000003e006300c100c000c000c000c000c10063003e00000000000000',
        'D': '00000000fc00c600c300c300c300c300c300c300c600fc00000000000000',
        'E': '000000007f006000600060007e0060006000600060007f00000000000000',
        'F': '00000000ff00c000c000c000fc00c000c000c000c000c000000000000000',
        'G': '000000003e006300c000c000c000c700c300c30063003e00000000000000',
        'H': '00000000c300c300c300c300ff00c300c300c300c300c300000000000000',
        'I': '000000007e00180018001800180018001800180018007e00000000000000',
        'J': '000000001e0006000600060006000600060046006c003800000000000000',
        'K': '00000000c300c600cc00d800f000f000d800cc00c600c300000000000000',
        'L': '000000006000600060006000600060006000600060007f00000000000000',
        'M': '00000000c300e700ff00db00db00db00c300c300c300c300000000000000',
        'N': '00000000c300e300f300f300db00db00cf00c700c700c300000000000000',
        'O': '000000003c006600c300c300c300c300c300c30066003c00000000000000',
        'P': '00000000fe00c300c300c300fe00c000c000c000c000c000000000000000',
        'Q': '000000003c006600c300c300c300c300db00cf0066003d00000000000000',
        'R': '00000000fe00c300c300c300fe00f800cc00c600c300c300000000000000',
        'S': '000000007e00c300c000c0007e00030003000300c3007e00000000000000',
        'T': '00000000ff00180018001800180018001800180018001800000000000000',
        'U': '00000000c300c300c300c300c300c300c300c30066003c00000000000000',
        'V': '00000000c300c300c3006600660066003c003c0018001800000000000000',
        'W': '00000000c300c300c300c300db00db00db00ff00e700c300000000000000',
        'X': '00000000c300c30066003c00180018003c006600c300c300000000000000',
        'Y': '00000000c300c30066003c00180018001800180018001800000000000000',
        'Z': '000000007f000300030006000c0018003000600060007f00000000000000',
        '[': '00003e0030003000300030003000300030003000300030003e0000000000',
        '\\': '00000000c000600060003000180018000c00060006000300000000000000',
        ']': '00003e0006000600060006000600060006000600060006003e0000000000',
        '^': '0000000018003c0066004200000000000000000000000000000000000000',
        '_': '000000000000000000000000000000000000000000000000ff0000000000',
        '`': '0000300018000c0000000000000000000000000000000000000000000000',
        'a': '000000000000000000003e00630003007f00c300c7007b00000000000000',
        'b': '00000000c000c000c000dc00e600c300c300c300e600dc00000000000000',
        'c': '000000000000000000003e006300c000c000c00063003e00000000000000',
        'd': '000000000300030003003b006700c300c300c30067003b00000000000000',
        'e': '000000000000000000003c006600c300ff00c00063003e00000000000000',
        'f': '000000001e003300330030003000fc003000300030003000000000000000',
        'g': '000000000000000000007d00c700c600c6007c00c0007e00c300c3007e00',
        'h': '00000000c000c000c000dc00e600c300c300c300c300c300000000000000',
        'i': '000000001800180000003800180018001800180018007e00000000000000',
        'j': '000000000300030000000f00030003000300030003006300630063003e00',
        'k': '0000000060006000600066006c00780078006c0066006300000000000000',
        'l': '000000003800180018001800180018001800180018007e00000000000000',
        'm': '00000000000000000000b600db00db00db00db00db00db00000000000000',
        'n': '00000000000000000000dc00e600c300c300c300c300c300000000000000',
        'o': '000000000000000000003c006600c300c300c30066003c00000000000000',
        'p': '00000000000000000000dc00e600c300c300c300e600dc00c000c000c000',
        'q': '000000000000000000003b006700c300c300c30067003b00030003000300',
        'r': '00000000000000000000de00730060006000600060006000000000000000',
        's': '000000000000000000007e00c300c0007e000300c3007e00000000000000',
        't': '00000000000030003000fc00300030003000300033001e00000000000000',
        'u': '00000000000000000000c300c300c300c300c30067003b00000000000000',
        'v': '00000000000000000000c300c300660066003c003c001800000000000000',
        'w': '00000000000000000000c300c300db00db00db00ff006600000000000000',
        'x': '00000000000000000000c30066003c0018003c006600c300000000000000',
        'y': '00000000000000000000c300c300c300c300c30067003b000300c6007c00',
        'z': '000000000000000000007e0006000c001800300060007e00000000000000',
        '{': '00000e0018001800180018003000300018001800180018000e0000000000',
        '|': '000000001800180018001800180018001800180018001800000000000000',
        '}': '000038000c000c000c000c00060006000c000c000c000c00380000000000',
        '~': '000000007300db00ce000000000000000000000000000000000000000000',
        '£': '0000000000001e003300300030007c0030003000f800bf00e00000000000',
        '←': '0000000000000800180030007f007f003000180008000000000000000000',
        '↑': '0000000018003c007e00db00180018001800180018001800000000000000',
        '→': '00000000000008000c0006007f007f0006000c0008000000000000000000',
        '↓': '00000000180018001800180018001800db007e003c001800000000000000',
        'π': '00000000000000000000ff00660066006600660066006600000000000000',
        '·': '00000000000000000000000008001c000800000000000000000000000000',
    }),
}
# ---- FONTS END

if __name__ == "__main__":
    main()
