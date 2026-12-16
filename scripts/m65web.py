#!/usr/bin/env python3
"""m65web.py -- use the MEGA65 from a browser on the LAN: the HDMI capture dongle's picture as an
MJPEG stream plus the browser's keyboard, forwarded to m65d's control port on the Linux module.

  m65web.py --bind ADDR:PORT --m65 MODULE_HOST [--video /dev/video0] [--size 720x576] [--fps 50]

- Picture: by default the dongle's uncompressed frames (YUYV 4:2:2) are read and encoded here as
  high-quality JPEG (--jpegq, 2 = best .. 31); the dongle's own MJPEG (--source mjpeg, copied
  without re-encoding, no CPU load) is about quality 75 with coarse colour and looks soft and
  washed out on detailed pictures.  The capture device is
  opened only while a browser is connected (other tools need it at other times) and is released
  5 s after the last viewer left.  POST /pause?s=N releases it for N seconds (board tests).
- Keys: the page posts the set of held keys (KeyboardEvent.code, i.e. positional like the USB
  keyboard on the module); the server turns it into the 9 matrix columns and sends `keys ...` to
  m65d (which ORs it with the USB keyboard's state).  Page Up = RESTORE.  All keys are released
  when the page loses focus or stops reporting for 1.5 s.
- Sound: the dongle's own audio (48 kHz stereo, arecord) as raw PCM on /audio, played by the page
  through Web Audio with a cushion of about 60 ms.  /audio.wav?s=N gives N seconds as a WAV file.
- Screenshots for other tools (so nobody else has to open the capture device while this server
  runs): GET /frame.jpg (the dongle's JPEG frame as it is) or /frame.png (converted).  A request
  starts the capture when needed and skips the first 25 frames after a start (stale frames).
- Mouse: the Mouse button captures the browser's mouse (pointer lock; afterwards a click on the
  picture captures it again); Esc or Ctrl+Alt+M releases it.  The page sums the movement and posts
  it ~50 times a second (only when something changed) as /mouse {sid, seq, dx, dy, b, w} (dy grows
  downward, b: 1 left, 2 right, 4 middle, w: wheel notches, toward the user = +); the server sends
  m65d `mouse dx -dy b` (`mouse dx -dy b -w` when the wheel turned: the Next's wheel) on a connection
  of its own (the key path never waits for it), at most 50 a second and 255 counts per axis each
  (the rest follows; an X16 reads one PS/2 packet per frame), summing what arrives meanwhile.
  The Next-compatible core: its Kempston mouse, 1 count per browser pixel (m65d limits the rate).
  Buttons are let go when the capture ends, the page loses focus or stops reporting for 1.5 s.
  Touch: with the Mouse button on, a drag on the picture moves, a tap clicks left, a two-finger tap
  right.  /state tells the page the running core (m65d `core`) to name the mouse it drives.
- The page follows the running core (/state `core`, from m65d): title, buttons, help, on-screen
  keyboard.  X16 core (m65d core id 5, a PC keyboard): the held keys go to m65d as PC keys in press
  order (`pckeys`; an m65d without it: `keys` with what survives the MEGA65 matrix, modifiers a step
  ahead); RUN/STOP (Pause), 40/80 (Scroll Lock), NMI, Reset buttons; the keyboard views "PC" and
  "X16 keyboard" show what the X16 KERNAL makes of each key, legends and PETSCII graphics read from
  the X16 ROM file given with --x16-rom (kept in memory, only the 1 KB character set is served).
- Capture profile per core (--profile CORE=WxH@FPS, default x16=640x480@60, the rest --size/--fps):
  a core change re-opens the dongle.  /frame.png|jpg[?size=WxH|native]: without size= still 720x576
  (tools written for the MEGA65 picture), native = the live size.
- Files (the Files panel): uploads (POST /upload?name=, at most --max-upload) into --spool; jobs
  (POST /job, GET /job): MEGA65 = mega65-tools' m65 (load + run, C64 mode) and mega65_ftp (SD card:
  put, mount, dir, get, del) over the module's monitor port; X16 = m65d's x16card commands with scp
  into the module's upload directory; paste text = m65d `type`.  One job at a time; while a MEGA65
  tool runs the page's keys and mouse are held back.
- --no-capture: page and API without the dongle (tests while another viewer owns it).
- Power (--power-on-cmd / --power-off-cmd, optional --power-status-cmd printing ON or OFF; command
  lines split here and run without a shell): the page's Power off / Power on (POST /power, GET
  /power for the whole log).  Off = m65d `poweroff`, then the plug only once the module has stopped
  answering ping (5 failed in a row, 1 s apart, >= 20 s after the request); still answering after
  120 s, or m65d unreachable: the plug stays on.  "Cut power anyway" only while m65d is silent,
  confirmed.  While the rig is off nothing is sent to the module and the dongle stays closed.
- No authentication: bind it to a LAN address only.  Only the fixed commands below reach m65d.
Python standard library only.
"""
import argparse
import http.server
import json
import os
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse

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

# KeyboardEvent.code -> MEGA65 keys held for it (same positions as the module's USB key map)
CODES = {
    "Enter": ["RETURN"], "NumpadEnter": ["RETURN"], "Space": ["SPACE"],
    "Backspace": ["INST"], "Delete": ["INST"], "Insert": ["RSHIFT", "INST"],
    "Escape": ["RUNSTOP"], "Home": ["HOME"], "End": ["UPARROW"], "PageDown": ["POUND"],
    "Tab": ["TAB"], "ScrollLock": ["NOSCRL"], "Pause": ["HELP"],
    "ShiftLeft": ["LSHIFT"], "ShiftRight": ["RSHIFT"],
    "ControlLeft": ["CTRL"], "ControlRight": ["CTRL"],
    "AltLeft": ["ALT"], "AltRight": ["MEGA"], "MetaLeft": ["MEGA"], "MetaRight": ["MEGA"],
    "ArrowDown": ["DOWN"], "ArrowRight": ["RIGHT"],
    "ArrowUp": ["RSHIFT", "DOWN"], "ArrowLeft": ["RSHIFT", "RIGHT"],
    "Backquote": ["LEFTARROW"], "Minus": ["+"], "Equal": ["-"],
    "BracketLeft": ["@"], "BracketRight": ["*"], "Semicolon": [":"], "Quote": [";"],
    "Backslash": ["="], "Comma": [","], "Period": ["."], "Slash": ["/"],
    "F1": ["F1"], "F3": ["F3"], "F5": ["F5"], "F7": ["F7"], "F9": ["F9"], "F11": ["F11"],
    "F2": ["RSHIFT", "F1"], "F4": ["RSHIFT", "F3"], "F6": ["RSHIFT", "F5"],
    "F8": ["RSHIFT", "F7"], "F10": ["RSHIFT", "F9"], "F12": ["RSHIFT", "F11"],
    "NumpadAdd": ["+"], "NumpadSubtract": ["-"], "NumpadMultiply": ["*"], "NumpadDivide": ["/"],
    "NumpadDecimal": ["."],
}
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    CODES["Key" + _c] = [_c]
for _d in "0123456789":
    CODES["Digit" + _d] = [_d]
    CODES["Numpad" + _d] = [_d]
RESTORE_CODE = "PageUp"

# PETSCII code of each matrix key: (plain, with SHIFT, with MEGA, with CTRL), taken from the MEGA65
# core's own tables (matrix_to_ascii.vhdl: matrix_petscii_normal / _shifted / _mega / _control).
# The CTRL and MEGA codes of the digit keys are the colour and reverse control codes printed on the
# front of those keys.  The on-screen keyboard
# uses them to show the graphic characters printed on the front of the MEGA65's keys; the glyphs
# themselves are read from the running machine's character ROM (/chargen), not stored here.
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
# The MEGA65 keyboard has dedicated cursor up / left keys; the core wants those lines as well as
# RIGHT SHIFT + DOWN / RIGHT in the matrix (m65d: 10th value of `keys`, 10 = up, 20 = left).
DEDICATED = {"ArrowUp": 0x10, "ArrowLeft": 0x20}

# The on-screen keyboard: the MEGA65's key rows as (name, legend, shifted legend, width in key units);
# name None = a gap.  Names are matrix names plus RESTORE, UP, LEFT (the dedicated cursor keys),
# CAPS (the latching CAPS LOCK line) and SHIFTLOCK (a latched LEFT SHIFT).  A click on a key reaches
# the server as the pseudo code "M65:<name>".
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


def log(*a):
    sys.stdout.write(" ".join([time.strftime("%H:%M:%S")] + [str(x) for x in a]) + "\n")   # one write: threads do not mix
    sys.stdout.flush()


# A tenkeyless PC keyboard (ANSI), as (KeyboardEvent.code or None for a gap, width in key units):
# the second view of the on-screen keyboard shows the MEGA65 legends in the shape of the keyboard
# the user types on.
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
PC_NAMES = {"Escape": "Esc", "PageUp": "PgUp", "PageDown": "PgDn", "Backspace": "Bksp", "Delete": "Del",
            "Insert": "Ins", "Enter": "Enter", "NumpadEnter": "", "Space": "Space", "Home": "Home", "End": "End",
            "Tab": "Tab", "ScrollLock": "ScrLk", "Pause": "Pause", "PrintScreen": "PrtSc", "CapsLock": "Caps",
            "ShiftLeft": "Shift", "ShiftRight": "Shift", "ControlLeft": "Ctrl", "ControlRight": "Ctrl",
            "AltLeft": "Alt", "AltRight": "AltGr", "MetaLeft": "Win", "MetaRight": "Win", "ContextMenu": "Menu",
            "ArrowUp": "\u2191", "ArrowDown": "\u2193", "ArrowLeft": "\u2190", "ArrowRight": "\u2192",
            "Backquote": "`", "Minus": "-", "Equal": "=", "BracketLeft": "[", "BracketRight": "]",
            "Semicolon": ";", "Quote": "'", "Backslash": "\\", "Comma": ",", "Period": ".", "Slash": "/"}


def pc_label(code):
    if code in PC_NAMES:
        return PC_NAMES[code]
    if code.startswith("Numpad"):
        return ""
    if code.startswith("Key"):
        return code[3:]
    if code.startswith("Digit"):
        return code[5:]
    return code


def build_views():
    """The two pictures of the on-screen keyboard, as rows of key dictionaries:
    id = what a click sends ("M65:<name>" or a PC key code), m65 = the MEGA65 key whose front
    legends (graphics, colours) belong on it, legend / sh = main and shifted legend, pc = the PC
    key label(s), dead = a PC key without a MEGA65 key."""
    info = {n: (legend, sh) for row in LAYOUT for n, legend, sh, w in row if n}
    pcs = {}                                         # MEGA65 key -> PC key labels (MEGA65 view)

    def add(name, code):
        lab = pc_label(code)
        if lab and lab not in pcs.setdefault(name, []):
            pcs[name].append(lab)
    for code, names in CODES.items():
        if code == "ArrowUp":
            add("UP", code)
        elif code == "ArrowLeft":
            add("LEFT", code)
        elif len(names) == 1:
            add(names[0], code)
        elif len(names) == 2 and names[0] == "RSHIFT":
            add(names[1], code)                      # F2 = SHIFT + F1, Insert = SHIFT + INST
    add("RESTORE", RESTORE_CODE)
    add("CAPS", "CapsLock")
    mega = [[{"id": ("M65:" + n) if n else None, "m65": n, "legend": legend, "sh": sh, "w": w,
              "pc": " ".join(l for l in pcs.get(n, []) if l.upper() != legend.upper()) if n else ""}
             for n, legend, sh, w in row] for row in LAYOUT]
    pc = []
    for row in PC_LAYOUT:
        out = []
        for code, w in row:
            k = {"id": code, "m65": None, "legend": "", "sh": "", "w": w, "pc": ""}
            if code is not None:
                names = CODES.get(code)
                if code == RESTORE_CODE:
                    k.update(m65="RESTORE", legend="RESTORE")
                elif code == "ArrowUp":
                    k.update(m65="UP", legend=info["UP"][0])
                elif code == "ArrowLeft":
                    k.update(m65="LEFT", legend=info["LEFT"][0])
                elif code == "CapsLock":
                    k.update(m65="CAPS", legend=info["CAPS"][0])
                elif not names:
                    k.update(dead=True)
                elif len(names) == 1:
                    k.update(m65=names[0], legend=info[names[0]][0], sh=info[names[0]][1])
                else:                                # SHIFT + key: show what it types
                    base = names[-1]
                    k.update(legend=info[base][1] or info[base][0].split()[0], combo=base)
                lab = pc_label(code)
                if lab.upper() != k["legend"].upper():
                    k["pc"] = lab
            out.append(k)
        pc.append(out)
    used = {k["m65"] for row in pc for k in row if k["m65"]}
    extra = [dict(k) for row in mega for k in row if k["m65"] and k["m65"] not in used]
    for k in extra:
        k["w"], k["pc"] = 1.5, ""
    return {"mega65": mega, "pc": pc, "pc_extra": extra}


# ------------------------------------------------------------------------------------------------
# The X16 core (m65d core id 5) has a PC keyboard: m65d sends each PC key as an IBM System/2 key number
# to the X16's system controller and the X16 KERNAL decodes it with the keymap tables of its ROM.
# KeyboardEvent.code -> Linux input key code (the identity m65d's `pckeys` takes, = a USB key)
EVDEV = {"Escape": 1, "Backquote": 41, "Minus": 12, "Equal": 13, "Backspace": 14, "Tab": 15,
         "BracketLeft": 26, "BracketRight": 27, "Backslash": 43, "CapsLock": 58, "Semicolon": 39, "Quote": 40,
         "Enter": 28, "ShiftLeft": 42, "Comma": 51, "Period": 52, "Slash": 53, "ShiftRight": 54,
         "ControlLeft": 29, "MetaLeft": 125, "AltLeft": 56, "Space": 57, "AltRight": 100, "MetaRight": 126,
         "ContextMenu": 127, "ControlRight": 97, "PrintScreen": 99, "ScrollLock": 70, "Pause": 119,
         "Insert": 110, "Home": 102, "PageUp": 104, "Delete": 111, "End": 107, "PageDown": 109,
         "ArrowUp": 103, "ArrowLeft": 105, "ArrowDown": 108, "ArrowRight": 106, "F11": 87, "F12": 88,
         "NumLock": 69, "NumpadDivide": 98, "NumpadMultiply": 55, "NumpadSubtract": 74, "NumpadAdd": 78,
         "NumpadEnter": 96, "NumpadDecimal": 83, "IntlBackslash": 86}
EVDEV.update({"F%d" % (i + 1): 59 + i for i in range(10)})
EVDEV.update({"Digit" + c: 2 + i for i, c in enumerate("1234567890")})
EVDEV.update({"Numpad" + c: v for c, v in zip("0123456789", (82, 79, 80, 81, 75, 76, 77, 71, 72, 73))})
for _row, _first in (("QWERTYUIOP", 16), ("ASDFGHJKL", 30), ("ZXCVBNM", 44)):
    EVDEV.update({"Key" + c: _first + i for i, c in enumerate(_row)})
# Linux key code -> IBM key number as m65d sends it (= m65x16.EVDEV_IBM of the installed daemon,
# af1fbe55; the tests compare): only to name the X16's keys here, the daemon does the sending
EVDEV_IBM = {1: 110, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 10: 10, 11: 11, 12: 12, 13: 13, 14: 15, 15: 16,
             16: 17, 17: 18, 18: 19, 19: 20, 20: 21, 21: 22, 22: 23, 23: 24, 24: 25, 25: 26, 26: 27, 27: 28, 28: 43,
             29: 58, 30: 31, 31: 32, 32: 33, 33: 34, 34: 35, 35: 36, 36: 37, 37: 38, 38: 39, 39: 40, 40: 41, 41: 1,
             42: 44, 43: 29, 44: 46, 45: 47, 46: 48, 47: 49, 48: 50, 49: 51, 50: 52, 51: 53, 52: 54, 53: 55, 54: 57,
             55: 100, 56: 60, 57: 61, 58: 30, 59: 112, 60: 113, 61: 114, 62: 115, 63: 116, 64: 117, 65: 118,
             66: 119, 67: 120, 68: 121, 69: 90, 70: 125, 71: 91, 72: 96, 73: 101, 74: 105, 75: 92, 76: 97, 77: 102,
             78: 106, 79: 93, 80: 98, 81: 103, 82: 99, 83: 104, 86: 45, 87: 122, 88: 123, 96: 108, 97: 64, 98: 95,
             99: 124, 100: 62, 102: 80, 103: 83, 104: 85, 105: 79, 106: 89, 107: 81, 108: 84, 109: 86, 110: 75,
             111: 76, 119: 126, 125: 59, 126: 63, 127: 65}
# An m65d without `pckeys` only has the MEGA65 matrix path (`keys`): it sends a matrix key to the X16 as
# the lowest Linux key code whose USB mapping is that single matrix key.  The keys that survive that
# round trip (Linux code -> matrix key; checked against the installed m65input.KEYMAP by the tests);
# some others by substitution; the rest (F2/4/6/8/10/12, Caps Lock, AltGr, Page Up, Delete, Menu,
# Right Win, Num Lock) cannot be sent that way.
X16_FALLBACK = {1: "RUNSTOP", 2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", 11: "0",
                12: "+", 13: "-", 14: "INST", 15: "TAB", 16: "Q", 17: "W", 18: "E", 19: "R", 20: "T", 21: "Y",
                22: "U", 23: "I", 24: "O", 25: "P", 26: "@", 27: "*", 28: "RETURN", 29: "CTRL", 30: "A", 31: "S",
                32: "D", 33: "F", 34: "G", 35: "H", 36: "J", 37: "K", 38: "L", 39: ":", 40: ";", 41: "LEFTARROW",
                42: "LSHIFT", 43: "=", 44: "Z", 45: "X", 46: "C", 47: "V", 48: "B", 49: "N", 50: "M", 51: ",",
                52: ".", 53: "/", 54: "RSHIFT", 56: "ALT", 57: "SPACE", 59: "F1", 61: "F3", 63: "F5", 65: "F7",
                67: "F9", 70: "NOSCRL", 87: "F11", 99: "HELP", 102: "HOME", 106: "RIGHT", 107: "UPARROW",
                108: "DOWN", 109: "POUND", 125: "MEGA"}
X16_FALLBACK_SUBST = {97: [29], 126: [125], 96: [28], 110: [42, 14],     # Right Ctrl, Right Win, keypad Enter,
                      119: [29, 46]}                                     # Insert = Shift+DEL, Pause = Ctrl+C (STOP)
X16_FALLBACK_SUBST.update({c: [v] for c, v in ((82, 11), (79, 2), (80, 3), (81, 4), (75, 5), (76, 6), (77, 7),
                                                (71, 8), (72, 9), (73, 10), (83, 52), (74, 12), (98, 53))})
X16_FALLBACK_SUBST.update({78: [42, 13], 55: [42, 9]})                   # keypad as the main keys: + * with Shift
X16_FALLBACK_DED = {103: 0x10, 105: 0x20}           # cursor up / left: the `keys` 10th value only
MOD_EVDEV = {29, 97, 42, 54, 56, 100, 125, 126}

# what is in the 256 KB ROM (x16-rom inc/banks.inc, cfg/keymap-x16.cfgtpl, cfg/charset-x16.cfgtpl): bank 1 =
# keymaps (at $C000 16-byte entries: 14-byte name, 0 = end, address of an LZSA2 block of 11 tables of 128
# bytes chosen by the modifier bits, CAPS bits, dead keys, name), bank 6 = character sets, the first the
# PETSCII upper-case / graphics set.  The same reading as the HDMI keyboard map (m65kbdmap.py --core x16).
X16_ROM_SIZE, X16_BANK = 0x40000, 0x4000
X16_KEYMAP_LEN = 11 * 128 + 16 + 224 + 14
X16_LAYOUT_NAME = "ABC/X16"                     # the KERNAL's first keymap = its default (keymap/keymap.s)
# kernal/drivers/x16/ps2kbd.s: modifier keys (IBM number -> legend), keys handled in its code
X16_MOD_TEXT = {0x2C: "SHIFT", 0x39: "SHIFT", 0x3A: "CTRL", 0x40: "CTRL", 0x3C: "ALT", 0x3E: "ALT GR",
                0x3B: "WIN", 0x3F: "WIN", 0x7D: "40/80", 0x1E: "CAPS LOCK", 0x5A: "NUM LOCK"}
X16_PAUSE = 0x7E                                # STOP, with SHIFT RUN (ps2kbd.s is_reg_key)
X16_CODE_TEXT = {0x03: "STOP", 0x83: "RUN", 0x0D: "RETURN", 0x14: "DEL", 0x94: "INST", 0x13: "HOME", 0x93: "CLR",
                 0x09: "TAB", 0x1B: "ESC", 0x04: "END", 0x91: "↑", 0x11: "↓", 0x9D: "←",
                 0x1D: "→", 0x82: "PG UP", 0x02: "PG DN", 0x19: "FWD DEL", 0x06: "MENU", 0x85: "F1",
                 0x89: "F2", 0x86: "F3", 0x8A: "F4", 0x87: "F5", 0x8B: "F6", 0x88: "F7", 0x8C: "F8", 0x10: "F9",
                 0x15: "F10", 0x16: "F11", 0x17: "F12", 0x20: "", 0xA0: ""}
X16_CHAR = {0x5C: "£", 0x5E: "↑", 0x5F: "←", 0xDE: "π", 0xFF: "π"}
X16_SHIFT_SHOWN = {0x94, 0x93, 0x83}
# the screen editor's F-key texts (kernal/cbm/editor.s fkeydtb): F1 LIST, F2 SAVE"@:, F3 LOAD ", F4 SCREEN -1
# (40/80), F5 RUN, F6 MONITOR, F7 DOS"$, F8 DOS"
X16_FKEY = {0x85: "LIST", 0x89: "SAVE", 0x86: "LOAD", 0x8A: "40/80", 0x87: "RUN", 0x8B: "MON", 0x88: "DIR",
            0x8C: "DOS"}


def lzsa2(src, pos=0):
    """a raw LZSA2 block (as the KERNAL's memory_decompress, kernal/lzsa.s) from src[pos:] -> bytes"""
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


def load_x16_rom(path, layout=X16_LAYOUT_NAME):
    """{"charset": 1 KB upper-case / graphics set, "tables": {modifier bits: 128 bytes}} from the X16 ROM
    file, {} when it cannot be read.  Kept in memory only (the ROM is the user's, never published)."""
    if not path:
        return {}
    try:
        with open(path, "rb") as f:
            rom = f.read(X16_ROM_SIZE + 1)
    except OSError as e:
        log("x16 rom: %s" % e)
        return {}
    if len(rom) != X16_ROM_SIZE:
        log("x16 rom: %s has %d bytes, not an X16 ROM" % (path, len(rom)))
        return {}
    out = {}
    cs = rom[6 * X16_BANK:6 * X16_BANK + 1024]
    if any(cs[8:16]) and any(cs[0x40 * 8:0x40 * 8 + 8]) and not any(cs[0x20 * 8:0x20 * 8 + 8]):
        out["charset"] = cs
    bank = rom[X16_BANK:2 * X16_BANK]
    for i in range(32):
        e = bank[16 * i:16 * i + 16]
        if not e[0]:
            break
        if e[:14].split(b"\0")[0].decode("latin-1") != layout:
            continue
        try:
            data = lzsa2(bank, (e[14] | e[15] << 8) - 0xC000)
        except (IndexError, ValueError):
            data = b""
        if len(data) == X16_KEYMAP_LEN:
            tabs = {data[128 * k]: data[128 * k:128 * k + 128] for k in range(11) if data[128 * k] != 0xFF}
            if 0 in tabs and 1 in tabs:
                out["tables"] = tabs
    log("x16 rom %s: keymap %s, character set %s" % (path, "found" if "tables" in out else "MISSING",
                                                     "found" if "charset" in out else "MISSING"))
    return out


def x16_text(p):
    """PETSCII code as a key legend: a word or a character; None = graphics (drawn from the font)"""
    if p in X16_CODE_TEXT:
        return X16_CODE_TEXT[p]
    if p in X16_CHAR:
        return X16_CHAR[p]
    if 0x21 <= p <= 0x5F:
        return chr(p)
    return None


def x16_key(code, rom):
    """what the X16 makes of PC key `code` (KeyboardEvent.code): {legend, sh, sub, pet (plain, SHIFT,
    ALT, CTRL) or None, kind: dead (m65d sends nothing) / none (the KERNAL types nothing) / mod / key}"""
    c = {"kind": "dead", "legend": "", "sh": "", "sub": "", "pet": None}
    ibm = EVDEV_IBM.get(EVDEV.get(code))
    if ibm is None:
        return c
    if ibm in X16_MOD_TEXT:
        c.update(kind="mod", legend=X16_MOD_TEXT[ibm], sub="C=" if ibm == 0x3C else "")
        return c
    if ibm == X16_PAUSE:
        c.update(kind="key", legend="STOP", sh="RUN", pet=[0x03, 0x83, 0, 0])
        return c
    tabs = rom.get("tables")                    # what each key types comes from the ROM file only
    pet = [tabs[t][ibm] if t in tabs else 0 for t in (0, 1, 2, 4)] if tabs else None
    if pet is not None and not any(pet):
        c["kind"] = "none"
        return c
    c["kind"], c["pet"] = "key", pet
    if pet is None or not pet[0]:                   # no ROM: the PC cap
        c["legend"] = pc_label(code)
        return c
    c["legend"] = x16_text(pet[0]) or ""
    if code == "Space":
        c["legend"] = ""
    if pet[0] in X16_FKEY:
        c["sub"] = X16_FKEY[pet[0]]
    elif pet[1] != pet[0] and (pet[1] in X16_SHIFT_SHOWN or 0x21 <= pet[1] <= 0x5F or pet[1] in X16_CHAR):
        c["sh"] = x16_text(pet[1]) or ""
    return c


# The X16 keyboard view: the shape of the machine's own keyboard (a compact 6-row board, 16 units wide), as
# (PC key code or a pseudo id, own legend or None = what the KERNAL gives, width).  Pseudo ids: "X16:NMI"
# (RESTORE: no key code; the NMI action when the bitstream has it), "X16:FN" (the keyboard's own Fn layer:
# no code).  The machine's logo key is the PC's Win key (a KERNAL modifier), drawn with a neutral glyph.
X16_KBD = [
    [("Escape", "ESC", 0.94)] + [("F%d" % i, None, 0.94) for i in range(1, 13)]
    + [("X16:NMI", "RESTORE", 0.94), ("ScrollLock", "40/80 DISPLAY", 0.94), ("Pause", "RUN STOP", 0.94),
       ("Delete", "DEL", 0.94)],
    [("Backquote", None, 1)] + [("Digit" + c, None, 1) for c in "1234567890"]
    + [("Minus", None, 1), ("Equal", None, 1), ("Backspace", "BACKSPACE", 2), ("Home", "CLR HOME", 1)],
    [("Tab", "TAB", 1.5)] + [("Key" + c, None, 1) for c in "QWERTYUIOP"]
    + [("BracketLeft", None, 1), ("BracketRight", None, 1), ("Backslash", None, 1.5), ("PageUp", "PAGE UP", 1)],
    [("CapsLock", "SHIFT LOCK", 1.75)] + [("Key" + c, None, 1) for c in "ASDFGHJKL"]
    + [("Semicolon", None, 1), ("Quote", None, 1), ("Enter", "RETURN", 2.25), ("PageDown", "PAGE DN", 1)],
    [("ShiftLeft", "SHIFT", 2.25)] + [("Key" + c, None, 1) for c in "ZXCVBNM"]
    + [("Comma", None, 1), ("Period", None, 1), ("Slash", None, 1), ("ShiftRight", "SHIFT", 1.75),
       ("ArrowUp", "▲", 1), ("End", "END", 1)],
    [("ControlLeft", "CTRL", 1), ("MetaLeft", "◆", 1), ("X16:FN", "FN", 1), ("AltLeft", "ALT", 1),
     ("Space", "", 5), ("AltRight", "ALT", 1), ("ContextMenu", "MENU", 1), ("ControlRight", "CTRL", 1),
     ("Insert", "INST", 1), ("ArrowLeft", "◀", 1), ("ArrowDown", "▼", 1), ("ArrowRight", "▶", 1)],
]


def build_x16_views(rom):
    """the two pictures of the on-screen keyboard on the X16 core: "pc" (the PC keyboard, each key with
    what the X16 makes of it) and "x16" (the machine's keyboard shape, each key with the PC key for it)"""
    def key(code, w, own=None):
        if code is None:
            return {"id": None, "w": w, "legend": "", "sh": "", "pc": ""}
        if code.startswith("X16:"):
            return {"id": code, "w": w, "legend": own or "", "sh": "", "pc": "", "dead": code == "X16:FN",
                    "special": code}
        c = x16_key(code, rom)
        k = {"id": code, "w": w, "legend": own if own is not None else c["legend"], "sh": c["sh"],
             "sub": c["sub"], "pet": c["pet"], "pc": ""}
        if c["kind"] == "dead":
            k["dead"] = True
        elif c["kind"] == "none":
            k["none"] = True
        if own is not None and k["sh"] and k["sh"].upper() in own.upper():
            k["sh"] = ""                            # CLR in "CLR HOME", RUN in "RUN STOP"
        lab = pc_label(code)
        if lab and lab.upper().replace(" ", "") != k["legend"].upper().replace(" ", ""):
            k["pc"] = lab
        if k["pc"] and k["sh"] and w <= 1 and len(k["pc"]) + len(k["sh"]) > 5:
            k["title"], k["pc"] = "PC key: " + k["pc"], ""      # no room for both on a narrow key
        return k
    pc = [[key(code, w) for code, w in row] for row in PC_LAYOUT]
    x16 = [[key(code, w, own) for code, own, w in row] for row in X16_KBD]
    return {"pc": pc, "x16": x16, "rom": bool(rom.get("tables")), "font": bool(rom.get("charset"))}


# The Next-compatible core (m65d core id 6; next-k325t): a PC keyboard into the core's own PS/2 decoder
# (m65d `pckeys` -> PS/2 set-2).  What its default keymap (keymaps.vhd + ps2_keyb.vhd of core 3.02.04)
# makes of each PC key: (legend, symbol shift legend); keys not listed do nothing.  Letters and digits
# are the machine's own keys, legend = the key, sh = its SYMBOL SHIFT symbol / keyword.
ZXN_SYM = {"1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "&", "7": "'", "8": "(", "9": ")", "0": "_",
           "Q": "<=", "W": "<>", "E": ">=", "R": "<", "T": ">", "Y": "AND", "U": "OR", "I": "AT", "O": ";",
           "P": "\"", "A": "STOP", "S": "NOT", "D": "STEP", "F": "TO", "G": "THEN", "H": "^", "J": "-",
           "K": "+", "L": "=", "Z": ":", "X": "\u00a3", "C": "?", "V": "/", "B": "*", "N": ",", "M": "."}
ZXN_PC = {"ShiftLeft": "CAPS SHIFT", "ShiftRight": "CAPS SHIFT", "ControlLeft": "SYMBOL SHIFT",
          "ControlRight": "SYMBOL SHIFT", "AltLeft": "EXTEND", "AltRight": "GRAPH", "Backspace": "DELETE",
          "Escape": "BREAK", "Backquote": "EDIT", "CapsLock": "CAPS LOCK", "Tab": "TRUE VIDEO",
          "Backslash": "INV VIDEO", "Enter": "ENTER", "NumpadEnter": "ENTER", "Space": "SPACE",
          "ArrowUp": "\u2191", "ArrowDown": "\u2193", "ArrowLeft": "\u2190", "ArrowRight": "\u2192",
          "Semicolon": ";", "Quote": "\"", "Comma": ",", "Period": ".", "Slash": "/ (SYM V)",
          "Minus": "- (SYM J)", "Equal": "= (SYM L)", "F3": "50/60 Hz", "F4": "RESET", "F5": "EXP BUS ON",
          "F6": "EXP BUS OFF", "F8": "CPU SPEED", "F9": "NMI", "MetaLeft": "NMI", "F10": "DRIVE",
          "MetaRight": "DRIVE", "Pause": "KBD RESET"}
# the Next's own keyboard (its 40 main keys and the extra keys), each key with the PC key for it;
# pseudo ids "ZXN:<special>" = an m65d `zxn` action (no PC key), clicked only
ZXN_KBD = [
    [("ZXN:nmi", "NMI", 1.2), ("ZXN:drive", "DRIVE", 1.2), ("ZXN:soft_reset", "RESET", 1.2),
     ("ZXN:hard_reset", "HARD RESET", 1.2), ("Escape", None, 1.2), ("Tab", None, 1.2), ("Backslash", None, 1.2),
     ("Backquote", None, 1.2), ("CapsLock", None, 1.2), ("AltRight", None, 1.2)],
    [("AltLeft", None, 1.2), ("Digit1", None, 1), ("Digit2", None, 1), ("Digit3", None, 1), ("Digit4", None, 1),
     ("Digit5", None, 1), ("Digit6", None, 1), ("Digit7", None, 1), ("Digit8", None, 1), ("Digit9", None, 1),
     ("Digit0", None, 1), ("Backspace", None, 1.3)],
    [("Semicolon", None, 1.2)] + [("Key" + c, None, 1) for c in "QWERTYUIOP"] + [("Quote", None, 1.3)],
    [("Comma", None, 1.2)] + [("Key" + c, None, 1) for c in "ASDFGHJKL"] + [("Enter", None, 2.3)],
    [("ShiftLeft", None, 1.7)] + [("Key" + c, None, 1) for c in "ZXCVBNM"] + [("Period", None, 1),
     ("ArrowUp", None, 1), ("ShiftRight", None, 1.8)],
    [("ControlLeft", None, 1.7), ("Space", None, 6), ("ArrowLeft", None, 1), ("ArrowDown", None, 1),
     ("ArrowRight", None, 1), ("ControlRight", None, 1.8)],
]
ZXN_SPECIALS = ("nmi", "drive", "soft_reset", "hard_reset", "5060", "turbo")
ZXN_VIEWS = None        # build_zxn_views(), made at start


def zxn_key(code):
    """(legend, sh) the Next makes of PC key `code`; legend "" = nothing"""
    if code.startswith("Key") and len(code) == 4:
        return code[3], ZXN_SYM[code[3]]
    if code.startswith("Digit") and len(code) == 6:
        return code[5], ZXN_SYM[code[5]]
    return ZXN_PC.get(code, ""), ""


def build_zxn_views():
    """the on-screen keyboard on the Next-compatible core: "pc" (the PC keyboard, each key with what the
    core makes of it) and "zxn" (the machine's keys, each with the PC key for it)"""
    def key(code, w, own=None):
        if code is None:
            return {"id": None, "w": w, "legend": "", "sh": "", "pc": ""}
        if code.startswith("ZXN:"):
            return {"id": code, "w": w, "legend": own or "", "sh": "", "pc": "", "special": code}
        legend, sh = zxn_key(code)
        k = {"id": code, "w": w, "legend": own if own is not None else legend, "sh": sh, "pc": ""}
        if not legend:
            k["dead"] = True
        lab = pc_label(code)
        if lab and lab.upper() != k["legend"].upper():
            k["pc"] = lab
        if k["pc"] and k["sh"] and w <= 1 and len(k["pc"]) + len(k["sh"]) > 5:
            k["title"], k["pc"] = "PC key: " + k["pc"], ""
        return k
    pc = [[key(code, w) for code, w in row] for row in PC_LAYOUT]
    zxn = [[key(code, w, own) for code, own, w in row] for row in ZXN_KBD]
    return {"pc": pc, "zxn": zxn}


class M65:
    """Ordered sender of control commands to m65d (one short TCP connection per command).  An item is
    a line, or a function called in this thread with request(line, quiet=False) -> reply (it decides
    there, in order with the other items, what to send: the X16 key path)."""

    def __init__(self, host, port=4511):
        self.host, self.port = host, port
        self.q = []
        self.cv = threading.Condition()
        self.last_err = ""
        self.paused = lambda: False     # the rig is powered off / going down (Power): nothing is sent
        threading.Thread(target=self.run, daemon=True).start()

    def send(self, line):
        with self.cv:
            self.q.append(line)
            self.cv.notify()

    def request(self, line, quiet=False):
        if self.paused():
            return ""
        try:
            with socket.create_connection((self.host, self.port), timeout=3) as s:
                s.sendall((line + "\n").encode())
                s.settimeout(3)
                r = s.recv(4096).decode("latin-1").strip()
            if not r.startswith("ok"):
                if not quiet:
                    self.last_err = "%s -> %s" % (line, r)
                    log("m65d:", self.last_err)
            else:
                self.last_err = ""
            return r
        except OSError as e:
            self.last_err = "m65d unreachable: %s" % e
            log(self.last_err)
            return ""

    def run(self):
        while True:
            with self.cv:
                while not self.q:
                    self.cv.wait()
                line = self.q.pop(0)
            if callable(line):
                try:
                    line(self.request)
                except Exception as e:          # a job must not stop the sender
                    log("m65d job:", repr(e))
                continue
            if line.startswith("sleep "):
                time.sleep(float(line.split()[1]))
                continue
            self.request(line)


def ask(host, port, line, timeout=3.0):
    """one control command to m65d on a short connection -> its reply line ("" when unreachable)"""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall((line + "\n").encode())
            buf = b""
            while b"\n" not in buf and len(buf) < 65536:
                d = s.recv(4096)
                if not d:
                    break
                buf += d
        return buf.decode("latin-1").strip()
    except OSError:
        return ""


class Mouse:
    """The page's relative mouse -> m65d `mouse dx dy b` (there dy > 0 = up; the page's dy grows
    downward, so the sign is turned here).  A thread of its own with its own connection: the key
    path (M65) never waits for the mouse.  Movement that arrives while a command is out is summed;
    each command carries at most STEP counts per axis and goes out at most every INTERVAL s (the
    X16 reads one PS/2 packet per frame from a 5-packet queue), the rest follows.  Button changes
    are queued, so a click shorter than a command's round trip is still seen."""
    STEP = 255
    WSTEP = 32              # wheel notches per command
    INTERVAL = 0.02
    TIMEOUT = 1.5           # buttons held without a report for this long are let go

    def __init__(self, host, port=4511):
        self.host, self.port = host, port
        self.cv = threading.Condition()
        self.dx = self.dy = 0           # not yet sent (page convention: dy down)
        self.dw = 0                     # wheel notches not yet sent (page convention: toward the user +)
        self.bq = []                    # button states not yet sent, oldest first
        self.b = 0                      # latest button state from the page
        self.sent_b = 0                 # what m65d has
        self.owner = None
        self.seq = -1
        self.stamp = 0.0
        self.sock = None
        self.cmds = 0                   # commands sent (tests, /state)
        self.busy = None                # a host tool owns the MEGA65: reports are dropped meanwhile
        self.last_err = ""
        self.paused = lambda: False     # the rig is powered off / going down (Power): nothing is sent
        threading.Thread(target=self.run, daemon=True).start()
        threading.Thread(target=self.watchdog, daemon=True).start()

    def set_buttons(self, b):
        if b != (self.bq[-1] if self.bq else self.sent_b):
            self.bq = (self.bq + [b])[-16:]
        self.b = b

    def update(self, sid, seq, dx, dy, b, w=0):
        with self.cv:
            if sid == self.owner and seq <= self.seq:
                return                  # late or repeated report
            if sid != self.owner and not (dx or dy or b or w):
                return                  # another page's idle report must not release buttons
            self.owner, self.seq, self.stamp = sid, seq, time.time()
            if self.busy:
                return
            self.dx += dx
            self.dy += dy
            self.dw += w
            self.set_buttons(b)
            self.cv.notify()

    def release(self):
        with self.cv:
            self.set_buttons(0)
            self.cv.notify()

    def watchdog(self):
        while True:
            time.sleep(0.25)
            with self.cv:
                if self.b and time.time() - self.stamp > self.TIMEOUT:
                    log("mouse: no report for %.1f s, buttons released" % self.TIMEOUT)
                    self.set_buttons(0)
                    self.cv.notify()

    def command(self, line):
        """send one line on the kept connection (reconnects once); True when m65d said ok"""
        if self.paused():
            self.close()
            return False
        for attempt in (0, 1):
            try:
                if self.sock is None:
                    self.sock = socket.create_connection((self.host, self.port), timeout=3)
                self.sock.sendall((line + "\n").encode())
                buf = b""
                while b"\n" not in buf:
                    d = self.sock.recv(4096)
                    if not d:
                        raise OSError("connection closed")
                    buf += d
                r = buf.decode("latin-1").strip()
                if r.startswith("ok"):
                    self.last_err = ""
                    return True
                self.last_err = "%s -> %s" % (line, r)
                log("m65d:", self.last_err)
                return False
            except OSError as e:
                self.close()
                self.last_err = "m65d unreachable (mouse): %s" % e
        log(self.last_err)
        return False

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def run(self):
        last = 0.0
        while True:
            with self.cv:
                if not self.cv.wait_for(lambda: self.dx or self.dy or self.dw or self.bq, timeout=10.0):
                    self.close()        # idle: do not keep a connection open at m65d
                    continue
            pause = last + self.INTERVAL - time.time()
            if pause > 0:
                time.sleep(pause)       # movement keeps summing meanwhile
            with self.cv:
                sx = max(-self.STEP, min(self.STEP, self.dx))
                sy = max(-self.STEP, min(self.STEP, self.dy))
                sw = max(-self.WSTEP, min(self.WSTEP, self.dw))
                self.dx -= sx
                self.dy -= sy
                self.dw -= sw
                b = self.bq[0] if self.bq else self.sent_b
            # m65d: dy > 0 = up, wheel > 0 = away from the user (evdev); the wheel only when it turned
            ok = self.command("mouse %d %d %d" % (sx, -sy, b) + (" %d" % -sw if sw else ""))
            last = time.time()
            with self.cv:
                self.cmds += 1
                if ok:
                    if self.bq and self.bq[0] == b:
                        self.bq.pop(0)
                    self.sent_b = b
            if not ok:                  # a button change is tried again, the movement is dropped
                time.sleep(1.0)         # m65d away: no busy retries


class CoreInfo:
    """Which core runs (m65d `core`), whether the joystick ports are swapped (`inputs`) and what this
    m65d offers (`caps`; an older one answers "err unknown command": caps stay empty).  Asked every
    2 s while a page polls /state or the capture runs (the capture profile follows the core), every
    10 s otherwise, at once after a core switch from the page (poke), and before /state, /frame.* and
    /stream answer when the last answer is older than 2 s (fresh): a core loaded behind the viewer's
    back (JTAG, Ctrl+Alt+F1/F2, m65ctl) is seen by the next request."""

    def __init__(self, host, port=4511, active=lambda: False):
        self.host, self.port = host, port
        self.core, self.ports, self.slot1, self.asked = "", "", "", 0.0
        self.switching = False          # m65d answers core=None while the FPGA is being reconfigured
        self.caps, self.caps_at = {}, 0.0
        self.cores = None               # m65d `cores` (registry, JTAG load, last outcome) when caps corelist=1
        self.active = active
        self.listeners = []             # f(profile key) on a change: the core's name; the Next: zxn / zxn60
        self.fam = "m65"                # keyboard / button family: m65, x16 or zxn (the Next-compatible core)
        self.hz = 50                    # the Next: its 50 / 60 Hz bit (STATUS 60 b6, m65d `zxn status`)
        self.zxn_server = ""            # the Next's modem listens (m65d `zxn status` esp_server=ADDR:PORT)
        self.x16cfg = None              # the X16 core: m65d `x16 status` (its speed / CPU options) parsed
        self.key = ""                   # the capture profile key last given to the listeners
        self.at = self.tried = 0.0      # time of the last answer from m65d / of the last question
        self.qlock = threading.Lock()
        self.ev = threading.Event()
        self.paused = lambda: False     # the rig is powered off (Power): m65d is not asked
        threading.Thread(target=self.run, daemon=True).start()

    def poke(self):
        self.asked = time.time()
        self.ev.set()

    @staticmethod
    def parse_caps(r):
        if not r.startswith("ok"):
            return {}
        out = {}
        for w in r[2:].split():
            if "=" in w:
                k, v = w.split("=", 1)
                out[k] = [x for x in v.split(",") if x]
        return out

    @staticmethod
    def parse_cores(r):
        """m65d `cores`: {"cores": [{name, id, source, title, ...}], "loading": {...} | None, "last": ...}"""
        if not r.startswith("ok {"):
            return None
        try:
            return json.loads(r[3:])
        except ValueError:
            return None

    @staticmethod
    def parse_x16(r):
        """m65d `x16 status` -> {"options": [...], "cpu", "next", "step", "mhz", "steps": [...], "oc"};
        a build without the options: {"options": []}; an m65d without the command: {"na": why}"""
        if r.startswith("ok x16 "):
            out = {"options": []}
            for w in r[7:].split():
                if "=" not in w:
                    continue
                k, v = w.split("=", 1)
                if k == "options":
                    out[k] = [] if v == "none" else [x for x in v.split(",") if x]
                elif k in ("step", "mhz", "oc"):
                    out[k] = int(v) if v.isdigit() else 0
                elif k == "steps":
                    out[k] = [int(x) for x in v.split(",") if x.isdigit()]
                elif k in ("cpu", "next"):
                    out[k] = v
            return out
        if r.startswith("err unknown command"):
            return {"na": "m65d has no x16 command (an older daemon)"}
        return {"na": "X16 options: no answer from m65d" if not r else r}

    def names(self):
        """the core names `core` accepts from the page: the two flash buttons, plus the registry's"""
        return {"mega65", "slot1"} | {c.get("name") for c in (self.cores or {}).get("cores", [])}

    def fresh(self, max_age=2.0):
        """the core as m65d says it now (a query when the last answer is older than max_age)"""
        if time.time() - max(self.at, self.tried) > max_age and not self.paused():   # m65d away: one try per max_age
            self.query()
        return self.core

    def query(self):
        with self.qlock:
            self._query()

    def _query(self):
        self.tried = time.time()
        r = ask(self.host, self.port, "core")
        if r.startswith("ok"):
            self.at = time.time()
        m = re.search(r"core=(\S+)", r)
        core = m.group(1) if m else ""
        if "1" in self.caps.get("corelist", []) or "loading=" in r:
            self.cores = self.parse_cores(ask(self.host, self.port, "cores"))
        if core in ("None", "") and r.startswith("ok"):
            self.switching = True       # no core answering yet: keep the last one, re-open nothing
            return
        self.switching = False
        m = re.search(r"slot1=(\S+)", r)
        self.slot1 = m.group(1) if m else ""
        ports = ""
        if core in ("mega65", "c64", "amiga", "vixen32"):
            m = re.search(r"ports=(\w+)", ask(self.host, self.port, "inputs"))
            ports = m.group(1) if m else ""
        self.ports = ports
        if time.time() - self.caps_at > 30 or core != self.core:
            self.caps, self.caps_at = self.parse_caps(ask(self.host, self.port, "caps")), time.time()
        if core and core != self.core:
            log("core: %s" % core)
            self.core = core
        if not self.core:
            return
        self.fam = "x16" if self.core == "x16" else "zxn" if self.core_id(self.core) == 6 else "m65"
        self.zxn_server = ""
        self.x16cfg = self.parse_x16(ask(self.host, self.port, "x16 status")) if self.fam == "x16" else None
        if self.fam == "zxn":
            zs = ask(self.host, self.port, "zxn status")
            m = re.search(r"\bhz=(\d+)", zs)
            if m:
                self.hz = int(m.group(1))
            m = re.search(r"\besp_server=([0-9A-Za-z.:-]+):(\d+)\b", zs)
            if m:
                self.zxn_server = "%s:%s" % (m.group(1), m.group(2))
        key = ("zxn60" if self.hz == 60 else "zxn") if self.fam == "zxn" else self.core
        if key != self.key:
            self.key = key
            for f in self.listeners:
                try:
                    f(key)
                except Exception as e:
                    log("core listener:", repr(e))

    def core_id(self, name):
        """the core id of a core name: the registry's (m65d `cores`), else the flash cores' own"""
        for c in (self.cores or {}).get("cores", []):
            if c.get("name") == name:
                return c.get("id")
        return {"mega65": 1, "c64": 2, "amiga": 3, "vixen32": 4, "x16": 5, "next": 6}.get(name)

    def run(self):
        while True:
            self.ev.wait(2.0)
            self.ev.clear()
            if time.time() - self.asked > 5.0 and not self.active() and time.time() - self.at < 10.0:
                continue
            if not self.paused():
                self.query()


class Power:
    """The rig's power through its smart plug: --power-on-cmd / --power-off-cmd (both needed) and
    --power-status-cmd (prints ON or OFF), argv lists split here, run without a shell; the page only
    picks on / off / cut.  Off is a clean shutdown first: m65d `poweroff` (it tells the core's
    screen), then the plug only once the module has stopped answering ping: MIN_FAILS failed pings in
    a row, PING_S apart, and at least MIN_WAIT s after the request.  A module that still answers
    LIMIT s after the request keeps its power (the page says so).  m65d unreachable: no shutdown, no
    cut; only "cut power anyway" (op cut with confirm = CUT_CONFIRM, and only while m65d does not
    answer) switches the plug off without one.  One action at a time; the state lives here, so every
    page sees the same.  State: on, off, shutting down, starting, unknown."""
    MIN_FAILS = 5
    MIN_WAIT = 20.0
    LIMIT = 120.0
    PING_S = 1.0
    UP_LIMIT = 180.0        # power on: the module's boot is followed this long
    STATUS_S = 15.0         # the plug's status is asked at most this often while m65d is silent
    ANSWER_S = 15.0         # an m65d answer younger than this: the module runs
    CUT_CONFIRM = "cut power anyway"

    def __init__(self, host, port, on_cmd, off_cmd, status_cmd, ping_cmd, coreinfo):
        self.host, self.port = host, port
        self.on_cmd, self.off_cmd, self.status_cmd = on_cmd, off_cmd, status_cmd
        self.ping_cmd = [host if w == "{host}" else w for w in ping_cmd]
        self.enabled = bool(on_cmd and off_cmd)
        self.ci = coreinfo
        self.lock = threading.Lock()
        self.job = None                 # {op, t0, done, ok, result}
        self.state = "unknown"
        self.plug, self.plug_at = "", 0.0   # ON / OFF as the status command said last ("" = not known)
        self.quiet_since = 0.0          # the plug went off here: older m65d answers do not count
        self.up_since = 0.0
        self.msg = ""                   # a warning shown with the state
        self.lines = []                 # the power log: "HH:MM:SS text"
        self.timings = {}               # the last action's step times (s after its request)
        self.seen = 0.0                 # a page polled /state here: the state is followed faster
        if self.enabled:
            threading.Thread(target=self.watch, daemon=True).start()

    def note(self, text):
        self.lines = (self.lines + [time.strftime("%H:%M:%S ") + text])[-60:]
        log("power:", text)

    @staticmethod
    def run(argv, timeout=30.0):
        """-> (ok, first line of the output)"""
        try:
            r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)[:200]
        out = (r.stdout.strip() or r.stderr.strip()).splitlines()
        return r.returncode == 0, ((out[0] if out else "") + ("" if r.returncode == 0 else " (exit %d)" % r.returncode))[:200]

    def ping(self):
        """True while the module answers one ping"""
        try:
            return subprocess.run(self.ping_cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def plug_status(self):
        if not self.status_cmd:
            return ""
        ok, out = self.run(self.status_cmd)
        m = re.search(r"\b(ON|OFF)\b", out, re.I) if ok else None
        self.plug, self.plug_at = (m.group(1).upper() if m else ""), time.time()
        if not m:
            self.note("plug status unreadable: %s" % out)
        return self.plug

    def answers(self):
        """m65d answered CoreInfo lately (and after the last cut)"""
        return self.ci.at > max(time.time() - self.ANSWER_S, self.quiet_since)

    def busy(self):
        j = self.job
        return bool(j and not j["done"])

    def off(self):
        """the rig is off: nothing is sent to the module, the dongle stays closed"""
        return self.enabled and self.state == "off"

    def blocked(self):
        """keys, mouse, commands and file jobs are held back (powered off, going down, not up yet)"""
        return self.enabled and (self.state in ("off", "shutting down") or
                                 self.state == "starting" and not self.answers())

    def watch(self):
        while True:
            if not self.busy():
                try:
                    self.refresh()
                except Exception as e:      # the state must keep following
                    log("power:", repr(e))
            time.sleep(2.0 if time.time() - self.seen < 5.0 else 10.0)

    def refresh(self):
        now = time.time()
        if self.answers():
            self.msg = ""
            if self.plug == "OFF" and self.status_cmd and now - self.plug_at > self.STATUS_S:
                self.plug_status()
            if self.plug == "OFF":
                self.msg = "the plug status says OFF while m65d answers: check --power-status-cmd"
            self.state = "on"
            return
        if self.status_cmd and now - self.plug_at > self.STATUS_S:
            self.plug_status()
        if self.plug == "OFF":
            self.state = "off"
        elif self.plug == "ON":
            if self.state == "off":
                self.state, self.up_since = "starting", now     # switched on elsewhere
            elif self.state != "starting" or now - self.up_since > self.UP_LIMIT:
                self.state = "on"           # m65d silent with the plug on: "Cut power anyway" is offered
        elif self.state not in ("off", "starting"):
            self.state = "unknown"

    def snapshot(self, lines=12):
        j = self.job or {}
        busy = self.busy()
        m65d = self.answers()
        silent = not m65d and self.ci.tried > self.ci.at        # asked lately, no answer
        return {"enabled": self.enabled, "state": self.state, "plug": self.plug, "m65d": m65d,
                "busy": busy, "op": j.get("op", ""), "ok": j.get("ok"), "result": j.get("result", ""),
                "msg": self.msg, "log": self.lines[-lines:], "timings": self.timings,
                "can_cut": not busy and self.state != "off" and silent}

    def start(self, op, confirm, who):
        """-> (ok, message); the action runs in a thread of its own"""
        with self.lock:
            if self.busy():
                return False, "busy: power %s is running" % self.job["op"]
            if op == "off":
                if confirm is not True:
                    return False, "power off needs the confirmation"
                if self.state == "off":
                    return False, "already off"
            elif op == "cut":
                if confirm != self.CUT_CONFIRM:
                    return False, "cut power anyway needs its confirmation"
            elif op == "on":
                if self.state == "on" and self.answers():
                    return False, "already on"
            else:
                return False, "unknown power action"
            self.job = {"op": op, "t0": time.time(), "done": False, "ok": None, "result": ""}
            self.timings = {}
            self.state, self.msg = ("starting" if op == "on" else "shutting down"), ""
        threading.Thread(target=getattr(self, "do_" + op), args=(who,), daemon=True).start()
        return True, {"on": "powering on", "off": "shutting the module down; the plug follows once it is silent",
                      "cut": "cutting the power"}[op]

    def finish(self, ok, result, state=None):
        self.note(result)
        if state is None:
            self.plug_at = 0.0
            self.refresh()
        else:
            self.state = state
        self.job.update(done=True, ok=ok, result=result)

    def cut(self, t_req):
        """switch the plug off -> state"""
        ok, out = self.run(self.off_cmd)
        self.quiet_since = time.time()
        self.timings["cut"] = round(time.time() - t_req, 1)
        self.note("plug off command: %s" % (out or ("ok" if ok else "failed")))
        st = self.plug_status()
        if st:
            self.note("plug status: %s" % st)
        return ok, "off" if st == "OFF" or (ok and not st) else "unknown"

    def do_off(self, who):
        self.note("power off requested (%s): m65d poweroff" % who)
        r = ask(self.host, self.port, "poweroff", timeout=5.0)
        if not r.startswith("ok"):
            why = "m65d refused the shutdown: %s" % r[:80] if r else "m65d unreachable, the module was not asked to shut down"
            return self.finish(False, "NOT powered off: %s; power left ON%s" % (
                why, "" if r else " (a hung module: 'Cut power anyway')"))
        t_req = time.time()
        self.note("m65d: %s; waiting until the module stops answering ping" % r)
        fails, first, last = 0, None, 0.0
        while True:
            pause = last + self.PING_S - time.time()
            if pause > 0:
                time.sleep(pause)
            last = time.time()
            alive = self.ping()
            el = time.time() - t_req
            if alive:
                if fails:
                    self.note("the module answers again (%.1f s) after %d failed pings" % (el, fails))
                fails, first = 0, None
            else:
                fails += 1
                if fails == 1:
                    first = el
                    self.note("first failed ping %.1f s after the request" % el)
            if fails >= self.MIN_FAILS and el >= self.MIN_WAIT:
                break
            if el >= self.LIMIT and not fails:
                self.timings = {"limit": round(el, 1)}
                return self.finish(False, "NOT powered off: the module still answers %.0f s after the shutdown "
                                          "request; power left ON" % el)
        self.timings = {"first_fail": round(first, 1), "fails": fails}
        self.note("module silent since %.1f s (%d failed pings in a row): switching the plug off at %.1f s"
                  % (first, fails, el))
        ok, state = self.cut(t_req)
        if not ok:
            return self.finish(False, "the plug off command failed (the module is down)", state)
        self.finish(True, "powered off: module silent %.1f s after the request, plug off at %.1f s"
                    % (first, self.timings["cut"]), state)

    def do_cut(self, who):
        t_req = time.time()
        if ask(self.host, self.port, "core", timeout=3.0):
            return self.finish(False, "NOT cut: m65d answers (use Power off, the clean shutdown)")
        alive = self.ping()
        self.note("cut power anyway, confirmed (%s): m65d unreachable, the module %s ping"
                  % (who, "still answers" if alive else "does not answer"))
        ok, state = self.cut(t_req)
        self.finish(ok, "power cut without a shutdown" if ok else "the plug off command failed", state)

    def do_on(self, who):
        self.note("power on requested (%s)" % who)
        t0 = time.time()
        ok, out = self.run(self.on_cmd)
        self.note("plug on command: %s" % (out or ("ok" if ok else "failed")))
        if not ok:
            return self.finish(False, "the plug on command failed")
        st = self.plug_status()
        if st:
            self.note("plug status: %s" % st)
        self.up_since, pinged = time.time(), False
        while time.time() - t0 < self.UP_LIMIT:
            time.sleep(1.0)
            if not pinged and self.ping():
                pinged = True
                self.timings["ping"] = round(time.time() - t0, 1)
                self.note("the module answers ping %.0f s after the request" % (time.time() - t0))
            m = re.search(r"core=(\S+)", ask(self.host, self.port, "core", timeout=2.0))
            if m and m.group(1) != "None":
                el = round(time.time() - t0, 1)
                self.timings["m65d"] = el
                self.ci.poke()
                cid = self.ci.core_id(m.group(1))
                self.note("m65d reachable %.0f s after the request, core %s (id %s)" % (el, m.group(1), cid))
                return self.finish(True, "powered on: module up after %.0f s, core %s (id %s)"
                                   % (el, m.group(1), cid), "on")
        self.finish(False, "plug on, but m65d did not answer within %.0f s" % self.UP_LIMIT, "on")


SAFE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")


def safe_name(n):
    """a file name the page may use: letters, digits, . _ -, 1-64 characters, no leading . or -"""
    return isinstance(n, str) and bool(SAFE_NAME.match(n)) and ".." not in n


CARD_CHARS = re.compile(r'^[^\x00-\x1f\x7f/\\"]+$')


def card_name(n):
    """one name as a card listing shows it (FAT short name like 911001~1.BIN, or a long name with spaces,
    lower case, ~ + ...): printable, no / \\ ", not . or .., no leading - or blank, at most 255"""
    return (isinstance(n, str) and 0 < len(n) <= 255 and bool(CARD_CHARS.match(n)) and n not in (".", "..")
            and not n.startswith("-") and n == n.strip())


def ftp_name(n):
    """a MEGA65 card name mega65_ftp can take (it reads its command arguments with %s: no blanks)"""
    return card_name(n) and " " not in n


def safe_path(p):
    """an X16 card path: card names separated by '/', optionally starting with '/' ("" or "/" = the
    root).  m65d takes the rest of the x16card line as the path (web_daemon_interface.md N7)."""
    if not isinstance(p, str) or len(p) > 255:
        return False
    parts = [x for x in p.split("/") if x]
    return all(card_name(x) for x in parts) and "//" not in p.strip("/")


def local_name(n):
    """the spool's name for a file fetched from a card: letters, digits, . _ - only"""
    return re.sub(r"[^A-Za-z0-9._-]", "_", n).lstrip(".-")[:64] or "file"


def mon_read(host, port, addr, length, timeout=2.0):
    """`length` bytes from the MEGA65's memory through its serial monitor (m65io's TCP pipe), in
    256-byte M commands; raises OSError when a reply is incomplete"""
    out = b""
    for page in range(addr, addr + length, 256):
        with socket.create_connection((host, port), timeout=3) as s:
            s.sendall(("M%x\r" % page).encode())
            s.settimeout(0.3)
            buf, t0, rows = b"", time.time(), {}
            want = [page + 16 * i for i in range(16)]
            while time.time() - t0 < timeout and any(w not in rows for w in want):
                try:
                    d = s.recv(65536)
                    if d:
                        buf += d
                except socket.timeout:
                    pass
                rows = {int(a, 16): bytes.fromhex(b)
                        for a, b in re.findall(r":([0-9A-F]{8}):([0-9A-F]{32})", buf.decode("latin-1"))}
        if any(w not in rows for w in want):
            raise OSError("monitor read of $%x incomplete" % page)
        out += b"".join(rows[w] for w in want)
    return out[:length]


def screen_text(code):
    """a screen code of the upper-case set as text (enough to read READY.): letters, digits, . and
    blanks (the blinking cursor is a reversed blank); everything else '?'"""
    c = code & 0x7F if code in (0xA0,) or 0x81 <= code <= 0x9A else code
    if c in (0x20, 0xA0):
        return " "
    if 1 <= c <= 26:
        return chr(64 + c)
    if 0x30 <= c <= 0x39 or c in (0x2E, 0x20, 0x2C, 0x3A, 0x22, 0x24, 0x28, 0x29):
        return chr(c)
    return "?"


class Jobs:
    """File and program transfers, one at a time, in a thread; the page polls GET /job.
    MEGA65: the host tools over the module's monitor port (m65: load + run a PRG, MEGA65 or C64 mode;
    mega65_ftp: the SD card).  While one of them owns the MEGA65 the page's keys, mouse and the
    character set reads are held back.  X16: m65d's x16card commands, files copied with scp into
    the module's upload directory (ext/x16/web_daemon_interface.md).  Uploads live in the spool
    directory (never executed here); names are checked by safe_name / safe_path."""
    TOOL_TIMEOUT = 300

    def __init__(self, a, keys, mouse, chargen, coreinfo, m65):
        self.host, self.ctl_port, self.mon_port = a.m65, a.ctl_port, a.mon_port
        self.spool = os.path.abspath(a.spool)
        self.out = os.path.join(self.spool, "out")
        os.makedirs(self.out, mode=0o700, exist_ok=True)
        self.m65_tool, self.ftp_tool, self.scp = a.m65_tool, a.ftp_tool, a.scp
        self.ssh_user, self.max_upload = a.ssh_user, a.max_upload
        self.RESET_WAIT = a.reset_wait
        self.keys, self.mouse, self.chargen, self.coreinfo, self.m65 = keys, mouse, chargen, coreinfo, m65
        self.lock = threading.Lock()
        self.job = {"op": "", "state": "idle", "msg": "", "result": None, "t0": 0.0, "t1": 0.0}

    def tools(self):
        return {"m65": bool(self.m65_tool and os.access(self.m65_tool, os.X_OK)),
                "ftp": bool(self.ftp_tool and os.access(self.ftp_tool, os.X_OK))}

    def state(self):
        with self.lock:
            j = dict(self.job)
        if j["state"] == "running":
            j["secs"] = round(time.time() - j["t0"], 1)
        return j

    # ---- the spool
    def store(self, name, rfile, length):
        """an upload into the spool -> (ok, message)"""
        if not safe_name(name):
            return False, "bad file name (letters, digits, . _ -, up to 64)"
        if length <= 0 or length > self.max_upload:
            return False, "file too large (at most %d bytes)" % self.max_upload
        part = os.path.join(self.spool, name + ".part")
        left = length
        with open(part, "wb") as f:
            while left > 0:
                d = rfile.read(min(left, 1 << 16))
                if not d:
                    break
                f.write(d)
                left -= len(d)
        if left:
            os.unlink(part)
            return False, "upload incomplete"
        os.replace(part, os.path.join(self.spool, name))
        self.trim()
        return True, "%d bytes" % length

    def trim(self, keep=40, total=512 << 20):
        """the spool holds at most `keep` files and `total` bytes: the oldest go"""
        fs = []
        for d in (self.spool, self.out):
            for n in os.listdir(d):
                p = os.path.join(d, n)
                if os.path.isfile(p):
                    st = os.stat(p)
                    fs.append((st.st_mtime, st.st_size, p))
        fs.sort(reverse=True)
        size = 0
        for i, (_, sz, p) in enumerate(fs):
            size += sz
            if i >= keep or size > total:
                try:
                    os.unlink(p)
                except OSError:
                    pass

    # ---- jobs
    # the MEGA65 card's system files (ROM, system disk, HYPPO utilities, cores): never overwritten or deleted here
    PROTECTED = re.compile(r"(?i)^(MEGA65\.(ROM|D81)|.*\.(M65|COR|BIT))$")
    OPS = {"m65_run": "mega65", "sd_put": "mega65", "sd_ls": "mega65", "sd_get": "mega65", "sd_del": "mega65",
           "sd_mount": "mega65", "x16_put": "x16card", "x16_ls": "x16card", "x16_get": "x16card",
           "x16_rm": "x16card", "type": "", "x16_loadrun": "", "x16_prg": "x16prg",
           "zxn_put": "zxncard", "zxn_ls": "zxncard", "zxn_get": "zxncard", "zxn_rm": "zxncard",
           "zxn_mkdir": "zxncard"}

    def start(self, body):
        op = body.get("op")
        if op not in self.OPS:
            return False, "unknown operation"
        if "name" in body:
            # uploads (the spool) take strict names; names from the MEGA65 card listing as mega65_ftp shows them
            ok = (ftp_name if op in ("sd_get", "sd_del", "sd_mount") else safe_name)(body["name"])
            if not ok:
                return False, "bad file name"
        if "path" in body and not safe_path(body["path"]):
            return False, "bad path"
        if body.get("clear") not in (None, "new", "reset"):
            return False, "bad clear option"
        if "force" in body and body["force"] is not True:
            return False, "bad force option"
        if op.startswith("x16") and " " in body.get("path", "") and "rest" not in self.coreinfo.caps.get("x16cardpath", []):
            return False, "this m65d cannot take card names with blanks (no x16cardpath=rest in caps)"
        if op in ("m65_run", "sd_put", "x16_put", "x16_prg", "zxn_put") and not os.path.isfile(os.path.join(self.spool, body.get("name", ""))):
            return False, "no such upload"
        if op in ("sd_put", "sd_del") and self.PROTECTED.match(body.get("name", "")):
            return False, "a MEGA65 system file: not from the browser (use the machine's own tools)"
        need = self.OPS[op]
        if need == "mega65":
            t = self.tools()
            if not t["ftp" if op.startswith("sd_") else "m65"]:
                return False, "not available: the MEGA65 host tool is not installed on this server"
            if self.coreinfo.core and self.coreinfo.core != "mega65":
                return False, "the MEGA65 core is not running (now: %s)" % self.coreinfo.core
        if need == "x16prg" and "1" not in self.coreinfo.caps.get("x16prg", []):
            return False, "not available on this daemon / bitstream (x16prg)"
        if need == "zxncard":
            self.coreinfo.fresh(2.0)                # the core of this moment (a switch behind the page's back)
            if self.coreinfo.fam != "zxn":
                return False, "the Next-compatible core is not running"
            want = op[4:]
            if want not in self.coreinfo.caps.get("zxncard", []):
                return False, "not available on this daemon (m65d has no zxncard %s)" % want
        if need == "x16card":
            have = self.coreinfo.caps.get("x16card", [])
            want = {"x16_put": "put", "x16_ls": "ls", "x16_get": "get", "x16_rm": "rm"}[op]
            if want not in have:
                return False, "not available on this daemon (m65d has no x16card %s)" % want
        with self.lock:
            if self.job["state"] == "running":
                return False, "busy: %s is running" % self.job["op"]
            self.job = {"op": op, "state": "running", "msg": "", "result": None, "t0": time.time(), "t1": 0.0}
        threading.Thread(target=self.run, args=(op, body), daemon=True).start()
        return True, "started"

    def finish(self, ok, msg, result=None):
        with self.lock:
            self.job.update(state="done" if ok else "error", msg=msg, result=result, t1=time.time())
        log("job %s: %s %s" % (self.job["op"], "ok" if ok else "ERROR", msg))

    def progress(self, msg):
        with self.lock:
            self.job["msg"] = msg

    def run(self, op, body):
        try:
            getattr(self, "op_" + op)(body)
        except Exception as e:                  # report, never kill the server
            self.finish(False, "internal error: %r" % e)
        finally:
            self.keys.busy = self.mouse.busy = self.chargen.busy = None

    def screen(self):
        """the MEGA65's text screen as lines, read through the monitor (VIC-IV registers, then screen
        RAM); None when it cannot be read or is not a plain 8-bit text screen"""
        try:
            vic = mon_read(self.host, self.mon_port, 0xFFD3000, 256)
            addr = vic[0x60] | vic[0x61] << 8 | vic[0x62] << 16
            step, width, rows = vic[0x58] | vic[0x59] << 8, vic[0x5E], vic[0x7B] + 1
            if vic[0x54] & 1 or vic[0x11] & 0x20 or not (20 <= width <= 100) or not (10 <= rows <= 60) \
                    or not (width <= step <= 256):
                return None             # 16-bit characters, bitmap mode or nonsense: no BASIC screen
            ram = mon_read(self.host, self.mon_port, addr, step * rows)
        except (OSError, ValueError, IndexError):
            return None
        return ["".join(screen_text(c) for c in ram[r * step:r * step + width]).rstrip() for r in range(rows)]

    def at_ready(self):
        """("ready" | "busy" | "unknown", the last line with text): ready = the last line with text on the
        MEGA65's screen is READY. (BASIC printed its prompt and nothing came after it)"""
        lines = self.screen()
        if lines is None:
            return "unknown", ""
        last = next((l.strip() for l in reversed(lines) if l.strip()), "")
        return ("ready" if last == "READY." else "busy"), last

    def need_ready(self, body, what):
        """MEGA65: True when the screen shows the READY prompt or the page confirmed (force); otherwise the
        job ends with a question for the page (result "confirm": the same job with force)"""
        if body.get("force"):
            return True
        self.progress("checking for the READY prompt")
        state, last = self.at_ready()
        if state == "ready":
            return True
        why = ("the MEGA65's screen does not end in READY. (last line: %r): a program seems to be running"
               % last[:40]) if state == "busy" else "the READY check failed (screen not readable)"
        self.finish(False, "%s. %s anyway?" % (why, what), {"confirm": dict(body, force=True), "screen": last})
        return False

    def tool(self, argv):
        """a MEGA65 host tool: the page's keys / mouse wait meanwhile -> (ok, output)"""
        self.keys.release()
        self.mouse.release()
        self.keys.busy = self.mouse.busy = self.chargen.busy = argv[0]
        log("tool:", " ".join(argv))
        self.cancelled = False
        try:
            p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 cwd=self.spool)
            self.proc = p
            try:
                out, _ = p.communicate(timeout=self.TOOL_TIMEOUT)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
                return False, "%s gave no result within %d s and was stopped" % (os.path.basename(argv[0]),
                                                                                    self.TOOL_TIMEOUT)
        except OSError as e:
            return False, str(e)
        finally:
            self.proc = None
            self.keys.busy = self.mouse.busy = self.chargen.busy = None     # the monitor is free again
        if self.cancelled:
            return False, "stopped by Reset"
        return p.returncode == 0, out.decode("latin-1", "replace")

    def cancel(self):
        """Reset pressed while a host tool owns the MEGA65: stop the tool (its job ends with an error)
        -> True when one was running"""
        p = getattr(self, "proc", None)
        if p is None:
            return False
        self.cancelled = True
        log("tool stopped by Reset (pid %d)" % p.pid)
        try:
            p.terminate()
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()
        except OSError:
            pass
        return True

    def dev(self):
        return "tcp#%s:%d" % (self.host, self.mon_port)

    RESET_WAIT = 8.0                    # m65d reset -> the MEGA65 at READY again (HYPPO + BASIC)
    REFUSED = "refusing to start helper"

    def ftp(self, *cmds):
        argv = [self.ftp_tool, "-l", self.dev()]
        for c in cmds + ("exit",):
            argv += ["-c", c]
        return self.tool(argv)

    @staticmethod
    def last_lines(out, n=3):
        return " | ".join(l.strip() for l in out.strip().splitlines()[-n:])

    @staticmethod
    def tool_error(out):
        """the first ERRO / CRIT line of a mega65-tools log (their lines: TIMESTAMP LEVEL text)"""
        m = re.search(r"(?m)^\S*\s*(ERRO|CRIT)\s+(.*)$", out)
        return m.group(2).strip() if m else ""

    def monitor(self, line):
        """one line to the MEGA65 serial monitor (m65io's TCP pipe); errors ignored"""
        try:
            with socket.create_connection((self.host, self.mon_port), timeout=3) as s:
                s.sendall((line + "\r").encode())
                time.sleep(0.2)
        except OSError:
            pass

    MENU_MARK = "EXIT TO BASIC 65"      # a line of the MEGA65 menu system (the card's AUTOBOOT)

    def after_reset(self):
        """wait until the reset MEGA65 shows READY.  A card that boots the MEGA65 menu system shows its
        menu instead: leave it with "/" (its own EXIT TO BASIC 65), wait for READY and type NEW, so
        the card tool finds the memory free.  Any other program is left alone (the tool then refuses)."""
        t0 = time.time()
        left = False
        while time.time() - t0 < self.RESET_WAIT + 14.0:
            time.sleep(1.0)
            lines = self.screen()
            if lines is None:
                continue
            last = next((l.strip() for l in reversed(lines) if l.strip()), "")
            if last == "READY." and time.time() - t0 >= 2.0:
                if left:
                    self.progress("typing NEW (the menu system's loader is cleared)")
                    self.ctl("type NEW\\n")
                    time.sleep(1.0)
                return
            if not left and any(self.MENU_MARK in l.upper() for l in lines):
                self.progress("the card booted the MEGA65 menu system: leaving it to BASIC (/)")
                time.sleep(1.0)
                self.ctl("type /")
                left = True

    def ftp_job(self, body, *cmds):
        """mega65_ftp with the page's choice for a program in memory: body["clear"] = "new" (type NEW at
        the READY prompt first) or "reset" (m65d reset, wait for READY).  mega65_ftp's -F (overwrite
        the program in memory) is never used: the same check protects a running flash utility
        (mega65_ftp.c load_helper).  -> (ok, out), or None after finishing the job with "refused"."""
        clear = body.get("clear")
        if clear == "new" and not self.need_ready(body, "Type NEW and retry"):
            return None
        if clear == "new":
            self.progress("typing NEW (the program in memory is cleared)")
            self.keys.release()
            self.ctl("type NEW\\n")
            time.sleep(1.0)
        elif clear == "reset":
            self.progress("resetting the MEGA65, waiting for READY")
            self.keys.release()
            self.ctl("reset")
            self.after_reset()
        ok, out = self.ftp(*cmds)
        if self.REFUSED in out:
            self.monitor("t0")          # mega65_ftp left the CPU in trace mode (t1) when it refused
            retry = {k: v for k, v in body.items() if k != "clear"}
            if clear == "reset":
                state, last = self.at_ready()
                if state == "busy":
                    msg = ("still refused after the reset: the card started a program by itself (AUTOBOOT; "
                           "the screen's last line: %r). Leave that program to BASIC (the MEGA65 menu system: "
                           "press /), then use NEW and retry." % last[:40])
                else:
                    msg = ("still refused after the reset, although the screen shows %s. Type NEW, then retry."
                           % ("READY." if state == "ready" else "nothing readable"))
                self.finish(False, msg, {"retry": retry, "only": "new"})
            elif clear:
                self.finish(False, "still refused after NEW: something is still in the MEGA65's memory. "
                                   "Try Reset and retry.", {"retry": retry, "only": "reset"})
            else:
                self.finish(False, "mega65_ftp refused: a program is in the MEGA65's memory. Listing or "
                                   "copying needs that memory: the program is lost.", {"retry": retry})
            return None
        return ok, out

    def op_m65_run(self, body):
        name, c64 = body["name"], body.get("mode") == "c64"
        if not self.need_ready(body, "Load %s and type RUN" % name):
            return
        argv = [self.m65_tool, "-l", self.dev()] + (["-4"] if c64 else []) + [name]
        self.progress("loading %s%s" % (name, " in C64 mode" if c64 else ""))
        ok, out = self.tool(argv)
        err = self.tool_error(out)
        if not ok or err or not re.search(r"(?m)\bloaded\s*$", out):
            return self.finish(False, "m65: " + (err or self.last_lines(out)))
        # m65's own -r puts RUN into the keyboard buffer as its very last act and exits: over the
        # module's monitor port that RUN was lost (board 2026-12-04: "REM M65 INJECTING", READY, the
        # program in memory but not started).  m65d types RUN instead, once BASIC took m65's REM line.
        time.sleep(0.8)
        r = self.ctl("type RUN\\n")
        blind = " (into whatever was running: confirmed without READY)" if body.get("force") else ""
        self.finish(r.startswith("ok"), ("%s loaded%s, RUN typed%s" % (name, " in C64 mode" if c64 else "", blind))
                    if r.startswith("ok") else "%s loaded, typing RUN failed: %s" % (name, r or "m65d unreachable"))

    def ftp_result(self, ok, out, good):
        err = self.tool_error(out)
        bad = re.search(r"(?im)^.*\b(error|failed|not found|could not)\b.*$", out)
        return ok and not err and not bad and good, "mega65_ftp: " + (err or (bad.group(0).strip() if bad else
                                                                            self.last_lines(out)))

    def op_sd_put(self, body):
        name = body["name"]
        cmds = ["put %s %s" % (name, name)] + (["mount %s" % name] if body.get("mount") else [])
        self.progress("copying %s to the SD card (the MEGA65 resets afterwards)" % name)
        r = self.ftp_job(body, *cmds)
        if r is None:
            return
        ok, msg = self.ftp_result(r[0], r[1], True)
        self.finish(ok, ("%s copied%s" % (name, " and mounted" if body.get("mount") else "")) if ok else msg)

    DIRLINE = re.compile(r"^\s*(<DIR>|\d+)\s*\|\s*([\d-]+ [\d:]+)\s*\|\s*(\S[^|]*?)\s*\|\s*(.*?)\s*$")

    def op_sd_ls(self, body):
        self.progress("reading the SD card's directory (the MEGA65 resets afterwards)")
        r = self.ftp_job(body, "dir")
        if r is None:
            return
        ents = []
        for line in r[1].splitlines():
            m = self.DIRLINE.match(line)
            if m:
                ents.append({"name": m.group(3), "long": m.group(4), "dir": m.group(1) == "<DIR>",
                             "size": 0 if m.group(1) == "<DIR>" else int(m.group(1)), "date": m.group(2)})
        ok, msg = self.ftp_result(r[0], r[1], bool(ents))
        self.finish(ok, "%d entries" % len(ents) if ok else msg, {"dir": "/", "entries": ents})

    def op_sd_get(self, body):
        name = body["name"]
        local = local_name(name)
        dst = os.path.join(self.out, local)
        self.progress("reading %s from the SD card" % name)
        r = self.ftp_job(body, "get %s %s" % (name, dst))
        if r is None:
            return
        ok, msg = self.ftp_result(r[0], r[1], os.path.isfile(dst))
        self.finish(ok, ("%s ready" % name) if ok else msg, {"download": local})

    def op_sd_del(self, body):
        r = self.ftp_job(body, "del %s" % body["name"])
        if r is None:
            return
        ok, msg = self.ftp_result(r[0], r[1], "successfully deleted" in r[1])
        self.finish(ok, ("%s deleted" % body["name"]) if ok else msg)

    def op_sd_mount(self, body):
        r = self.ftp_job(body, "mount %s" % body["name"])
        if r is None:
            return
        ok, msg = self.ftp_result(r[0], r[1], True)
        self.finish(ok, ("%s mounted" % body["name"]) if ok else msg)

    # ---- X16 card through m65d
    def ctl(self, line, timeout=120.0):
        return ask(self.host, self.ctl_port, line, timeout=timeout)

    def target(self):
        return "%s@%s" % (self.ssh_user, self.host)

    def copy(self, src, dst):
        argv = [self.scp, "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", src, dst]
        try:
            r = subprocess.run(argv, capture_output=True, timeout=self.TOOL_TIMEOUT, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, str(e)
        return r.returncode == 0, (r.stdout + r.stderr).decode("latin-1", "replace").strip()

    def upload_dir(self):
        d = self.coreinfo.caps.get("x16upload", ["/run/m65/upload"])
        return d[0] if d else "/run/m65/upload"

    # ---- the X16's READY check: m65d `x16state` (caps x16state=1; package 4): "input" = the screen editor
    # waits for a line (READY. or a BASIC INPUT: m65d cannot tell those apart)
    def x16_state(self):
        """x16state's word, or None when no check is possible: an older m65d (no x16state in caps), or
        "unknown" = an X16 bitstream without the RAM peek (board 2026-12-05, t3c: "ok x16state unknown
        (interface version 2: no RAM peek)" at READY) -- the job messages then say they type blind"""
        self.x16_nocheck = ""
        if "1" not in self.coreinfo.caps.get("x16state", []):
            self.x16_nocheck = "this m65d"
            return None
        m = re.match(r"ok x16state (\w+)", self.ctl("x16state", timeout=5.0))
        st = m.group(1) if m else "unknown"
        if st == "unknown":
            self.x16_nocheck = "this X16 bitstream"
            return None
        return st

    def need_ready_x16(self, body, what):
        if body.get("force"):
            return True
        self.progress("checking for the READY prompt (x16state)")
        st = self.x16_state()
        if st is None or st == "input":
            return True
        self.finish(False, "the X16 is not waiting for input (x16state: %s): a program seems to be running. %s anyway?"
                    % (st, what), {"confirm": dict(body, force=True), "screen": st})
        return False

    def wait_x16_input(self, limit=8.0):
        """after a restart: until x16state says input (-> "input"), the last state after `limit` s, or
        None when no check is possible (then the old fixed wait)"""
        t0, st = time.time(), "unknown"
        while time.time() - t0 < limit:
            st = self.x16_state()
            if st is None or st == "input":
                return st
            time.sleep(0.25)
        return st

    def x16_blind(self, body):
        if body.get("force"):
            return " (into whatever was running: confirmed without READY)"
        if getattr(self, "x16_nocheck", ""):
            return " (no READY check with %s: typed into whatever runs)" % self.x16_nocheck
        return ""

    def op_x16_put(self, body):
        name = body["name"]
        d = body.get("path", "")
        self.progress("copying %s to the module" % name)
        ok, out = self.copy(os.path.join(self.spool, name), "%s:%s/%s" % (self.target(), self.upload_dir(), name))
        if not ok:
            return self.finish(False, "scp: " + out[-200:])
        self.progress("writing %s to the X16 card (a running X16 restarts)" % name)
        r = self.ctl("x16card put %s%s" % (name, (" " + d) if d.strip("/") else ""))
        if not r.startswith("ok"):
            return self.finish(False, r or "m65d unreachable")
        if not body.get("run"):
            return self.finish(True, r[3:])
        if self.coreinfo.core != "x16":
            return self.finish(True, r[3:] + "; not started: the X16 core is not running")
        # the put restarted the X16 (cold start): wait for READY, then load and start it
        self.progress("waiting for READY after the restart (x16state)")
        st = self.wait_x16_input()
        if st is None:                          # no check possible: the cold start's fixed wait
            self.progress("waiting for READY, then LOAD and RUN")
            time.sleep(2.5)
        elif st != "input":
            return self.finish(False, "%s; after the restart the X16 did not reach READY (x16state: %s). "
                                      "Load and run it anyway?" % (r[3:], st),
                               {"confirm": {"op": "x16_loadrun", "name": name, "force": True}})
        self.loadrun(name, r[3:] + "; ", body)

    def loadrun(self, name, prefix, body):
        """LOAD"name",8,1 + RUN typed: the PRG from the X16's card (x16card put removed the upload copy)"""
        self.keys.release()
        r2 = self.ctl('type LOAD"%s",8,1\\n' % name)
        r3 = self.ctl("type RUN\\n")
        ok = r2.startswith("ok") and r3.startswith("ok")
        self.finish(ok, prefix + ("LOAD and RUN typed%s" % self.x16_blind(body) if ok else
                                  "typing failed: %s %s" % (r2, r3)))

    def op_x16_loadrun(self, body):
        if not self.need_ready_x16(body, "Type LOAD and RUN"):
            return
        self.loadrun(body["name"], "", body)

    def op_x16_prg(self, body):
        """x16prg (caps x16prg=1): the PRG straight into the X16's RAM and started; the card is not touched"""
        name = body["name"]
        if not self.need_ready_x16(body, "Load %s into memory and start it" % name):
            return
        self.progress("copying %s to the module" % name)
        ok, out = self.copy(os.path.join(self.spool, name), "%s:%s/%s" % (self.target(), self.upload_dir(), name))
        if not ok:
            return self.finish(False, "scp: " + out[-200:])
        self.keys.release()
        r = self.ctl("x16prg %s run" % name)
        self.finish(r.startswith("ok"), (r[3:] + self.x16_blind(body)) if r.startswith("ok") else (r or "m65d unreachable"))

    # the Next's card (m65d zxncard: the X16 card tool's replies, a write holds the core in reset)
    def op_zxn_put(self, body):
        name = body["name"]
        d = body.get("path", "")
        self.progress("copying %s to the module" % name)
        ok, out = self.copy(os.path.join(self.spool, name), "%s:%s/%s" % (self.target(), self.upload_dir(), name))
        if not ok:
            return self.finish(False, "scp: " + out[-200:])
        self.progress("writing %s to the Next card (the Next is held in reset, then restarts)" % name)
        r = self.ctl("zxncard put %s%s" % (name, (" " + d) if d.strip("/") else ""))
        self.finish(r.startswith("ok"), r[3:] if r.startswith("ok") else (r or "m65d unreachable"))

    def op_zxn_ls(self, body):
        self.op_x16_ls(body, "zxncard")

    def op_zxn_get(self, body):
        self.op_x16_get(body, "zxncard")

    def op_zxn_rm(self, body):
        self.op_x16_rm(body, "zxncard")

    def op_zxn_mkdir(self, body):
        path = body.get("path") or ""
        r = self.ctl("zxncard mkdir %s" % path)
        self.finish(r.startswith("ok"), r[3:] if r.startswith("ok") else (r or "m65d unreachable"))

    def op_x16_ls(self, body, tool="x16card"):
        d = body.get("path", "") or "/"
        r = self.ctl("%s ls %s" % (tool, d))
        if not r.startswith("ok"):
            return self.finish(False, r or "m65d unreachable")
        try:
            res = json.loads(r[3:])
        except ValueError:
            return self.finish(False, "unexpected reply: %s" % r[:200])
        self.finish(True, "%d entries" % len(res.get("entries", [])), res)

    def op_x16_get(self, body, tool="x16card"):
        path = body.get("path") or body.get("name")
        r = self.ctl("%s get %s" % (tool, path))
        if not r.startswith("ok ") or len(r.split()) < 2:
            return self.finish(False, r or "m65d unreachable")
        # "ok LOCALPATH SIZE MD5 [CARD NAME]": the local copy has a plain name (package 4: NNN_<name with
        # every character outside [A-Za-z0-9._~-] as _>), the card's own name is the rest of the line
        p = ["ok"] + r[3:].split(" ", 3)
        remote = p[1]
        card = p[4].strip() if len(p) > 4 else ""
        if len(p) > 2 and not p[2].isdigit():
            return self.finish(False, "unexpected %s get reply: %s" % (tool, r[:120]))
        # the remote path is read by scp on the module: only plain names (asked in web_daemon_interface.md N7)
        if not re.match(r"^/[A-Za-z0-9/_.-]*/[A-Za-z0-9_][A-Za-z0-9._~-]*$", remote) or ".." in remote:
            return self.finish(False, "m65d's file name %r cannot be copied safely (needs a plain alias name, "
                                      "web_daemon_interface.md N7)" % remote[:80])
        name = local_name(card or os.path.basename(remote))
        ok, out = self.copy("%s:%s" % (self.target(), remote), os.path.join(self.out, name))
        if ok and len(p) >= 4 and re.match(r"^[0-9a-f]{32}$", p[3]):
            import hashlib
            with open(os.path.join(self.out, name), "rb") as f:
                ok = hashlib.md5(f.read()).hexdigest() == p[3]
            if not ok:
                os.unlink(os.path.join(self.out, name))
                out = "md5 mismatch"
        self.finish(ok, ("%s ready" % (card or name)) if ok else "scp: " + out[-200:], {"download": name})

    def op_x16_rm(self, body, tool="x16card"):
        path = body.get("path") or body.get("name")
        r = self.ctl("%s rm %s" % (tool, path))
        self.finish(r.startswith("ok"), r[3:] if r.startswith("ok") else (r or "m65d unreachable"))

    def op_type(self, body):
        text = body.get("text", "")
        if not isinstance(text, str):
            return self.finish(False, "no text")
        text = "".join(ch for ch in text.replace("\r\n", "\n").replace("\r", "\n")
                       if ch == "\n" or 32 <= ord(ch) < 127)[:4000]
        if not text:
            return self.finish(False, "nothing to type (printable ASCII and line ends only)")
        core = self.coreinfo.core
        if core == "mega65" and not self.need_ready(body, "Type the text"):
            return
        if core == "x16" and not self.need_ready_x16(body, "Type the text"):
            return
        blind = (self.x16_blind(body) if core == "x16" else
                 " (into whatever was running: confirmed without READY)" if body.get("force") else "")
        self.keys.release()
        n = 0
        for i in range(0, len(text), 80):
            chunk = text[i:i + 80].replace("\\", "").replace("\n", "\\n")
            r = self.ctl("type " + chunk)
            if not r.startswith("ok"):
                return self.finish(False, "after %d characters: %s" % (n, r or "m65d unreachable"))
            n += len(text[i:i + 80])
            self.progress("%d of %d characters queued" % (n, len(text)))
        self.finish(True, "%d characters typed%s" % (n, blind))


class Chargen:
    """The upper-case / graphics character set (2 KB at $2D000 in the MEGA65's ROM), read once
    through the serial monitor port of the module (m65io, TCP 4510) and kept."""

    def __init__(self, host):
        self.host = host
        self.data = None
        self.busy = None                # a host tool owns the monitor: no reads meanwhile
        self.lock = threading.Lock()

    def read256(self, addr):
        import re
        with socket.create_connection((self.host, getattr(self, "port", 4510)), timeout=3) as s:
            s.sendall(("M%x\r" % addr).encode())
            s.settimeout(0.3)
            out, t0, rows = b"", time.time(), {}
            while time.time() - t0 < 2.0 and len(rows) < 16:
                try:
                    d = s.recv(65536)
                    if d:
                        out += d
                except socket.timeout:
                    pass
                rows = {int(a, 16): bytes.fromhex(b)
                        for a, b in re.findall(r":([0-9A-F]{8}):([0-9A-F]{32})", out.decode("latin-1"))}
        want = [addr + 16 * i for i in range(16)]
        if any(a not in rows for a in want):
            raise OSError("monitor read of $%x incomplete" % addr)
        return b"".join(rows[a] for a in want)

    def get(self):
        with self.lock:
            if self.data is None:
                if self.busy:
                    return None
                try:
                    d = b"".join(self.read256(0x2D000 + 256 * i) for i in range(8))
                except (OSError, ValueError) as e:
                    log("chargen:", e)
                    return None
                if d[8:16] == bytes(8) or len(d) != 2048:      # screen code 1 ("A") must not be empty
                    log("chargen: no character set at $2D000")
                    return None
                self.data = d
                log("chargen read from the MEGA65 (2048 bytes)")
            return self.data


class Keys:
    """The page's held keys.  MEGA65 and the other cores: the MEGA65 matrix (`keys`, `restore`).  The X16
    core: the PC keys themselves in press order (`pckeys`; with an m65d that lacks it, `keys` with the
    keys that survive the matrix round trip, modifiers one step ahead of their key)."""

    def __init__(self, m65, core=lambda: "", fam=lambda: ""):
        self.m65 = m65
        self.core = core                # -> name of the running core ("x16", "mega65", ...)
        self.fam = fam                  # -> its family: the Next (zxn) takes PC keys as the X16 does
        self.lock = threading.Lock()
        self.cols = [0] * 9
        self.ded = 0
        self.restore = 0
        self.pc = []            # X16: PC keys held (Linux key codes, press order) as last queued
        self.pc_ok = None       # m65d has `pckeys` (None: not known yet)
        self.fb_prev = []       # X16 without pckeys: the codes last sent through `keys`
        self.busy = None        # a tool owns the MEGA65 (file jobs): keys are not sent meanwhile
        self.last_line = ""     # the last keys / pckeys line sent (/state keys_last: diagnosis)
        self.owner = None       # page session that holds keys
        self.seq = -1
        self.stamp = 0.0
        threading.Thread(target=self.watchdog, daemon=True).start()

    def apply(self, cols, restore, ded=0):
        if cols != self.cols or ded != self.ded:
            self.cols, self.ded = cols, ded
            self.last_line = "keys " + " ".join("%02x" % c for c in cols) + " %02x" % ded
            self.m65.send(self.last_line)
        if restore != self.restore:
            self.restore = restore
            self.m65.send("restore %d" % restore)

    # ---- the X16 path
    def set_pc(self, codes):
        if codes != self.pc:
            self.pc = list(codes)
            self.m65.send(lambda request, c=list(codes): self.pc_job(request, c))

    def pc_job(self, request, codes):
        """in the sender thread, in order: `pckeys`, or the fallback when m65d does not know it"""
        if self.pc_ok is not False:
            line = "pckeys " + ",".join(str(c) for c in codes) if codes else "pckeys"
            self.last_line = line
            r = request(line, quiet=True)
            if r.startswith("ok"):
                if not self.pc_ok:
                    log("keys: X16 through pckeys")
                self.pc_ok = True
                return
            if not r:
                return                  # m65d unreachable (request logged it)
            if "unknown command" not in r:
                if codes:                               # an empty set after a core change: nothing to say
                    self.m65.last_err = "pckeys -> " + r      # e.g. the core changed meanwhile
                return
            log("keys: m65d has no pckeys (%s): X16 keys through the MEGA65 matrix" % r)
            self.pc_ok = False
        for line in self.fallback_lines(codes):
            self.last_line = line
            request(line)

    @staticmethod
    def fallback_codes(codes):
        out = []
        for c in codes:
            for x in X16_FALLBACK_SUBST.get(c, [c]):
                if (x in X16_FALLBACK or x in X16_FALLBACK_DED) and x not in out:
                    out.append(x)
        return out

    @staticmethod
    def fallback_matrix(codes):
        cols, ded = [0] * 9, 0
        for c in codes:
            if c in X16_FALLBACK_DED:
                ded |= X16_FALLBACK_DED[c]
            else:
                col, row = KEYPOS[X16_FALLBACK[c]]
                cols[col] |= 1 << row
        return "keys " + " ".join("%02x" % v for v in cols) + " %02x" % ded

    def fallback_lines(self, codes):
        """`keys` lines for the PC keys `codes`; m65d sends the keys that went down in one `keys` sorted
        by key number, so modifiers that go down with a key (or come up with one) get a step of their own"""
        target, prev = self.fallback_codes(codes), self.fb_prev
        added = [c for c in target if c not in prev]
        removed = [c for c in prev if c not in target]
        step = [c for c in prev if not (c in removed and c not in MOD_EVDEV)] + [c for c in added if c in MOD_EVDEV]
        lines = []
        if set(step) != set(prev) and set(step) != set(target):
            lines.append(self.fallback_matrix(step))
        if set(target) != set(prev) or not lines:
            lines.append(self.fallback_matrix(target))
        self.fb_prev = target
        return lines

    def update(self, sid, seq, down):
        if self.core() == "x16" or self.fam() == "zxn":
            codes = []
            for code in down:
                ev = EVDEV.get(code)
                if ev is not None and ev not in codes:
                    codes.append(ev)
            with self.lock:
                if sid == self.owner and seq <= self.seq:
                    return
                if sid != self.owner and not down:
                    return
                self.owner, self.seq, self.stamp = sid, seq, time.time()
                if self.busy:
                    return
                if any(self.cols) or self.ded or self.restore:
                    self.apply([0] * 9, 0)          # the core changed under held MEGA65 keys
                self.set_pc(codes)
            return
        cols = [0] * 9
        restore = 0
        ded = 0
        for code in down:
            if code.startswith("M65:"):             # a key of the on-screen keyboard
                n = code[4:]
                if n == "RESTORE":
                    restore = 1
                elif n in ("UP", "LEFT"):
                    ded |= 0x10 if n == "UP" else 0x20
                    for name in ("RSHIFT", "DOWN" if n == "UP" else "RIGHT"):
                        c, r = KEYPOS[name]
                        cols[c] |= 1 << r
                elif n in KEYPOS:
                    c, r = KEYPOS[n]
                    cols[c] |= 1 << r
                continue
            ded |= DEDICATED.get(code, 0)
            if code == RESTORE_CODE:
                restore = 1
            for name in CODES.get(code, ()):
                c, r = KEYPOS[name]
                cols[c] |= 1 << r
        with self.lock:
            if sid == self.owner and seq <= self.seq:
                return                      # late or repeated report
            if sid != self.owner and not down:
                return                      # another page's "nothing held" must not release keys
            self.owner, self.seq, self.stamp = sid, seq, time.time()
            if self.busy:
                return
            if self.pc:
                self.set_pc([])
            self.apply(cols, restore, ded)

    def release(self):
        with self.lock:
            self.apply([0] * 9, 0)
            if self.pc:
                self.set_pc([])

    def watchdog(self):
        while True:
            time.sleep(0.5)
            with self.lock:
                if (any(self.cols) or self.ded or self.restore or self.pc) and time.time() - self.stamp > 1.5:
                    log("keys: no report for 1.5 s, releasing")
                    self.apply([0] * 9, 0)
                    if self.pc:
                        self.set_pc([])


class Capture:
    """The dongle, opened at the running core's capture profile (size, rate): profiles = {core name:
    (WxH, fps)}, the rest at the default.  A core change re-opens it (a short gap; /stream clients keep
    their connection and get the new size).  dev "testsrc" = ffmpeg's test picture (tests)."""

    def __init__(self, dev, size, fps, source="yuyv", jpegq=3, profiles=None):
        self.dev, self.size, self.fps = dev, size, fps
        self.default = (size, fps)
        self.profiles = profiles or {}
        self.live = ("", 0)             # (size, fps) of the running capture
        self.source, self.jpegq = source, jpegq
        self.cv = threading.Condition()
        self.frame = None
        self.seq = 0
        self.viewers = 0
        self.proc = None
        self.pause_until = 0.0
        self.last_leave = 0.0
        self.err = ""
        self.start_seq = 0
        self.last_frame_t = 0.0         # time of the last frame (or of the start): the stall watchdog
        self.stalls = 0                 # captures restarted because no frame arrived
        self.disabled = False           # --no-capture: never open the dongle
        self.off = lambda: False        # the rig is powered off (Power): the dongle stays closed
        threading.Thread(target=self.manage, daemon=True).start()

    STALL_S = 6.0           # a running capture without a frame for this long is restarted

    def wanted(self):
        return (not self.disabled and time.time() >= self.pause_until and not self.off()
                and (self.viewers > 0 or time.time() - self.last_leave < 5.0))

    def fresh(self, timeout=8.0):
        """A frame captured after this call (None when paused or no picture arrives).  Starts the
        capture if it is not running and keeps it open for 5 s more, so a series of requests
        does not reopen the device each time."""
        with self.cv:
            if time.time() < self.pause_until or self.disabled or self.off():
                return None
            self.last_leave = time.time()
            asked = self.seq
            ok = self.cv.wait_for(lambda: self.proc is not None and self.seq > asked + 1
                                  and self.seq - self.start_seq >= 25, timeout=timeout)
            self.last_leave = time.time()
            return self.frame if ok else None

    def set_core(self, core):
        size, fps = self.profiles.get(core, self.default)
        with self.cv:
            if (size, fps) == (self.size, self.fps):
                return
            self.size, self.fps = size, fps
            running = self.proc is not None
        log("capture profile for %s: %s@%s%s" % (core or "?", size, fps, ", re-opening" if running else ""))
        if running:
            self.stop()             # manage() opens it again with the new profile

    def manage(self):
        while True:
            time.sleep(0.2)
            with self.cv:
                want, running = self.wanted(), self.proc is not None
                if getattr(self, "stopping", False):
                    continue
                stalled = running and want and time.time() - self.last_frame_t > self.STALL_S
            if want and not running:
                self.start()
            elif running and not want:
                self.stop()
            elif stalled:
                # the capture process runs but delivers nothing (seen after a USB error of the dongle:
                # ffmpeg blocked in the driver and ignored SIGTERM).  stop() ends in SIGKILL.
                with self.cv:
                    self.stalls += 1
                log("capture stalled (no frame for %.0f s): restarting" % self.STALL_S)
                self.stop()             # the next round opens it again

    def start(self):
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "v4l2"]
        if self.dev == "testsrc":
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-re", "-f", "lavfi", "-i",
                   "testsrc=size=%s:rate=%s" % (self.size, self.fps), "-c:v", "mjpeg", "-q:v", "5",
                   "-f", "mjpeg", "-"]
        elif self.source == "mjpeg":
            cmd += ["-input_format", "mjpeg", "-video_size", self.size, "-framerate", str(self.fps),
                    "-i", self.dev, "-c:v", "copy", "-f", "mjpeg", "-"]
        else:
            cmd += ["-input_format", "yuyv422", "-video_size", self.size, "-framerate", str(self.fps),
                    "-i", self.dev, "-c:v", "mjpeg", "-q:v", str(self.jpegq), "-pix_fmt", "yuvj422p",
                    "-threads", "2", "-f", "mjpeg", "-"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            self.err = str(e)
            time.sleep(2)
            return
        with self.cv:
            self.proc = p
            self.start_seq = self.seq
            self.last_frame_t = time.time()
            self.live = (self.size, self.fps)
        log("capture started %s@%s (pid %d)" % (self.size, self.fps, p.pid))
        threading.Thread(target=self.reader, args=(p,), daemon=True).start()

    def stop(self):
        with self.cv:
            p, self.proc = self.proc, None
            self.stopping = p is not None   # manage() waits: the device is free only once p has exited
        if p:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(3)
            log("capture stopped")
        with self.cv:
            self.stopping = False

    def reader(self, p):
        buf = b""
        while True:
            d = p.stdout.read1(1 << 16)
            if not d:
                break
            buf += d
            while True:
                a = buf.find(b"\xff\xd8")
                if a < 0:
                    buf = buf[-1:]
                    break
                b = buf.find(b"\xff\xd9", a + 2)
                if b < 0:
                    buf = buf[a:]
                    break
                with self.cv:
                    if self.proc is not p:
                        break               # stopped (a profile change): no late frames of the old size
                    self.frame = buf[a:b + 2]
                    self.last_frame_t = time.time()
                    self.seq += 1
                    self.cv.notify_all()
                buf = buf[b + 2:]
        e = p.stderr.read().decode("latin-1").strip()
        with self.cv:
            if self.proc is p:
                self.proc = None
                self.err = e[-200:]
                if e:
                    log("capture ended:", self.err)
        time.sleep(1.0)        # a busy device: do not spin


class Audio:
    """The dongle's audio, shared by all listeners: the last second in 20 ms chunks."""
    CHUNK = 3840            # 20 ms of 48 kHz stereo s16le
    KEEP = 50

    def __init__(self, dev, cap):
        self.dev, self.cap = dev, cap
        self.cv = threading.Condition()
        self.chunks = []
        self.seq = 0            # chunks produced so far
        self.listeners = 0
        self.last_leave = 0.0
        self.proc = None
        self.err = ""
        threading.Thread(target=self.manage, daemon=True).start()

    def wanted(self):
        return (not self.cap.disabled and time.time() >= self.cap.pause_until
                and (self.listeners > 0 or time.time() - self.last_leave < 2.0))

    def manage(self):
        while True:
            time.sleep(0.2)
            with self.cv:
                want, running = self.wanted(), self.proc is not None
            if want and not running:
                self.start()
            elif running and not want:
                self.stop()

    def start(self):
        cmd = ["arecord", "-q", "-D", self.dev, "-f", "S16_LE", "-r", "48000", "-c", "2",
               "-t", "raw", "-F", "20000", "-B", "100000"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        except OSError as e:
            self.err = str(e)
            time.sleep(2)
            return
        with self.cv:
            self.proc = p
        log("audio started (pid %d)" % p.pid)
        threading.Thread(target=self.reader, args=(p,), daemon=True).start()

    def stop(self):
        with self.cv:
            p, self.proc = self.proc, None
        if p:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
            log("audio stopped")

    def reader(self, p):
        buf = b""
        while True:
            d = p.stdout.read(self.CHUNK)
            if not d:
                break
            buf += d
            while len(buf) >= self.CHUNK:
                with self.cv:
                    self.chunks.append(buf[:self.CHUNK])
                    del self.chunks[:-self.KEEP]
                    self.seq += 1
                    self.cv.notify_all()
                buf = buf[self.CHUNK:]
        e = p.stderr.read().decode("latin-1").strip()
        with self.cv:
            if self.proc is p:
                self.proc = None
                self.err = e[-200:]
                if e:
                    log("audio ended:", self.err)
        time.sleep(1.0)

    def listen(self, pos):
        """-> (data since pos, new pos); blocks up to 2 s; b"" when nothing arrived."""
        with self.cv:
            if not self.cv.wait_for(lambda: self.seq > pos, timeout=2.0):
                return b"", pos
            first = self.seq - len(self.chunks)
            if pos < first:
                pos = first                 # a slow listener skips ahead
            return b"".join(self.chunks[pos - first:]), self.seq


PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>MEGA65</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
html,body{margin:0;height:100%;background:#000;color:#bbb;font:13px sans-serif;overflow:hidden}
body{display:flex;flex-direction:column}
#bar{min-height:30px;display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;padding:2px 8px;background:#151515;box-sizing:border-box}
#bar button{background:#2a2a2a;color:#ddd;border:1px solid #444;border-radius:3px;padding:2px 8px}
#bar select{background:#2a2a2a;color:#ddd;border:1px solid #444;border-radius:3px;padding:2px 4px}
#bar button:disabled{color:#666}
.grp{display:contents}
body:not([data-core=x16]) .x16only,body[data-core=x16] .m65only{display:none}
body:not([data-fam=zxn]) .zxnonly,body[data-fam=zxn] .m65only{display:none}
#zsrv{color:#8fd3ff;margin:0 6px;white-space:nowrap}
/* RESTORE / Reset: the MEGA65 and the C64 core; Freezer / Utilities: the MEGA65 only (data-cid = core id) */
body:not([data-cid="1"]):not([data-cid="2"]) .m65c64,body:not([data-cid="1"]) .m65core{display:none}
#st{margin-left:auto;white-space:nowrap}
#wrap{flex:1;min-height:0;display:flex;justify-content:center;align-items:center}
#scr{height:100%;aspect-ratio:4/3;max-width:100%;object-fit:fill;image-rendering:auto;background:#111}
#scr.sharp{image-rendering:pixelated}
#scr.native{aspect-ratio:auto;max-width:none;max-height:none;object-fit:fill;image-rendering:pixelated;flex:none}
/* the Next at 2x / 3x can be larger than the picture area: it scrolls there (the bar stays where it is) */
#wrap.native{overflow:auto;justify-content:safe center;align-items:safe center}
#kbd{position:fixed;left:50%;transform:translateX(-50%);bottom:6px;width:min(98vw,900px);display:none;
 background:#101014e0;border:1px solid #444;border-radius:6px;padding:6px;box-sizing:border-box;user-select:none;touch-action:none}
#kbd .row{display:flex;gap:3px;margin:3px 0}
#kbd .k{position:relative;height:38px;min-width:0;background:#2b2b33;border:1px solid #55555f;border-radius:4px;
 color:#eee;font:11px/1.05 sans-serif;display:flex;align-items:flex-end;justify-content:center;text-align:center;
 padding-bottom:3px;box-sizing:border-box;cursor:pointer;overflow:hidden}
#kbd .gap{visibility:hidden}
#kbd .k .pc{position:absolute;top:1px;right:3px;color:#6cf;font-size:10px}
#kbd .k .sh{position:absolute;top:1px;left:3px;color:#aaa;font-size:10px}
#kbd .k .pg{position:absolute;bottom:3px;width:12px;height:12px;image-rendering:pixelated}
#kbd .k .pgl{left:3px}
#kbd .k .pgr{right:3px}
#kbd .k.held .pg{filter:brightness(0)}
#kbd .k .sw{position:absolute;bottom:3px;width:11px;height:11px;border:1px solid #888;box-sizing:border-box}
#kbd .k .swl{left:3px}
#kbd .k .swr{right:3px}
#kbd .k .rv{position:absolute;top:1px;right:3px;font-size:9px;color:#9f9}
#kbd .k .rvb{font-size:8px;line-height:1;text-align:right}
#kbd .k.held{background:#c8a000;color:#000;border-color:#fff}
#kbd .k.held .pc,#kbd .k.held .sh{color:#000}
#kbd .k.latch{outline:2px solid #6c6}
#kbd .k.dead{background:#17171c;color:#555;border-color:#333;cursor:default}
#kbd .k.none{color:#888}
#kbd .k .sub{position:absolute;top:1px;left:3px;color:#fc6;font-size:9px}
#files{position:fixed;top:40px;right:8px;width:min(560px,96vw);max-height:calc(100% - 60px);overflow:auto;display:none;
 background:#151518f4;border:1px solid #555;border-radius:6px;padding:8px 10px;box-sizing:border-box;z-index:5}
#files .fh{display:flex;align-items:center;gap:8px;font-weight:bold;margin-bottom:6px}
#files .fh button{margin-left:auto}
#files button{background:#2a2a2a;color:#ddd;border:1px solid #444;border-radius:3px;padding:2px 8px;margin:2px}
#fdrop{border:2px dashed #555;border-radius:6px;padding:10px;text-align:center;color:#999;margin:4px 0}
#fdrop.over,body.dragging #fdrop{border-color:#6c6;color:#cfc}
#fjob{min-height:1.4em;margin:4px 0;color:#cc8}
#fjob.err{color:#f88}
#flist{width:100%;border-collapse:collapse;font-size:12px}
#flist td{padding:1px 4px;border-bottom:1px solid #2a2a2a;white-space:nowrap}
#flist td.n{width:100%;white-space:normal}
#flist a{color:#9cf;cursor:pointer}
#ftext{width:100%;height:60px;box-sizing:border-box;background:#0e0e10;color:#ddd;border:1px solid #444}
#files a.dl{color:#9cf;margin-right:12px}
#files .na{color:#888;font-style:italic}
#kbd .xl{color:#999;font-size:11px;margin:5px 2px 0}
#kbd .note{color:#999;font-size:11px;margin:2px 2px 0}
#help{position:fixed;top:36px;left:8px;background:#151515e8;border:1px solid #444;padding:8px 12px;display:none;line-height:1.5}
#mst{color:#8b8;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
#mhint{position:fixed;top:36px;left:50%;transform:translateX(-50%);background:#151515e8;border:1px solid #6c6;
 padding:4px 10px;display:none;pointer-events:none;white-space:nowrap}
.on{outline:2px solid #6c6}
/* power (the rig's smart plug; only with --power-on-cmd / --power-off-cmd) */
#pwst{cursor:pointer;white-space:nowrap;padding:1px 6px;border-radius:3px;background:#222}
#pwst.pw-on{color:#8e8}
#pwst.pw-off{color:#f88}
#pwst.pw-shuttingdown,#pwst.pw-starting{color:#fc6}
#pwst.pw-unknown{color:#aaa}
#pwcut{color:#f88}
#plog{position:fixed;top:36px;right:8px;width:min(620px,96vw);max-height:60%;overflow:auto;display:none;margin:0;
 background:#151515f0;border:1px solid #555;padding:8px 10px;font:12px monospace;white-space:pre-wrap;z-index:6}
#pwmsg{position:absolute;color:#ddd;font:bold 28px sans-serif;text-shadow:0 0 6px #000;pointer-events:none;display:none}
body[data-power=off] #scr,body[data-power="shutting down"] #scr{opacity:.25}
</style></head><body>
<div id="bar">
 <button id="bfs">Full screen</button>
 <span class="grp m65only">
 <button id="bres" class="m65c64">RESTORE</button>
 <button id="bfrz" class="m65core">Freezer</button>
 <button id="brst" class="m65c64">Reset</button>
 <button id="butl" class="m65core">Utilities</button>
 </span><span class="grp x16only">
 <button id="xstop" title="RUN/STOP (the PC's Pause / Break key); Shift + click: RUN">RUN/STOP</button>
 <button id="x4080" title="40/80 DISPLAY (the PC's Scroll Lock key): 80x60 &lt;-&gt; 40x30 text">40/80</button>
 <button id="xnmi" title="NMI (RESTORE on the X16's keyboard)">NMI</button>
 <button id="xrst" title="Reset the X16">Reset</button>
 <button id="xturbo" disabled title="CPU speed">Turbo</button>
 <button id="xcpu" disabled title="CPU">CPU</button>
 </span><span class="grp zxnonly">
 <button id="znmi" title="The NMI button (a tap: the Multiface NMI; F9 or Left Win)">NMI</button>
 <button id="zdrive" title="The drive button (divMMC NMI; F10 or Right Win)">Drive</button>
 <button id="zrst" title="Soft reset (F4)">Reset</button>
 <button id="zhard" title="Hard reset: the core is loaded again (JTAG); the firmware starts">Hard reset</button>
 <button id="z5060" title="50 / 60 Hz (F3); the capture follows">50/60</button>
 <button id="zturbo" title="CPU speed 3.5 / 7 / 14 / 28 MHz (F8)">Turbo</button>
 <a id="zsrv" target="_blank" rel="noopener" hidden title="A server the Next's program runs (its modem listens on the module's LAN address; reached directly, not through this viewer)"></a>
 <select id="zscale" title="Picture size: the core's 720x576 / 720x480 picture at 1x, 2x, 3x (exact pixels) or as large as the window allows (Fit)">
  <option value="1">1x</option><option value="2">2x</option><option value="3">3x</option><option value="fit">Fit</option></select>
 </span>
 <button id="bsnd">Sound: off</button>
 <button id="bpix">Pixels: smooth</button>
 <button id="bkbd">Keyboard</button>
 <button id="bkv">Layout: PC</button>
 <button id="bhelp">Keys</button>
 <button id="bmouse" title="Capture the mouse for the machine (Esc or Ctrl+Alt+M releases it)">Mouse</button>
 <button id="bmsp" title="Mouse speed">Speed 1x</button>
 <button id="bfiles" title="Programs and files: load and run, SD card, paste text, screenshot">Files</button>
 <button id="bcm" title="Switch the FPGA to the MEGA65 core">MEGA65</button>
 <button id="bcs" title="Switch the FPGA to the core in slot 1">Slot 1</button>
 <span id="bcores"></span>
 <button id="bview" title="HDMI picture and keyboard: Linux &lt;-&gt; the core (m65d view toggle)">Linux picture</button>
 <button id="bkmap" title="The keyboard map on the machine's HDMI output (m65d kbdmap toggle)">Key map on HDMI</button>
 <span id="pwr" hidden><span id="pwst" title="the power log (click)">Power: ?</span>
  <button id="pwoff" title="Shut the module down cleanly; the plug is switched off once the module has stopped answering">Power off</button>
  <button id="pwon" title="Switch the rig's plug on">Power on</button>
  <button id="pwcut" hidden title="m65d does not answer (module hung or already down): switch the plug off WITHOUT a clean shutdown">Cut power anyway</button></span>
 <span id="mst"></span>
 <span id="st">connecting</span>
</div>
<pre id="plog"></pre>
<div id="wrap"><img id="scr" alt=""><div id="pwmsg"></div></div>
<div id="mhint">Mouse captured: Esc or Ctrl+Alt+M releases it (that Esc is not sent to the machine)</div>
<div id="kbd"></div>
<div id="files"><div class="fh">Programs and files <span id="fcore"></span><button id="fclose">Close</button></div>
<div id="fdrop">Drop a file here (or anywhere on the page) or <input type="file" id="finput"></div>
<div id="fsel"></div><div id="fjob"></div>
<div id="fcard"></div>
<table id="flist"></table>
<div style="margin-top:8px">Text to type on the machine (printable ASCII, line ends = RETURN):</div>
<textarea id="ftext" spellcheck="false"></textarea><button id="ftype">Type it</button>
<div style="margin-top:8px"><a class="dl" id="fshot" download>Screenshot (PNG, live size)</a><a class="dl" id="fclip" download>Sound clip (10 s WAV)</a></div>
</div>
<div id="help"><div class="x16only">X16 core: the PC keyboard is the X16's keyboard (keys as the X16 KERNAL maps them):<br>
Pause/Break = RUN/STOP (Shift: RUN) &nbsp; Esc = ESC (it does not stop a program; Pause/Break or Ctrl+C does) &nbsp; Scroll Lock = 40/80 DISPLAY &nbsp; Alt = the C= key (left graphic) &nbsp; Shift = right graphic<br>
Ctrl + 1-8 / Alt + 1-8 = colours, Ctrl + 9 / 0 = RVS ON / OFF &nbsp; F1 LIST, F2 SAVE, F3 LOAD, F4 40/80, F5 RUN, F6 MONITOR, F7 DIR, F8 DOS<br>
Ctrl + Alt + Del = reset (the daemon's) &nbsp; RUN/STOP, 40/80, NMI and Reset are also buttons in the bar.<br>
Builds with the speed / CPU options: Turbo = the next CPU speed step, CPU = the other CPU with a reset (at the module's USB
keyboard: Ctrl + Alt + T and Ctrl + Alt + Shift + C).  VERA, sound, timers and the card keep the real machine's speed; a reset returns to 8 MHz.<br>
<button id="bklog">X16 key log</button> <span class="na">(what the page sent last and the key numbers that reached the X16)</span>
<pre id="klog" style="display:none;max-height:180px;overflow:auto;font-size:11px;margin:4px 0"></pre></div>
<div class="zxnonly">Next-compatible core: the PC keyboard goes to the core's own PS/2 keyboard (its default keymap):<br>
Shift = CAPS SHIFT &nbsp; Ctrl = SYMBOL SHIFT &nbsp; Left Alt = EXTEND &nbsp; Right Alt = GRAPH &nbsp; Backspace = DELETE &nbsp; Esc = BREAK<br>
` = EDIT &nbsp; Caps Lock = CAPS LOCK &nbsp; Tab = TRUE VIDEO &nbsp; \ = INV VIDEO &nbsp; ; ' , . = the Next's own keys &nbsp; - = / = SYMBOL SHIFT + J L V<br>
F3 = 50/60 Hz &nbsp; F4 = reset &nbsp; F8 = CPU speed &nbsp; F9 / Left Win = NMI (tap: Multiface) &nbsp; F10 / Right Win = drive (divMMC NMI) &nbsp; hard reset: the button (reloads the core)<br></div>
<div class="m65only">Keys are positional, as on the USB keyboard at the machine:<br>
Esc = RUN/STOP &nbsp; Page Up = RESTORE (hold 1 s: freezer) &nbsp; Page Down = &pound;<br>
Backspace/Del = INST/DEL &nbsp; Insert = INST &nbsp; Home = CLR/HOME &nbsp; End = &uarr;<br>
Ctrl = CTRL &nbsp; Alt = ALT &nbsp; Right Alt or Win = MEGA &nbsp; Tab = TAB &nbsp; Scroll Lock = NO SCROLL &nbsp; Pause = HELP<br>
` - = [ ] ; ' \ &nbsp;&rarr;&nbsp; &larr; + - @ * : ; = &nbsp;&nbsp; F2/4/6/8/10/12 = SHIFT + F1/3/5/7/9/11<br></div>
The browser keeps a few combinations for itself (Ctrl+W, Ctrl+T, Ctrl+N, Alt+Tab).<br>
Click the picture first so the page has the keyboard.<br>
Mouse button: your mouse moves the machine's mouse (after that a click on the picture captures it again).<br>
Esc or Ctrl+Alt+M lets it go; while the mouse is captured, Esc is not sent to the machine.  The Next-compatible core: the wheel, too.  Touch screens (Mouse on):<br>
drag on the picture = move, tap = left button, two-finger tap = right button.</div>
<script>
const sid = Math.random().toString(36).slice(2);
let seq = 0, down = new Set(), chain = Promise.resolve(), hb = null;
const st = document.getElementById('st'), scr = document.getElementById('scr');
function post(path, body){
  chain = chain.then(() => fetch(path, {method:'POST', body: JSON.stringify(body)}).catch(()=>{}));
}
function report(){ post('/keys', {sid: sid, seq: ++seq, down: [...down]}); beat(); if (window.kbdPaint && typeof idEl != 'undefined') kbdPaint(); }
function beat(){
  if (down.size && !hb) hb = setInterval(() => post('/keys', {sid: sid, seq: ++seq, down: [...down]}), 400);
  if (!down.size && hb) { clearInterval(hb); hb = null; }
}
// typing into the page's own fields (Files: the text to type) stays in the page
const ownField = e => e.target && (e.target.tagName == 'TEXTAREA' || e.target.tagName == 'INPUT');
addEventListener('keydown', e => { if (ownField(e)) e.stopImmediatePropagation(); }, true);
addEventListener('keyup', e => { if (ownField(e)) e.stopImmediatePropagation(); }, true);
let pageCore = '';                              // the running core, from /state
const isX16 = () => pageCore == 'x16';
let pageFam = 'm65';                            // keyboard family: m65, x16, zxn (the Next-compatible core)
const pcKeys = () => isX16() || pageFam == 'zxn';   // the PC keys themselves go to the core
addEventListener('keydown', e => { e.preventDefault(); if (e.repeat || down.has(e.code)) return; if (e.code == 'CapsLock' && !pcKeys()) { capsToggle(); return; } down.add(e.code); report(); });
addEventListener('keyup', e => { e.preventDefault(); if (down.delete(e.code)) report(); });
function allup(){ if (down.size){ down.clear(); latched.clear(); report(); } }
// ---- on-screen keyboard, two pictures of the same key map: in the shape of a PC keyboard (each key
// shows the MEGA65 key it sends) or in the shape of the MEGA65's keyboard (each key shows, in blue,
// the PC key for it).  Held keys light up; keys can be clicked or touched; clicked modifiers latch
// until the next key.  Green: the graphic characters on the key fronts (left with MEGA, right with
// SHIFT), from the machine's own character set; digit keys: the colours with CTRL / MEGA.
const KM = __KEYMAP__, kbd = document.getElementById('kbd'), latched = new Set();
let keyEl = {}, idEl = [], kview = 'pc', capsOn = false, kfont = null, xfont = null, kfam = 'm65';
const MODIDS = new Set(['M65:LSHIFT', 'M65:RSHIFT', 'M65:CTRL', 'M65:MEGA', 'M65:ALT', 'ShiftLeft', 'ShiftRight',
  'ControlLeft', 'ControlRight', 'AltLeft', 'AltRight', 'MetaLeft', 'MetaRight']);
function namesFor(code){                       // MEGA65 keys a held code stands for (for the highlight)
  if (code.startsWith('M65:')) { const n = code.slice(4); return n == 'SHIFTLOCK' ? ['SHIFTLOCK', 'LSHIFT'] : [n]; }
  if (code == KM.restore) return ['RESTORE'];
  if (code == 'ArrowUp') return ['UP'];
  if (code == 'ArrowLeft') return ['LEFT'];
  return KM.codes[code] || [];
}
function capsToggle(){ capsOn = !capsOn; post('/cmd', {cmd: 'capslock', on: capsOn}); kbdPaint(); }
function kbdKey(k, row){
  const e = document.createElement('div'); e.style.flex = k.w + ' ' + k.w + ' 0';
  if (k.id === null) { e.className = 'k gap'; row.appendChild(e); return; }
  e.className = 'k' + (k.dead ? ' dead' : '') + (k.none ? ' none' : ''); e.append(k.legend);
  if (k.title) e.title = k.title;
  if (k.pc) { const x = document.createElement('span'); x.className = 'pc'; x.textContent = k.pc; e.appendChild(x); }
  if (k.sh) { const x = document.createElement('span'); x.className = 'sh'; x.textContent = k.sh; e.appendChild(x); }
  else if (k.sub) { const x = document.createElement('span'); x.className = 'sub'; x.textContent = k.sub; e.appendChild(x); }
  if (k.special && k.special.startsWith('ZXN:')) {
    e.title = 'm65d zxn ' + k.special.slice(4);
    e.addEventListener('pointerdown', ev => { ev.preventDefault(); zxnCmd(k.special.slice(4)); });
  } else if (k.special == 'X16:NMI') {
    e.title = 'RESTORE: the NMI (when the bitstream has it)';
    e.addEventListener('pointerdown', ev => { ev.preventDefault(); x16nmi(); });
  } else if (k.special) e.title = 'FN: the keyboard\'s own layer, no key code';
  else if (!k.dead) {
    e.addEventListener('pointerdown', ev => { ev.preventDefault(); kbdPress(k.id, e, ev); });
    const up = ev => { ev.preventDefault(); kbdRelease(k.id); };
    e.addEventListener('pointerup', up); e.addEventListener('pointercancel', up); e.addEventListener('pointerleave', up);
  }
  if (k.m65) (keyEl[k.m65] = keyEl[k.m65] || []).push(e);
  idEl.push([k, e]); row.appendChild(e);
}
const VIEWS = {m65: ['pc', 'mega65'], x16: ['pc', 'x16'], zxn: ['pc', 'zxn']};
const VIEWNAME = {pc: 'PC', mega65: 'MEGA65', x16: 'X16 keyboard', zxn: 'Next keyboard'};
function kbdBuild(){
  kbd.textContent = ''; keyEl = {}; idEl = [];
  if (kfam == 'x16') { x16Build(); return; }
  if (kfam == 'zxn') { zxnBuild(); return; }
  for (const r of KM.views[kview]) { const row = document.createElement('div'); row.className = 'row'; for (const k of r) kbdKey(k, row); kbd.appendChild(row); }
  if (kview == 'pc' && KM.views.pc_extra.length) {
    const t = document.createElement('div'); t.className = 'xl'; t.textContent = 'MEGA65 keys without a PC key (click them):'; kbd.appendChild(t);
    const row = document.createElement('div'); row.className = 'row'; row.style.maxWidth = (KM.views.pc_extra.length * 9) + '%';
    for (const k of KM.views.pc_extra) kbdKey(k, row); kbd.appendChild(row);
  }
  const n = document.createElement('div'); n.className = 'note';
  n.textContent = (kview == 'pc' ? 'Your PC keyboard: each key shows the MEGA65 key it sends (dark = none; blue = the PC key name).'
    : 'The MEGA65 keyboard: blue = the PC key for each key (none = same key, or only clickable here).')
    + ' Green: the graphic character with MEGA (left) and with SHIFT (right). Digits: the colour with CTRL (left) and MEGA (right). Clicked SHIFT / CTRL / MEGA / ALT stay down for the next key.';
  kbd.appendChild(n);
  kbdColours(); kbdGraphics(); kbdPaint();
}
function zxnBuild(){
  for (const r of KM.zxn[kview]) { const row = document.createElement('div'); row.className = 'row'; for (const k of r) kbdKey(k, row); kbd.appendChild(row); }
  const n = document.createElement('div'); n.className = 'note';
  n.textContent = (kview == 'pc' ? 'Your PC keyboard: each key shows the key the Next-compatible core makes of it (its default PS/2 keymap; dark = nothing)'
    : 'The machine\'s keys: blue = the PC key for each; NMI / DRIVE / RESET / HARD RESET are actions (click)')
    + '. Grey, top left: the SYMBOL SHIFT symbol. Clicked CAPS SHIFT / SYMBOL SHIFT stay down for the next key.';
  kbd.appendChild(n);
  kbdPaint();
}
function zxnCmd(what){ cmdReply({cmd: 'zxn', what: what}); }
function x16Build(){
  for (const r of KM.x16[kview]) { const row = document.createElement('div'); row.className = 'row'; for (const k of r) kbdKey(k, row); kbd.appendChild(row); }
  const n = document.createElement('div'); n.className = 'note';
  n.textContent = (kview == 'pc' ? 'Your PC keyboard: each key shows what the X16 makes of it' : 'The X16 keyboard: blue = the PC key for each key')
    + (KM.x16.rom ? ' (the KERNAL\'s default keymap)' : ' (no X16 ROM on the server: US caps, no graphics)')
    + '. Green: the graphic with ALT = C= (left) and with SHIFT (right). Digits: the colour with CTRL (left) and ALT (right). Yellow: the F-key\'s BASIC command. Clicked SHIFT / CTRL / ALT stay down for the next key.';
  kbd.appendChild(n);
  kbdColours(); kbdGraphics(); kbdPaint();
}
function kbdPress(id, el, ev){
  if (id == 'M65:CAPS' || (id == 'CapsLock' && !pcKeys())) { capsToggle(); return; }
  if (MODIDS.has(id) || id == 'M65:SHIFTLOCK') {             // latch: toggle
    if (down.has(id)) { down.delete(id); latched.delete(id); } else { down.add(id); if (id != 'M65:SHIFTLOCK') latched.add(id); }
    report(); return;
  }
  try { el.setPointerCapture(ev.pointerId); } catch (e) {}
  down.add(id); report();
}
function kbdRelease(id){
  if (MODIDS.has(id) || id == 'M65:SHIFTLOCK' || id == 'M65:CAPS' || (id == 'CapsLock' && !pcKeys()) || !down.has(id)) return;
  down.delete(id);
  for (const m of latched) down.delete(m);                 // a latched modifier lasts for one key
  latched.clear(); report();
}
function kbdPaint(){
  const held = new Set();
  for (const c of down) for (const n of namesFor(c)) held.add(n);
  if (capsOn) held.add('CAPS');
  for (const [k, e] of idEl) {
    e.classList.toggle('held', down.has(k.id) || (!!k.m65 && held.has(k.m65)));
    e.classList.toggle('latch', latched.has(k.id) || (k.id == 'M65:SHIFTLOCK' && down.has('M65:SHIFTLOCK')));
  }
}
// ---- the PETSCII graphics on the key fronts: codes from the core's key tables, glyphs from the
// MEGA65's character ROM (fetched once from the server, which reads them from the machine)
function screenCode(p){                        // PETSCII -> screen code of the upper-case / graphics set
  if (p == 0xff) return -1;                    // the tables' "no character" (modifier keys)
  if (p >= 0xc0 && p <= 0xdf) return p - 0x80;
  if (p >= 0xa0 && p <= 0xbf) return p - 0x40;
  if (p >= 0x60 && p <= 0x7f) return p - 0x20;
  return -1;                                   // letters, digits, punctuation, control and colour codes: no symbol
}
function glyphUrl(font, sc){
  const c = document.createElement('canvas'); c.width = 8; c.height = 8;
  const g = c.getContext('2d'), im = g.createImageData(8, 8);
  for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) if (font[sc * 8 + y] & (0x80 >> x)) {
    const o = (y * 8 + x) * 4; im.data[o] = 0x90; im.data[o + 1] = 0xf0; im.data[o + 2] = 0x90; im.data[o + 3] = 255;
  }
  g.putImageData(im, 0, 0); return c.toDataURL();
}
async function kbdGraphics(){
  if (kfam == 'x16') {
    if (!xfont) {
      try { const r = await fetch('/x16chargen'); if (!r.ok) return; xfont = new Uint8Array(await r.arrayBuffer()); } catch (e) { return; }
      if (xfont.length < 1024) { xfont = null; return; }
    }
    for (const [k, e] of idEl) {
      if (!k.pet || e.querySelector('.pg')) continue;
      const add = (code, cls, how) => {
        const sc = screenCode(code); if (sc < 0 || sc == 0x20 || sc == 0x60) return;
        const i = document.createElement('img'); i.className = 'pg ' + cls; i.src = glyphUrl(xfont, sc); i.title = how; e.appendChild(i);
      };
      add(k.pet[2], 'pgl', 'ALT'); if (k.pet[1] != k.pet[2]) add(k.pet[1], 'pgr', 'SHIFT');
    }
    return;
  }
  if (!kfont) {
    let font;
    try { const r = await fetch('/chargen'); if (!r.ok) return; font = new Uint8Array(await r.arrayBuffer()); } catch (e) { return; }
    if (font.length < 1024) return;
    kfont = font;
  }
  for (const n in keyEl) {
    const p = KM.petscii[n]; if (!p) continue;
    const add = (code, cls, how) => {
      const sc = screenCode(code); if (sc < 0 || sc == 0x20 || sc == 0x60) return;       // nothing visible for a blank
      for (const e of keyEl[n]) { if (e.querySelector('.' + cls)) continue; const i = document.createElement('img'); i.className = 'pg ' + cls; i.src = glyphUrl(kfont, sc); i.title = how + ' + ' + n; e.appendChild(i); }
    };
    add(p[2], 'pgl', 'MEGA'); if (p[1] != p[2]) add(p[1], 'pgr', 'SHIFT');
  }
}
// ---- the colour keys: CTRL + digit and MEGA + digit send colour codes (left swatch: with CTRL,
// right swatch: with MEGA), CTRL + 9 / 0 reverse on / off -- as printed on the front of the digit keys
const COLCODE = {0x90:0, 0x05:1, 0x1c:2, 0x9f:3, 0x9c:4, 0x1e:5, 0x1f:6, 0x9e:7, 0x81:8, 0x95:9, 0x96:10, 0x97:11, 0x98:12, 0x99:13, 0x9a:14, 0x9b:15};
const COLRGB = ['#000', '#fff', '#f00', '#0ff', '#f0f', '#0f0', '#00f', '#ff0', '#f60', '#a40', '#f77', '#555', '#888', '#9f9', '#99f', '#bbb'];
const COLNAME = ['black', 'white', 'red', 'cyan', 'purple', 'green', 'blue', 'yellow', 'orange', 'brown', 'light red', 'dark grey', 'medium grey', 'light green', 'light blue', 'light grey'];
function kbdColours(){
  if (kfam == 'x16') {
    for (const [k, e] of idEl) {
      if (!k.pet || !/^Digit/.test(k.id)) continue;
      const sw = (code, cls, how) => {
        const c = COLCODE[code]; if (c === undefined) return;
        const d = document.createElement('span'); d.className = 'sw ' + cls; d.style.background = COLRGB[c]; d.title = how + ': ' + COLNAME[c]; e.appendChild(d);
      };
      sw(k.pet[3], 'swl', 'CTRL'); sw(k.pet[2], 'swr', 'ALT');
      const rv = k.pet[3] == 0x12 ? 'RVS ON' : k.pet[3] == 0x92 ? 'RVS OFF' : '';
      if (rv) { const d = document.createElement('span'); d.className = 'rv rvb'; d.append('RVS', document.createElement('br'), rv.slice(4)); d.title = 'CTRL: ' + rv; e.appendChild(d); }
    }
    return;
  }
  for (const n in keyEl) {
    const p = KM.petscii[n]; if (!p || !/^[0-9]$/.test(n)) continue;      // only the digit keys carry these legends
    const sw = (code, cls, how) => {
      const c = COLCODE[code]; if (c === undefined) return;
      for (const e of keyEl[n]) { const d = document.createElement('span'); d.className = 'sw ' + cls; d.style.background = COLRGB[c]; d.title = how + ' + ' + n + ': ' + COLNAME[c]; e.appendChild(d); }
    };
    sw(p[3], 'swl', 'CTRL'); sw(p[2], 'swr', 'MEGA');
    const rv = p[3] == 0x12 ? 'RVS ON' : p[3] == 0x92 ? 'RVS OFF' : '';
    if (rv) for (const e of keyEl[n]) { const d = document.createElement('span'); d.className = 'rv'; d.textContent = rv; d.title = 'CTRL + ' + n; e.appendChild(d); }
  }
}
const bkv = document.getElementById('bkv');
// one remembered view per keyboard family (m65: PC / MEGA65; x16: PC / X16 keyboard)
const KVKEY = {m65: 'm65kview', x16: 'x16kview', zxn: 'zxnkview'};
function kbdView(v){
  const vs = VIEWS[kfam]; kview = vs.includes(v) ? v : 'pc'; bkv.textContent = 'Layout: ' + VIEWNAME[kview];
  try { localStorage.setItem(KVKEY[kfam], kview); } catch (e) {} kbdBuild();
}
bkv.onclick = () => { const vs = VIEWS[kfam]; kbdView(vs[(vs.indexOf(kview) + 1) % vs.length]); };
function kbdFamily(f){
  if (f == kfam && idEl.length) return;
  kfam = f; let v = 'pc';
  try { v = localStorage.getItem(KVKEY[kfam]) || 'pc'; } catch (e) {}
  kbdView(v);
}
kbdFamily('m65');
const bkbd = document.getElementById('bkbd');
function kbdShow(on){ kbd.style.display = on ? 'block' : 'none'; bkbd.classList.toggle('on', on); try { localStorage.setItem('m65kbd', on ? '1' : '0'); } catch (e) {} }
bkbd.onclick = () => kbdShow(kbd.style.display != 'block');
try { kbdShow(localStorage.getItem('m65kbd') == '1'); } catch (e) {}
addEventListener('blur', allup);
document.addEventListener('visibilitychange', () => { if (document.hidden) allup(); });
document.getElementById('bfs').onclick = () => document.documentElement.requestFullscreen();
document.getElementById('bres').onclick = () => post('/cmd', {cmd:'restore_tap'});
document.getElementById('bfrz').onclick = () => post('/cmd', {cmd:'freezer'});
document.getElementById('butl').onclick = () => { if (confirm('Reset the MEGA65 into its utility menu (configure, FDISK, keyboard test)?')) post('/cmd', {cmd:'utilmenu'}); };
document.getElementById('brst').onclick = () => { if (confirm('Reset the MEGA65?')) post('/cmd', {cmd:'reset'}); };
const bpix = document.getElementById('bpix');
function pixSet(on){ scr.classList.toggle('sharp', on); bpix.textContent = 'Pixels: ' + (on ? 'sharp' : 'smooth'); try { localStorage.setItem('m65sharp', on ? '1' : '0'); } catch (e) {} }
bpix.onclick = () => pixSet(!scr.classList.contains('sharp'));
try { pixSet(localStorage.getItem('m65sharp') == '1'); } catch (e) {}
document.getElementById('bhelp').onclick = () => { const h = document.getElementById('help'); h.style.display = h.style.display == 'block' ? 'none' : 'block'; };
for (const b of document.querySelectorAll('button')) b.addEventListener('mouseup', () => b.blur());
// ---- sound: raw 48 kHz stereo PCM from /audio, scheduled through Web Audio
let actx = null, gain = null, sndOn = true, sndRun = false, nextT = 0;
const bsnd = document.getElementById('bsnd');
function sndLabel(){ bsnd.textContent = 'Sound: ' + (sndOn ? (actx ? 'on' : 'click or press a key') : 'off'); }
async function sndLoop(){
  if (sndRun) return; sndRun = true;
  while (sndOn) {
    try {
      const r = await fetch('/audio?' + Date.now());
      const rd = r.body.getReader(); let left = new Uint8Array(0);
      for (;;) {
        const {value, done} = await rd.read();
        if (done || !sndOn) { rd.cancel().catch(()=>{}); break; }
        const buf = new Uint8Array(left.length + value.length); buf.set(left); buf.set(value, left.length);
        const frames = buf.length >> 2; left = buf.slice(frames * 4);
        if (!frames) continue;
        const now = actx.currentTime;
        if (nextT < now + 0.01) nextT = now + 0.06;          // start or underrun: 60 ms cushion
        if (nextT > now + 0.35) continue;                    // too far behind real time: skip
        const dv = new DataView(buf.buffer, 0, frames * 4);
        const ab = actx.createBuffer(2, frames, 48000), L = ab.getChannelData(0), R = ab.getChannelData(1);
        for (let i = 0; i < frames; i++) { L[i] = dv.getInt16(i * 4, true) / 32768; R[i] = dv.getInt16(i * 4 + 2, true) / 32768; }
        const src = actx.createBufferSource(); src.buffer = ab; src.connect(gain); src.start(nextT);
        nextT += frames / 48000;
      }
    } catch (e) {}
    if (sndOn) await new Promise(r => setTimeout(r, 1000));
  }
  sndRun = false;
}
function sndStart(){                                         // needs a click or a key press
  if (!sndOn) return;
  if (!actx) { actx = new AudioContext({sampleRate: 48000, latencyHint: 'interactive'}); gain = actx.createGain(); gain.connect(actx.destination); }
  if (actx.state != 'running') actx.resume();
  sndLabel(); sndLoop();
}
bsnd.onclick = () => { sndOn = !sndOn; if (sndOn) sndStart(); else if (actx) nextT = 0; sndLabel(); };
addEventListener('keydown', sndStart); addEventListener('mousedown', e => { if (e.target != bsnd) sndStart(); });
sndLabel();
// ---- mouse: the Mouse button arms it and captures the pointer (pointer lock on the picture); while
// armed, a click on the picture captures it again.  Movement is summed here (fractions kept) and
// posted at most 50 times a second, one request at a time, as /mouse {dx, dy (down = +), b}; button
// changes are queued so a click shorter than a round trip still arrives.  Buttons go up when the
// capture ends, the page loses focus or is hidden (the server lets them go after 1.5 s without a
// report: held buttons are repeated every 0.4 s).  Touch (armed): drag = move, tap = left button,
// two-finger tap = right button.  The wheel (captured only) is posted as w, notches toward the user = +
// (the Next's Kempston wheel; the other cores have none).
const bmouse = document.getElementById('bmouse'), bmsp = document.getElementById('bmsp'),
  mst = document.getElementById('mst'), mhint = document.getElementById('mhint'), MSPEEDS = [0.5, 1, 2];
let mArmed = false, mLocked = false, mAx = 0, mAy = 0, mAw = 0, mB = 0, mTapB = 0, mBq = [], mSentB = 0, mSeq = 0,
  mBusy = false, mLast = 0, mSpeed = 1, mCore = '', mPorts = '', mEscUntil = 0, mPosts = 0;
// counts per browser pixel: a 1351 as the module's USB path (2 PC counts per 1351 count; the daemon
// also limits a 1351 to ~1100 counts/s), PS/2 (X16, the Next) and the Amiga counters 1:1; times the speed
function mBase(){ return (mCore == 'mega65' || mCore == 'c64') ? 0.5 : 1; }
function mAdd(dx, dy){ const f = mSpeed * mBase(); mAx += dx * f; mAy += dy * f; }
// a wheel event -> notches (toward the user = +): wheelDeltaY is 120 per notch where it exists,
// otherwise deltaY by its unit (pixels: ~100 per notch, lines: 3 per notch, pages: 1)
function mWheel(e){
  const n = e.wheelDeltaY ? -e.wheelDeltaY / 120 : e.deltaMode == 1 ? e.deltaY / 3 : e.deltaMode == 2 ? e.deltaY : e.deltaY / 100;
  mAw += n; mTick();
}
function mSetB(){
  const b = mB | mTapB, last = mBq.length ? mBq[mBq.length - 1] : mSentB;
  if (b != last) mBq.push(b);
  mTick();
}
function mBtn(bit, on){ mB = on ? (mB | bit) : (mB & ~bit); mSetB(); }
function mTap(bit){ mTapB = bit; mSetB(); setTimeout(() => { mTapB = 0; mSetB(); }, 100); }
function mTick(){
  if (mBusy) return;
  const ix = Math.trunc(mAx), iy = Math.trunc(mAy), iw = Math.trunc(mAw), now = performance.now();
  const b = mBq.length ? mBq[0] : mSentB;
  if (!ix && !iy && !iw && b == mSentB && !(b && now - mLast > 400)) return;
  mAx -= ix; mAy -= iy; mAw -= iw; if (mBq.length) mBq.shift(); mSentB = b; mLast = now; mBusy = true; mPosts++;
  const body = {sid: sid, seq: ++mSeq, dx: ix, dy: iy, b: b};
  if (iw) body.w = iw;
  fetch('/mouse', {method:'POST', body: JSON.stringify(body)})
    .catch(()=>{}).finally(() => { mBusy = false; if (mBq.length) mTick(); });
}
setInterval(mTick, 20);
function mUp(){ mB = mTapB = 0; mSetB(); }
function mInfo(){
  const sw = mPorts == 'swapped';
  if (mCore == 'mega65' || mCore == 'c64') return 'Mouse: 1351 in joystick port ' + (sw ? 1 : 2);
  if (mCore == 'x16') return 'Mouse: the X16 mouse (BASIC: MOUSE 1 shows it)';
  if (mCore == 'amiga' || mCore == 'vixen32') return 'Mouse: Amiga mouse in port ' + (sw ? 2 : 1);
  if (pageFam == 'zxn') return 'Mouse: the Kempston mouse with its wheel';   // (applyCore sets pageFam first)
  return '';
}
function mPaint(){
  bmouse.classList.toggle('on', mArmed);
  bmouse.textContent = mLocked ? 'Mouse: captured' : mArmed ? 'Mouse: on' : 'Mouse';
  mst.textContent = mInfo();
  mhint.style.display = mLocked ? 'block' : 'none';
}
function mCapture(){
  if (!scr.requestPointerLock) return;
  try { const p = scr.requestPointerLock(); if (p && p.catch) p.catch(() => {}); } catch (e) {}
}
function mLockChanged(locked){
  mLocked = locked;
  if (!locked) { mEscUntil = performance.now() + 300; mUp(); }   // the Esc that ended it may still come
  mPaint();
}
document.addEventListener('pointerlockchange', () => mLockChanged(document.pointerLockElement === scr));
document.addEventListener('mousemove', e => { if (mLocked) mAdd(e.movementX, e.movementY); });
const MBIT = {0: 1, 2: 2, 1: 4};                 // browser button -> m65d bit (left, right, middle)
document.addEventListener('mousedown', e => { if (!mLocked) return; e.preventDefault(); if (MBIT[e.button]) mBtn(MBIT[e.button], true); });
document.addEventListener('mouseup', e => { if (!mLocked) return; e.preventDefault(); if (MBIT[e.button]) mBtn(MBIT[e.button], false); });
document.addEventListener('contextmenu', e => { if (mLocked || (mArmed && e.target == scr)) e.preventDefault(); });
document.addEventListener('auxclick', e => { if (mLocked) e.preventDefault(); });
document.addEventListener('wheel', e => { if (!mLocked) return; e.preventDefault(); mWheel(e); }, {passive: false});
scr.addEventListener('click', () => { if (mArmed && !mLocked) mCapture(); });
bmouse.onclick = () => {
  if (mArmed) { mArmed = false; if (mLocked) document.exitPointerLock(); mUp(); }
  else { mArmed = true; mCapture(); }
  mPaint();
};
// release keys: Esc (the browser's own) and Ctrl+Alt+M / Menu; neither reaches the machine then
addEventListener('keydown', e => {
  const esc = e.code == 'Escape' && (mLocked || performance.now() < mEscUntil);
  const rel = mLocked && (e.code == 'ContextMenu' || (e.code == 'KeyM' && e.ctrlKey && e.altKey));
  if (!esc && !rel) return;
  e.preventDefault(); e.stopImmediatePropagation();
  if (rel) document.exitPointerLock();
}, true);
addEventListener('blur', mUp);
document.addEventListener('visibilitychange', () => { if (document.hidden) mUp(); });
function mSpeedSet(v){
  mSpeed = MSPEEDS.includes(v) ? v : 1; bmsp.textContent = 'Speed ' + mSpeed + 'x';
  try { localStorage.setItem('m65mspeed', String(mSpeed)); } catch (e) {}
}
bmsp.onclick = () => mSpeedSet(MSPEEDS[(MSPEEDS.indexOf(mSpeed) + 1) % MSPEEDS.length]);
try { mSpeedSet(parseFloat(localStorage.getItem('m65mspeed')) || 1); } catch (e) { mSpeedSet(1); }
let tPts = new Map(), tMax = 0, tT0 = 0, tMoved = 0;
scr.addEventListener('touchstart', e => {
  if (!mArmed) return; e.preventDefault();
  if (!tPts.size) { tMax = 0; tT0 = performance.now(); tMoved = 0; }
  for (const t of e.changedTouches) tPts.set(t.identifier, [t.clientX, t.clientY]);
  tMax = Math.max(tMax, tPts.size);
}, {passive: false});
scr.addEventListener('touchmove', e => {
  if (!mArmed) return; e.preventDefault();
  for (const t of e.changedTouches) {
    const p = tPts.get(t.identifier); if (!p) continue;
    const dx = t.clientX - p[0], dy = t.clientY - p[1];
    tPts.set(t.identifier, [t.clientX, t.clientY]); tMoved += Math.abs(dx) + Math.abs(dy);
    if (tPts.size == 1 && tMax == 1) mAdd(dx, dy);           // one finger only: a 2-finger tap does not move
  }
}, {passive: false});
function tEnd(e){
  if (!mArmed) return; e.preventDefault();
  for (const t of e.changedTouches) tPts.delete(t.identifier);
  if (tPts.size) return;
  if (e.type == 'touchend' && tMoved < 10 && performance.now() - tT0 < 300) mTap(tMax >= 2 ? 2 : 1);
}
scr.addEventListener('touchend', tEnd, {passive: false});
scr.addEventListener('touchcancel', tEnd, {passive: false});
window.m65mouse = {add: mAdd, btn: mBtn, tap: mTap, tick: mTick, lock: mLockChanged, wheel: mWheel,   // test hook
  core: (c, p) => { mCore = c; mPorts = p || ''; mPaint(); },
  state: () => ({armed: mArmed, locked: mLocked, ax: mAx, ay: mAy, aw: mAw, b: mB | mTapB, bq: mBq.slice(), sentB: mSentB,
                 seq: mSeq, posts: mPosts, speed: mSpeed, base: mBase(), info: mst.textContent, down: [...down]})};
mPaint();
// ---- the page follows the running core (/state): title, buttons, help, on-screen keyboard, mouse line
const CORENAME = {mega65: 'MEGA65', c64: 'C64', amiga: 'Amiga', vixen32: 'VIXEN-32', x16: 'X16'};
const CORE_ID = {mega65: '1', c64: '2', amiga: '3', vixen32: '4', x16: '5'};
let S = {}, note = '', noteUntil = 0;
function say(t, secs){ note = t; noteUntil = Date.now() + 1000 * (secs || 6); st.textContent = t; }
function hasCap(k, v){ return !!(S.caps && S.caps[k] && S.caps[k].includes(v)); }
function applyCore(){
  const c = S.core || '';
  if (c != pageCore) {
    if (down.size) allup();                    // keys held for the old core go up
    pageCore = c; document.body.dataset.core = c;
    pageFam = S.fam || (c == 'x16' ? 'x16' : 'm65'); document.body.dataset.fam = pageFam;
    document.body.dataset.cid = coreId(c);
    document.title = coreName(c) || 'MEGA65';
    kbdFamily(pageFam == 'zxn' ? 'zxn' : c == 'x16' ? 'x16' : 'm65');
    filesCore();
  }
  const s1 = S.slot1 || '';
  bcs.textContent = coreName(s1) || 'Slot 1';
  bcm.classList.toggle('on', c == 'mega65'); bcs.classList.toggle('on', !!c && c != 'mega65');
  coreButtons();
  if (hasCap('hdmi', 'own')) {
    // the module shows Linux on its own HDMI port: the button moves only the module's USB keyboard and
    // mouse (every core); the key map is drawn on that screen, not on the output captured here
    bview.textContent = 'USB keys: Linux';
    bview.disabled = !c; bkmap.style.display = 'none';
    bview.title = "The module's USB keyboard and mouse: Linux (on the module's own HDMI port) <-> the core (m65d view toggle)";
  } else {
    // the Linux picture / HDMI key map exist in cores with linux_fb (m65d caps; an older m65d: MEGA65 only)
    const lp = S.caps && S.caps.linux_picture ? S.caps.linux_picture.includes(CORE_ID[c]) : c == 'mega65';
    bview.textContent = 'Linux picture'; bkmap.style.display = '';
    bview.disabled = bkmap.disabled = !lp;
    bview.title = lp ? 'HDMI picture and keyboard: Linux <-> the core (m65d view toggle)' : 'not in this core';
  }
  x16Apply();
  xnmi.disabled = !hasCap('x16nmi', '1');
  xnmi.title = xnmi.disabled ? 'NMI: not in this bitstream / daemon yet' : 'NMI (RESTORE on the X16 keyboard)';
}
// the core registry (m65d `cores`, caps corelist=1): one button per core instead of MEGA65 / Slot 1; a JTAG
// core's button loads its bitstream over the cable on the module (the status line follows the load)
let coreSig = '', lastAt = null;
function coreTitle(c){ const k = S.cores && S.cores.cores ? S.cores.cores.find(x => x.name == c) : null; return k ? k.title : ''; }
// a core's title / id: the registry's (m65d `cores`); CORENAME / CORE_ID only for an m65d without it
function coreName(c){ const k = S.cores && S.cores.cores ? S.cores.cores.find(x => x.name == c) : null;
  return k ? k.title : (S.cores && S.cores.cores ? '' : CORENAME[c] || ''); }
function coreId(c){ const k = S.cores && S.cores.cores ? S.cores.cores.find(x => x.name == c) : null;
  return k ? String(k.id) : (CORE_ID[c] || ''); }
// which registry cores get a button of their own and which go into the "Other cores" list: m65d's
// `main` flag (cores.conf @main / @list); an m65d without it: flash cores buttons, JTAG cores the list
function coreSplit(list, run){
  const isMain = k => (k.main === undefined ? k.source == 'flash' : !!k.main);
  const main = list.filter(isMain), other = list.filter(k => !isMain(k));
  return {buttons: main.map(k => k.name), others: other.map(k => k.name),
          selected: other.some(k => k.name == run) ? run : ''};
}
function coreLoad(k){
  const how = k.source == 'flash' ? '' : ' It is loaded over JTAG and takes about ' + Math.round(k.estimate) + ' s.';
  if (confirm('Switch the FPGA to ' + k.title + '? The running machine stops.' + how)) {
    say(k.source == 'flash' ? 'switching to ' + k.title + ' ...' : 'loading ' + k.title + ' over JTAG ...', 30);
    cmdReply({cmd: 'core', to: k.name});
    return true;
  }
  return false;
}
function coreButtons(){
  const box = document.getElementById('bcores'), list = S.cores && S.cores.cores;
  if (!list) { box.textContent = ''; coreSig = ''; bcm.style.display = bcs.style.display = ''; return; }
  bcm.style.display = bcs.style.display = 'none';
  const run = S.cores.jtag_loaded || S.core || '', ld = S.cores.loading;
  const sp = coreSplit(list, run);
  const sig = JSON.stringify(list.map(k => [k.name, k.title, k.source, k.present, k.main]));
  if (sig != coreSig) {
    coreSig = sig; box.textContent = '';
    for (const n of sp.buttons) {
      const k = list.find(x => x.name == n), b = document.createElement('button');
      b.textContent = k.title; b.dataset.core = k.name;
      b.title = k.source == 'flash' ? 'Switch the FPGA to ' + k.title + ' (flash slot ' + k.slot + ')'
        : 'Load ' + k.title + ' into the FPGA over JTAG (' + k.file + (k.present ? ', about ' + Math.round(k.estimate) + ' s)' : ': file MISSING)');
      b.onclick = () => coreLoad(k);
      box.append(b);
    }
    if (sp.others.length) {
      const sel = document.createElement('select');
      sel.id = 'bcoresel'; sel.title = 'Other cores of the registry (cores.conf entries marked @list)';
      const o0 = document.createElement('option'); o0.value = ''; o0.textContent = 'Other cores\u2026'; sel.append(o0);
      for (const n of sp.others) {
        const k = list.find(x => x.name == n), o = document.createElement('option');
        o.value = k.name; o.textContent = k.title + (k.present === false ? ' (file missing)' : '');
        o.disabled = k.present === false; sel.append(o);
      }
      sel.onchange = () => {
        const k = list.find(x => x.name == sel.value);
        if (!k || !coreLoad(k)) sel.value = coreSplit(list, S.cores.jtag_loaded || S.core || '').selected;
      };
      box.append(sel);
    }
  }
  for (const b of box.querySelectorAll('button')) {
    b.classList.toggle('on', b.dataset.core == run || (!S.cores.jtag_loaded && S.core == 'mega65' && b.dataset.core == 'mega65'));
    b.disabled = !!ld || (b.dataset.core != 'mega65' && list.find(k => k.name == b.dataset.core).present === false);
  }
  const sel = document.getElementById('bcoresel');
  if (sel) {
    if (document.activeElement != sel) sel.value = sp.selected;
    sel.classList.toggle('on', !!sp.selected); sel.disabled = !!ld;
  }
}
function coreStatus(){
  const c = S.cores; if (!c) return '';
  const l = c.last;
  if (l && l.at != lastAt) {
    if (lastAt !== null) say('JTAG ' + l.kind + ' of ' + (coreTitle(l.name) || l.name) + (l.ok ? ': done in ' + l.seconds + ' s'
      : ': FAILED (' + (l.why || 'exit ' + l.rc) + ')' + (l.recovered ? ', the FPGA reloaded flash slot 0 (MEGA65)' : '')), 15);
    lastAt = l.at;
  } else if (lastAt === null) lastAt = l ? l.at : 0;
  const ld = c.loading;
  return ld ? (ld.kind == 'reboot' ? 'back to the flash (JPROGRAM) ...' : 'loading ' + (coreTitle(ld.name) || ld.name) + ' over JTAG: '
    + ld.progress + '% (' + Math.round(ld.elapsed) + ' of about ' + Math.round(ld.estimate) + ' s)') : '';
}
const bcm = document.getElementById('bcm'), bcs = document.getElementById('bcs'),
  bview = document.getElementById('bview'), bkmap = document.getElementById('bkmap'), xnmi = document.getElementById('xnmi');
async function cmdReply(body){
  try { const r = await fetch('/cmd', {method: 'POST', body: JSON.stringify(body)}); const j = await r.json(); say(j.reply || (r.ok ? 'ok' : 'refused')); }
  catch (e) { say('server not reachable'); }
}
bcm.onclick = () => { if (pageCore != 'mega65' && confirm('Switch the FPGA to the MEGA65 core? The running machine stops.')) { say('switching to the MEGA65 core ...', 30); cmdReply({cmd: 'core', to: 'mega65'}); } };
bcs.onclick = () => { if (confirm('Switch the FPGA to the ' + bcs.textContent + ' core (slot 1)? The running machine stops.')) { say('switching ...', 30); cmdReply({cmd: 'core', to: 'slot1'}); } };
bview.onclick = () => cmdReply({cmd: 'view'});
bkmap.onclick = () => cmdReply({cmd: 'kbdmap'});
function tapKey(codes, ms){                    // press codes in order, release after ms
  for (const c of codes) { down.add(c); report(); }
  setTimeout(() => { for (const c of [...codes].reverse()) down.delete(c); report(); }, ms || 120);
}
function x16nmi(){ cmdReply({cmd: 'x16_nmi'}); }
// the X16's speed / CPU options (m65d `x16 status` in /state x16cfg): the buttons' look from that state
const CPUN = {'02': '65C02', '816': '65C816'};
function x16Ctl(x){
  const t = {dis: true, on: false, text: 'Turbo', title: ''}, c = {dis: true, text: 'CPU', title: ''};
  if (!x || x.na) { t.title = c.title = (x && x.na) || 'X16 options: not known yet'; return {t, c}; }
  const o = x.options || [];
  if (!o.includes('turbo')) t.title = 'this X16 build has no speed option (8 MHz only)';
  else {
    t.dis = false; t.on = x.mhz > 8; t.text = 'Turbo ' + x.mhz + ' MHz';
    t.title = 'CPU speed: click = the next step' + (x.steps && x.steps.length ? ' (' + x.steps.join(' / ') + ' MHz)' : '') +
      '. VERA, sound, timers and the card keep the real machine\'s speed; a reset returns to 8 MHz (module keyboard: Ctrl+Alt+T)' +
      (x.oc ? '. OVERCLOCK: this step fails static timing' : '');
  }
  const run = CPUN[x.cpu] || '65C02';
  if (!o.includes('816')) { c.text = 'CPU ' + run; c.title = 'this X16 build has the 65C02 only'; }
  else {
    c.dis = false; c.text = 'CPU ' + run;
    c.title = run + ' runs; click = switch to the ' + (x.cpu == '816' ? '65C02' : '65C816') + ' (resets the machine; module keyboard: Ctrl+Alt+Shift+C)' +
      (x.next && x.next != x.cpu ? '. Selected for the next reset: ' + CPUN[x.next] : '');
  }
  return {t, c};
}
const xturbo = document.getElementById('xturbo'), xcpu = document.getElementById('xcpu');
function x16Apply(){
  const v = x16Ctl(S.x16cfg);
  xturbo.disabled = v.t.dis; xturbo.textContent = v.t.text; xturbo.title = v.t.title; xturbo.classList.toggle('on', v.t.on);
  xcpu.disabled = v.c.dis; xcpu.textContent = v.c.text; xcpu.title = v.c.title;
}
xturbo.onclick = () => cmdReply({cmd: 'x16', what: 'speed', arg: 'next'});
xcpu.onclick = () => {
  const x = S.x16cfg || {}, to = x.cpu == '816' ? '02' : '816';
  if (confirm('Switch the X16 to the ' + CPUN[to] + '? The machine is reset (the program in memory is lost, the speed returns to 8 MHz).'))
    cmdReply({cmd: 'x16', what: 'cpu', arg: to});
};
for (const [bid, what] of [['znmi', 'nmi'], ['zdrive', 'drive'], ['zrst', 'soft_reset'], ['zhard', 'hard_reset'],
                           ['z5060', '5060'], ['zturbo', 'turbo']])
  document.getElementById(bid).onclick = () => zxnCmd(what);
document.getElementById('xstop').onclick = e => tapKey(e.shiftKey ? ['ShiftLeft', 'Pause'] : ['Pause']);
document.getElementById('x4080').onclick = () => tapKey(['ScrollLock']);
xnmi.onclick = x16nmi;
document.getElementById('xrst').onclick = () => { if (confirm('Reset the X16?')) post('/cmd', {cmd: 'reset'}); };
// ---- programs and files (Files): upload into the server's spool, then a job: MEGA65 = m65 / mega65_ftp over
// the monitor port, X16 = m65d's x16card; the job's progress and result come from GET /job
const files = document.getElementById('files'), fsel = document.getElementById('fsel'), fjob = document.getElementById('fjob'),
  fcard = document.getElementById('fcard'), flist = document.getElementById('flist'), fdrop = document.getElementById('fdrop');
let fUp = '', fDir = '/', jobWait = null;
const MAXUP = KM.maxUpload;
function filesShow(on){ files.style.display = on ? 'block' : 'none'; document.getElementById('bfiles').classList.toggle('on', on); if (on) filesCore(); }
document.getElementById('bfiles').onclick = () => filesShow(files.style.display != 'block');
document.getElementById('fclose').onclick = () => filesShow(false);
function el(tag, text, cls){ const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; }
function btn(text, f){ const b = el('button', text); b.onclick = f; return b; }
function x16card(op){ return hasCap('x16card', op); }
function zxncard(op){ return hasCap('zxncard', op); }
const isZxn = () => pageFam == 'zxn';
const ZXNCARD_NOTE = ' (a write holds the Next in reset and restarts it)';
function m65tools(t){ return !!(S.tools && S.tools[t]); }
function filesCore(){
  document.getElementById('fcore').textContent = coreName(pageCore) ? '(' + coreName(pageCore) + ')' : '';
  fcard.textContent = ''; flist.textContent = '';
  if (isX16()) {
    if (x16card('ls')) fcard.append(btn('List the X16 card', () => job({op: 'x16_ls', path: fDir})), el('span', ' ' + fDir));
    else fcard.append(el('span', 'X16 card: not available on this daemon (m65d has no x16card yet)', 'na'));
  } else if (isZxn()) {
    if (zxncard('ls')) fcard.append(btn('List the Next card', () => job({op: 'zxn_ls', path: fDir})), el('span', ' ' + fDir),
      zxncard('mkdir') ? btn('New folder', () => { const n = prompt('New folder in ' + fDir + ':'); if (n) job({op: 'zxn_mkdir', path: fDir.replace(/\/$/, '') + '/' + n}); }) : '',
      el('span', ZXNCARD_NOTE, 'na'));
    else fcard.append(el('span', 'Next card: not available on this daemon (m65d has no zxncard)', 'na'));
  } else if (pageCore == 'mega65') {
    if (m65tools('ftp')) fcard.append(btn('List the SD card', () => sdJob({op: 'sd_ls'})), el('span', ' (mega65_ftp: the MEGA65 resets afterwards)', 'na'));
    else fcard.append(el('span', 'SD card: mega65_ftp is not installed on this server', 'na'));
  } else fcard.append(el('span', 'Files: MEGA65, X16 and Next cores only', 'na'));
  fselPaint();
  document.getElementById('fshot').href = '/frame.png?size=native&download=1';
  document.getElementById('fclip').href = '/audio.wav?s=10';
}
function safeName(n){ n = n.replace(/[^A-Za-z0-9._-]/g, '_').replace(/^[.-]+/, ''); return n.slice(0, 64) || 'FILE'; }
async function upload(f){
  filesShow(true);
  if (f.size > MAXUP) { fjobSay('error', f.name + ': too large (at most ' + MAXUP + ' bytes)'); return; }
  const name = safeName(isX16() ? f.name.toUpperCase() : f.name);
  fjobSay('running', 'uploading ' + name + ' (' + f.size + ' bytes) ...');
  try {
    const r = await fetch('/upload?name=' + encodeURIComponent(name), {method: 'POST', body: f});
    const j = await r.json();
    if (!r.ok) { fjobSay('error', j.error || 'upload refused'); return; }
    fUp = name; fjobSay('done', name + ' is on the server: choose what to do with it'); fselPaint();
  } catch (e) { fjobSay('error', 'upload failed'); }
}
document.getElementById('finput').onchange = e => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ''; };
addEventListener('dragover', e => { e.preventDefault(); document.body.classList.add('dragging'); });
addEventListener('dragleave', e => { if (!e.relatedTarget) document.body.classList.remove('dragging'); });
addEventListener('drop', e => { e.preventDefault(); document.body.classList.remove('dragging'); if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
function fselPaint(){
  fsel.textContent = ''; if (!fUp) return;
  const ext = (fUp.split('.').pop() || '').toLowerCase();
  fsel.append(el('b', fUp + ': '));
  if (isX16()) {
    if (!x16card('put')) { fsel.append(el('span', 'X16 card: not available on this daemon', 'na')); return; }
    if (ext == 'prg' && hasCap('x16prg', '1')) fsel.append(btn('Run (into memory, card untouched)', () => job({op: 'x16_prg', name: fUp})));
    if (ext == 'prg') fsel.append(btn('Copy to the card and run', () => job({op: 'x16_put', name: fUp, run: true, path: fDir})));
    fsel.append(btn('Copy to the card', () => job({op: 'x16_put', name: fUp, path: fDir})), el('span', ' (a running X16 restarts)', 'na'));
  } else if (isZxn()) {
    if (!zxncard('put')) { fsel.append(el('span', 'Next card: not available on this daemon', 'na')); return; }
    fsel.append(btn('Copy to the card', () => job({op: 'zxn_put', name: fUp, path: fDir})), el('span', ZXNCARD_NOTE, 'na'));
  } else if (pageCore == 'mega65') {
    if (ext == 'prg') {
      if (m65tools('m65')) fsel.append(btn('Run', () => job({op: 'm65_run', name: fUp})), btn('Run in C64 mode', () => job({op: 'm65_run', name: fUp, mode: 'c64'})));
      else fsel.append(el('span', 'm65 is not installed on this server ', 'na'));
    }
    if (m65tools('ftp')) {
      fsel.append(btn('Copy to the SD card', () => sdJob({op: 'sd_put', name: fUp})));
      if (ext == 'd81') fsel.append(btn('Copy and mount', () => sdJob({op: 'sd_put', name: fUp, mount: true})));
    }
  } else fsel.append(el('span', 'switch to the MEGA65, X16 or Next core first', 'na'));
}
function fjobSay(state, msg){ fjob.textContent = msg; fjob.className = state == 'error' ? 'err' : ''; }
// mega65_ftp takes the MEGA65 over (C64 mode for its helper, a reset at the end): asked once per page
let ftpOk = false;
const FTPWARN = 'The SD card is reached through mega65_ftp: it switches the MEGA65 to C64 mode for its helper ' +
  'program and resets the machine at the end. A program in the MEGA65\'s memory is lost. Go on?';
function sdJob(body){ if (!ftpOk && !confirm(FTPWARN)) return; ftpOk = true; job(body); }
function retryOffer(retry, only){              // mega65_ftp refused: a program is in memory
  const d = el('div');
  d.append(el('span', 'Clear the memory and retry: '));
  if (only != 'reset') d.append(btn('NEW and retry', () => { if (confirm('Type NEW at the READY prompt (the program in memory is lost) and retry?')) job(Object.assign({}, retry, {clear: 'new'})); }));
  if (only != 'new') d.append(btn('Reset and retry', () => { if (confirm('Reset the MEGA65 (a running program ends), wait for READY and retry? Not while the MEGA65 flash utility runs!')) job(Object.assign({}, retry, {clear: 'reset'})); }));
  fjob.append(d);
}
async function job(body){
  try {
    const r = await fetch('/job', {method: 'POST', body: JSON.stringify(body)}); const j = await r.json();
    if (!j.ok) { fjobSay('error', j.msg); return; }
  } catch (e) { fjobSay('error', 'server not reachable'); return; }
  fjobSay('running', body.op + ' ...');
  clearInterval(jobWait);
  jobWait = setInterval(async () => {
    let j; try { j = await (await fetch('/job')).json(); } catch (e) { return; }
    if (j.state == 'running') { fjobSay('running', (j.msg || j.op) + ' (' + (j.secs || 0) + ' s)'); return; }
    clearInterval(jobWait); fjobSay(j.state, j.msg);
    const res = j.result || {};
    if (res.retry) retryOffer(res.retry, res.only);
    if (res.confirm && confirm(j.msg)) job(res.confirm);   // not at READY: the user decides
    if (res.entries) listPaint(j.op, res);
    if (res.download && j.state == 'done') { const a = el('a'); a.href = '/download?name=' + encodeURIComponent(res.download); a.download = res.download; document.body.appendChild(a); a.click(); a.remove(); }
    if (j.state == 'done' && (j.op == 'x16_rm' || j.op == 'x16_put') && x16card('ls')) setTimeout(() => job({op: 'x16_ls', path: fDir}), 300);
    if (j.state == 'done' && ['zxn_rm', 'zxn_put', 'zxn_mkdir'].includes(j.op) && zxncard('ls')) setTimeout(() => job({op: 'zxn_ls', path: fDir}), 300);
  }, 500);
}
function listPaint(op, res){
  flist.textContent = '';
  // the X16's and the Next's cards: folders, the same look; p = the job prefix (x16_ / zxn_)
  const x16 = op == 'x16_ls' || op == 'zxn_ls', p = op == 'zxn_ls' ? 'zxn_' : 'x16_';
  if (x16) { fDir = res.dir || '/'; filesCoreDir(); }
  if (x16 && fDir != '/') {
    const tr = el('tr'), td = el('td', '', 'n'), a = el('a', '.. (up)'); a.onclick = () => job({op: p + 'ls', path: fDir.replace(/\/[^/]+\/?$/, '') || '/'});
    td.append(a); tr.append(td); flist.append(tr);
  }
  for (const e of res.entries) {
    const tr = el('tr'), td = el('td', '', 'n'), full = x16 ? (fDir.replace(/\/$/, '') + '/' + e.name) : e.name;
    if (e.dir && x16) { const a = el('a', e.name + '/'); a.onclick = () => job({op: p + 'ls', path: full}); td.append(a); }
    else td.append(el('span', e.name + (e.dir ? '/' : '') + (e.long && e.long != e.name ? '  (' + e.long + ')' : '')
                       + (e.short && e.short != e.name ? '  [' + e.short + ']' : '')));   // as the card lists it, unchanged
    tr.append(td, el('td', e.dir ? '' : String(e.size)));
    const acts = el('td');
    if (!e.dir) {
      acts.append(btn('Get', () => x16 ? job({op: p + 'get', path: full}) : sdJob({op: 'sd_get', name: e.name})));
      acts.append(btn('Delete', () => { if (confirm('Delete ' + full + ' from the card?' + (p == 'zxn_' ? ZXNCARD_NOTE : ''))) (x16 ? job : sdJob)(x16 ? {op: p + 'rm', path: full} : {op: 'sd_del', name: e.name}); }));
      if (!x16 && /\.d81$/i.test(e.name)) acts.append(btn('Mount', () => sdJob({op: 'sd_mount', name: e.name})));
    }
    tr.append(acts); flist.append(tr);
  }
}
function filesCoreDir(){ const sp = fcard.querySelector('span'); if (sp && (isX16() || isZxn())) sp.textContent = ' ' + fDir; }
document.getElementById('bklog').onclick = async () => {
  const pre = document.getElementById('klog'); pre.style.display = 'block';
  let j; try { j = await (await fetch('/keylog')).json(); } catch (e) { pre.textContent = 'server not reachable'; return; }
  const log = j.x16keylog || [], t1 = log.length ? log[log.length - 1].t : 0;   // times relative to the newest entry
  pre.textContent = 'page sent last: ' + (j.keys_last || '-') + '\n' + (j.note ? j.note + '\n' : '') +
    log.map(e => (e.t - t1).toFixed(2).padStart(7) + ' s  key ' + String(e.key).padStart(3) +
                                  (e.up ? ' up  ' : ' down') + '  ' + e.src).join('\n');
};
document.getElementById('ftype').onclick = () => { const t = document.getElementById('ftext').value; if (t) job({op: 'type', text: t}); };
let lastseq = -1, stalled = 0;
function startStream(){ scr.src = '/stream?' + Date.now(); }
// the Next-compatible core: its picture 1:1 (the capture follows its HDMI timing, 720x576 or 720x480),
// shown at 1x / 2x / 3x (exact, nearest neighbour) or Fit (as large as the area allows, aspect kept);
// default 2x, the choice remembered per browser.  The picture area scrolls when the picture is larger.
const wrapEl = document.getElementById('wrap'), zscale = document.getElementById('zscale');
const ZSCALES = ['1', '2', '3', 'fit'];
let zScale = '2';
try { const v = localStorage.getItem('zxnscale'); if (ZSCALES.includes(v)) zScale = v; } catch (e) {}
zscale.value = zScale;
zscale.onchange = () => { zScale = ZSCALES.includes(zscale.value) ? zscale.value : '2';
  try { localStorage.setItem('zxnscale', zScale); } catch (e) {} fitNative(); };
function nativeSize(nw, nh, scale, aw, ah){        // the shown size of an nw x nh picture in an aw x ah area
  if (scale == 'fit') { const f = Math.min(aw / nw, ah / nh); return [Math.max(1, Math.floor(nw * f)), Math.max(1, Math.floor(nh * f))]; }
  const k = ZSCALES.includes(scale) ? parseInt(scale) : 2;
  return [nw * k, nh * k];
}
function fitNative(){
  const nw = scr.naturalWidth, nh = scr.naturalHeight;
  if (pageFam != 'zxn' || !nw || !nh) {
    if (scr.classList.contains('native')) { scr.classList.remove('native'); wrapEl.classList.remove('native'); scr.style.width = scr.style.height = ''; }
    return;
  }
  scr.classList.add('native'); wrapEl.classList.add('native');
  const [sw, sh] = nativeSize(nw, nh, zScale, wrapEl.clientWidth, wrapEl.clientHeight);
  const w = sw + 'px', h = sh + 'px';
  if (scr.style.width != w || scr.style.height != h) { scr.style.width = w; scr.style.height = h; }
}
addEventListener('resize', fitNative);
scr.addEventListener('load', fitNative);
// ---- power (only with the viewer's --power-* options): state, Power off / on, the log; while the rig is
// off, going down or not up yet, the machine's controls are disabled (the server holds them back too)
const pwr = document.getElementById('pwr'), pwst = document.getElementById('pwst'), plog = document.getElementById('plog'),
  pwoff = document.getElementById('pwoff'), pwon = document.getElementById('pwon'), pwcut = document.getElementById('pwcut'),
  pwmsg = document.getElementById('pwmsg');
const PW_KEEP = new Set(['bfs', 'bsnd', 'bpix', 'bhelp', 'bkv', 'pwoff', 'pwon', 'pwcut']);
const PW_TEXT = {'shutting down': 'shutting down ...', starting: 'starting ...'};
let pwState = '', pwLastResult = '';
async function powerReq(body){
  try { const r = await fetch('/power', {method: 'POST', body: JSON.stringify(body)}); const j = await r.json();
        say('power: ' + (j.msg || (r.ok ? 'ok' : 'refused')), 15); }
  catch (e) { say('server not reachable'); }
}
pwoff.onclick = () => { if (confirm('Power off the rig?\n\nThe module shuts down cleanly first; the plug is switched off only once it has '
  + 'stopped answering (at least 20 s).\nThe board and everything unsaved on the running core is lost.')) powerReq({op: 'off', confirm: true}); };
pwon.onclick = () => powerReq({op: 'on'});
pwcut.onclick = () => { if (confirm('m65d does not answer: the module is hung or already down.\n\nCut the power WITHOUT a clean shutdown? '
  + 'If Linux on the module is still running, its flash file systems can be damaged.')
  && confirm('Really cut the power now?')) powerReq({op: 'cut', confirm: 'cut power anyway'}); };
pwst.onclick = () => { plog.style.display = plog.style.display == 'block' ? 'none' : 'block'; };
function powerGate(blocked){
  for (const b of document.querySelectorAll('#bar button, #bar select')) {
    if (PW_KEEP.has(b.id)) continue;
    if (blocked) { b.dataset.pwoff = '1'; b.disabled = true; }
    else if (b.dataset.pwoff) { delete b.dataset.pwoff; b.disabled = false; }
  }
  if (blocked) { allup(); if (mLocked) document.exitPointerLock(); if (files.style.display == 'block') filesShow(false); }
}
function powerApply(p){                        // -> true while the machine's controls are held back
  if (!p || !p.enabled) { pwr.hidden = true; delete document.body.dataset.power; return false; }
  const st = p.state || 'unknown';
  pwr.hidden = false; document.body.dataset.power = st;
  pwst.textContent = 'Power: ' + (PW_TEXT[st] || st); pwst.className = 'pw-' + st.replace(' ', '');
  pwoff.disabled = p.busy || st == 'off';
  pwon.disabled = p.busy || (st == 'on' && p.m65d) || st == 'shutting down' || st == 'starting';
  pwcut.hidden = !p.can_cut; pwcut.disabled = p.busy;
  const last = (p.log || []).slice(-1)[0] || '';
  pwst.title = (last ? last + '\n' : '') + 'the power log (click)';
  plog.textContent = (p.log || []).join('\n') || 'no power actions yet';
  if (p.result && p.result != pwLastResult && !p.busy) { if (pwLastResult || pwState) say('power: ' + p.result, 20); pwLastResult = p.result; }
  pwState = st;
  const blocked = st == 'off' || st == 'shutting down' || (st == 'starting' && !p.m65d);
  pwmsg.textContent = st == 'off' ? 'Powered off' : st == 'shutting down' ? 'Shutting down ...' : blocked ? 'Starting ...' : '';
  pwmsg.style.display = pwmsg.textContent ? 'block' : 'none';
  return blocked;
}
startStream();
setInterval(async () => {
  try {
    const s = await (await fetch('/state')).json();
    if (powerApply(s.power)) {                 // off / going down / not up: no core, no capture, no errors
      powerGate(true); S = s;
      const p = s.power, last = (p.log || []).slice(-1)[0] || '';
      if (Date.now() > noteUntil) st.textContent = p.state == 'off' ? 'powered off' + (p.msg ? ' | ' + p.msg : '')
        : (p.state + (p.busy && last ? ': ' + last.slice(9) : ''));
      lastseq = s.seq; stalled = 0;
      return;
    }
    powerGate(false);
    let t = s.paused > 0 ? 'picture paused for a test (' + Math.ceil(s.paused) + ' s)' :
            s.running ? 'live' : 'no picture' + (s.err ? ': ' + s.err : '');
    if (s.m65err) t += ' | ' + s.m65err;
    if (s.size) t += ' ' + s.size + '@' + s.fps;
    if (s.busy) t += ' | busy: ' + s.busy.split('/').pop() + ' owns the MEGA65 (keys wait)';
    if (s.core == 'x16' && s.keypath && s.keypath != 'pckeys') t += ' | X16 keys: ' + s.keypath;
    S = s;
    const js = coreStatus();
    if (js) t = js + ' | ' + t;
    else if (s.switching) t = 'core switch in progress (the FPGA is loading) | ' + t;
    applyCore();
    const zsrv = document.getElementById('zsrv'), zs = (s.zxn_server || '').replace(/:80$/, ''),
          zu = zs ? 'http://' + zs + '/' : '';
    if (zsrv.getAttribute('href') != (zu || null)) {
      if (zu) { zsrv.href = zu; zsrv.textContent = 'Served by the Next: ' + zu; zsrv.hidden = false; }
      else { zsrv.removeAttribute('href'); zsrv.textContent = ''; zsrv.hidden = true; }
    }
    fitNative();
    if (s.power && s.power.enabled) {
      const p = s.power, last = (p.log || []).slice(-1)[0] || '';
      if (p.busy && last) t = 'power: ' + last.slice(9) + ' | ' + t;
      else if (p.msg) t = 'power: ' + p.msg + ' | ' + t;
      else if (p.can_cut) t = 'power: m65d does not answer | ' + t;
    }
    if (Date.now() > noteUntil) st.textContent = t;
    if (s.core !== undefined && (s.core != mCore || (s.ports || '') != mPorts)) { mCore = s.core; mPorts = s.ports || ''; mPaint(); }
    if (s.seq == lastseq && s.paused <= 0) { if (++stalled >= 3) { stalled = 0; startStream(); } } else stalled = 0;
    lastseq = s.seq;
  } catch (e) { st.textContent = 'server not reachable'; }
}, 1000);
</script></body></html>
"""


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    cap = None
    au = None
    chargen = None
    keys = None
    m65 = None
    mouse = None
    coreinfo = None
    jobs = None
    power = None
    x16rom = {}
    x16views = None

    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        cap = self.cap
        if path == "/":
            km = {"codes": CODES, "restore": RESTORE_CODE, "views": build_views(), "petscii": KEY_PETSCII,
                  "x16": self.x16views, "zxn": ZXN_VIEWS, "maxUpload": self.jobs.max_upload}
            self.reply(200, PAGE.replace("__KEYMAP__", json.dumps(km)), "text/html; charset=utf-8")
        elif path == "/state":
            with cap.cv:
                st = {"running": cap.proc is not None, "seq": cap.seq, "viewers": cap.viewers,
                      "stalls": cap.stalls,
                      "audio": self.au.proc is not None, "listeners": self.au.listeners,
                      "paused": max(0.0, cap.pause_until - time.time()), "err": cap.err,
                      "m65err": self.m65.last_err or self.mouse.last_err}
            if cap.disabled:
                st["err"] = "capture off (--no-capture)"
            pw = self.power
            pw.seen = time.time()
            st["power"] = pw.snapshot() if pw.enabled else {"enabled": False}
            if pw.blocked():
                st["m65err"] = ""               # powered off / going down: not an error
            ci = self.coreinfo
            ci.asked = time.time()
            if not pw.blocked():                # going down / off / not up: never wait for m65d here
                ci.fresh(2.0)
            st.update(core=ci.core, switching=ci.switching, ports=ci.ports, slot1=ci.slot1, mouse_cmds=self.mouse.cmds,
                      size=cap.live[0] if cap.proc is not None else "", fps=cap.live[1] if cap.proc is not None else 0,
                      profile="%s@%s" % (cap.size, cap.fps), caps=ci.caps, cores=ci.cores, tools=self.jobs.tools(),
                      job=self.jobs.state(), busy=self.keys.busy or "", keys_last=self.keys.last_line,
                      keypath=("pckeys" if self.keys.pc_ok else "keys (fallback: some X16 keys missing)"
                               if self.keys.pc_ok is False else "") if ci.core == "x16" else
                      "pckeys" if ci.fam == "zxn" else "keys", fam=ci.fam, hz=ci.hz,
                      zxn_server=ci.zxn_server if ci.fam == "zxn" else "",
                      x16cfg=ci.x16cfg if ci.fam == "x16" else None)
            self.reply(200, json.dumps(st))
        elif path == "/x16chargen":
            cs = self.x16rom.get("charset")
            if cs is None:
                self.reply(503, "{}")
            else:
                self.reply(200, cs, "application/octet-stream")
        elif path == "/job":
            self.reply(200, json.dumps(self.jobs.state()))
        elif path == "/power":
            if not self.power.enabled:
                self.reply(404, "{}")
            else:
                self.reply(200, json.dumps(self.power.snapshot(lines=60)))
        elif path == "/keylog":                 # diagnosis: what the viewer sent last, what reached the X16
            out = {"keys_last": self.keys.last_line, "x16keylog": None, "note": ""}
            ci = self.coreinfo
            if "1" not in ci.caps.get("x16keylog", []):
                out["note"] = "this m65d has no x16keylog"
            elif ci.core != "x16":
                out["note"] = "the X16 core is not running"
            else:
                r = ask(self.m65.host, self.m65.port, "x16keylog")
                try:
                    out["x16keylog"] = json.loads(r[3:]) if r.startswith("ok") else None
                except ValueError:
                    out["note"] = "unexpected x16keylog reply: %s" % r[:120]
                if out["x16keylog"] is None and not out["note"]:
                    out["note"] = r[:120] or "m65d unreachable"
            self.reply(200, json.dumps(out))
        elif path == "/download":
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            name = q.get("name", [""])[0]
            fp = os.path.join(self.jobs.out, name)
            if not safe_name(name) or not os.path.isfile(fp):
                self.reply(404, "{}")
                return
            with open(fp, "rb") as f:
                d = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(d)))
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(d)
        elif path == "/chargen":
            # never through the monitor pipe while the Next-compatible core runs: there it can carry the
            # core's ESP UART (its modem would get the monitor command)
            d = None if self.coreinfo.fam == "zxn" or self.power.blocked() else self.chargen.get()
            if d is None:
                self.reply(503, "{}")
            else:
                self.reply(200, d, "application/octet-stream")
        elif path == "/stream":
            self.stream()
        elif path in ("/frame.jpg", "/frame.png"):
            self.frame(path.endswith(".png"))
        elif path == "/audio":
            self.audio(None)
        elif path == "/audio.wav":
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            self.audio(max(0.1, min(float(q.get("s", ["5"])[0]), 600.0)))
        else:
            self.reply(404, "{}")

    FRAME_DEFAULT = "720x576"           # what /frame.* gave before the per-core capture profiles

    def frame(self, png):
        """GET /frame.png|jpg[?size=WxH|native][&download=1]: a fresh frame; without size= 720x576 as
        before (tools written for the MEGA65 picture keep working on every core) -- except on the
        Next-compatible core: its native size --, native = the live capture size, WxH = scaled to that
        (16..1920 x 16..1200)"""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        # the Next-compatible core: its own HDMI size by default (720x480 at 60 Hz is not rescaled to 576)
        want = q.get("size", ["native" if self.coreinfo.fam == "zxn" else self.FRAME_DEFAULT])[0]
        if want != "native" and not re.match(r"^\d{2,4}x\d{2,4}$", want):
            self.reply(400, json.dumps({"error": "size=WxH or size=native"}))
            return
        if want != "native":
            w, h = (int(v) for v in want.split("x"))
            if not (16 <= w <= 1920 and 16 <= h <= 1200):
                self.reply(400, json.dumps({"error": "size out of range"}))
                return
        self.coreinfo.fresh(2.0)                # the capture profile of the core that runs NOW
        f = self.cap.fresh()
        if f is None:
            paused = max(0.0, self.cap.pause_until - time.time())
            self.reply(503, json.dumps({"error": "paused" if paused else "no picture", "paused": paused,
                                        "err": self.cap.err}))
            return
        live = self.cap.live[0]
        scale = want != "native" and want != live
        if png or scale:
            argv = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "mjpeg", "-i", "pipe:0", "-frames:v", "1"]
            if scale:
                argv += ["-vf", "scale=%s:%s:flags=lanczos" % tuple(want.split("x"))]
            argv += ["-f", "image2pipe"] + (["-vcodec", "png"] if png else ["-vcodec", "mjpeg", "-q:v", "2"])
            r = subprocess.run(argv + ["pipe:1"], input=f, capture_output=True)
            if r.returncode or not r.stdout:
                self.reply(500, json.dumps({"error": r.stderr.decode("latin-1")[-200:]}))
                return
            f = r.stdout
        self.send_response(200)
        self.send_header("Content-Type", "image/png" if png else "image/jpeg")
        self.send_header("Content-Length", str(len(f)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Capture-Size", live)
        if q.get("download"):
            self.send_header("Content-Disposition", 'attachment; filename="%s-%s.%s"' % (
                self.coreinfo.core or "screen", time.strftime("%Y%m%d-%H%M%S"), "png" if png else "jpg"))
        self.end_headers()
        self.wfile.write(f)

    def audio(self, seconds):
        au = self.au
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        total = None if seconds is None else int(seconds * 48000) * 4
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream" if total is None else "audio/wav")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        with au.cv:
            au.listeners += 1
            pos = au.seq
        log("listener +1 from", self.client_address[0])
        try:
            if total is not None:
                self.wfile.write(b"RIFF" + struct.pack("<I", 36 + total) + b"WAVEfmt "
                                 + struct.pack("<IHHIIHH", 16, 1, 2, 48000, 192000, 4, 16)
                                 + b"data" + struct.pack("<I", total))
            sent, idle = 0, 0
            while total is None or sent < total:
                data, pos = au.listen(pos)
                if not data:
                    idle += 1
                    if idle >= 5:               # 10 s without sound (paused / device gone): end
                        break
                    continue
                idle = 0
                if total is not None:
                    data = data[:total - sent]
                self.wfile.write(data)
                sent += len(data)
        except OSError:
            pass
        finally:
            with au.cv:
                au.listeners -= 1
                au.last_leave = time.time()
            log("listener -1")

    def stream(self):
        self.coreinfo.fresh(2.0)
        cap = self.cap
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        with cap.cv:
            cap.viewers += 1
            seen = cap.seq
        log("viewer +1 from", self.client_address[0])
        try:
            while True:
                with cap.cv:
                    if not cap.cv.wait_for(lambda: cap.seq != seen, timeout=10):
                        continue
                    seen, frame = cap.seq, cap.frame
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                                 % len(frame) + frame + b"\r\n")
        except OSError:
            pass
        finally:
            with cap.cv:
                cap.viewers -= 1
                cap.last_leave = time.time()
            log("viewer -1")

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        if u.path == "/upload":                 # raw file body: /upload?name=NAME
            name = urllib.parse.parse_qs(u.query).get("name", [""])[0]
            if n > self.jobs.max_upload or not safe_name(name):
                self.close_connection = True    # the body is not read
                self.reply(413 if n > self.jobs.max_upload else 400, json.dumps(
                    {"error": "file too large (at most %d bytes)" % self.jobs.max_upload
                     if n > self.jobs.max_upload else "bad file name (letters, digits, . _ -, up to 64)"}))
                return
            ok, msg = self.jobs.store(name, self.rfile, n)
            log("upload %s from %s: %s" % (name, self.client_address[0], msg))
            self.reply(200 if ok else 400, json.dumps({"name": name, "msg": msg} if ok else {"error": msg}))
            return
        raw = self.rfile.read(n) if 0 < n <= 65536 else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        if u.path == "/power":
            self.power_post(body if isinstance(body, dict) else {})
            return
        if self.power.blocked() and u.path in ("/keys", "/mouse", "/job", "/cmd"):
            # powered off, going down or not up yet: nothing reaches the module (no error storm)
            self.reply(409, json.dumps({"reply": "power: %s" % self.power.state, "ok": False,
                                        "msg": "power: %s" % self.power.state}))
            return
        if u.path == "/keys":
            down = [c for c in body.get("down", []) if isinstance(c, str)][:24]
            self.keys.update(str(body.get("sid")), int(body.get("seq", 0)), down)
            self.reply(200, "{}")
        elif u.path == "/mouse":
            try:
                lim = lambda v: max(-4096, min(4096, int(v)))
                self.mouse.update(str(body.get("sid")), int(body.get("seq", 0)), lim(body.get("dx", 0)),
                                  lim(body.get("dy", 0)), int(body.get("b", 0)) & 7, lim(body.get("w", 0)))
            except (TypeError, ValueError):
                self.reply(400, "{}")
                return
            self.reply(200, "{}")
        elif u.path == "/job":
            ok, msg = self.jobs.start(body if isinstance(body, dict) else {})
            if ok:
                log("job", body.get("op"), "from", self.client_address[0])
            self.reply(200 if ok else 409, json.dumps({"ok": ok, "msg": msg}))
        elif u.path == "/cmd":
            c = body.get("cmd")
            if self.keys.busy and c == "reset":
                self.jobs.cancel()              # a stuck card tool must not lock the machine: Reset wins
                time.sleep(0.5)
            elif self.keys.busy and c != "capslock":
                self.reply(409, json.dumps({"reply": "busy: %s owns the MEGA65 (Reset stops it)"
                                                     % os.path.basename(self.keys.busy)}))
                return
            sync = {"core": None, "view": "view toggle", "kbdmap": "kbdmap toggle"}
            if c in sync:
                line = sync[c]
                if c == "core":
                    to = body.get("to")
                    if not isinstance(to, str) or to not in self.coreinfo.names():
                        self.reply(400, "{}")
                        return
                    self.keys.release()
                    self.mouse.release()
                    line = "core " + to
                r = ask(self.m65.host, self.m65.port, line, timeout=30.0)
                self.coreinfo.poke()
                log("cmd", line, "from", self.client_address[0], "->", r)
                self.reply(200, json.dumps({"reply": r or "m65d unreachable"}))
                return
            if c == "zxn":                      # the Next's buttons: an m65d `zxn` action
                what = body.get("what")
                if what not in ZXN_SPECIALS or self.coreinfo.fam != "zxn":
                    self.reply(400, json.dumps({"reply": "unknown action" if what not in ZXN_SPECIALS
                                                else "not on this core"}))
                    return
                self.keys.release()
                self.m65.send("zxn " + what)
                log("cmd zxn", what, "from", self.client_address[0])
                self.reply(200, "{}")
                return
            if c == "x16":                      # the X16's speed / CPU options: m65d `x16 speed|cpu ...`
                what, arg = body.get("what"), str(body.get("arg", ""))
                ok = (what == "speed" and (arg in ("next", "max", "min") or arg.isdigit() and len(arg) <= 2)
                      or what == "cpu" and arg in ("02", "816", "toggle"))
                if not ok or self.coreinfo.fam != "x16":
                    self.reply(400, json.dumps({"reply": "unknown action" if not ok else "not on this core"}))
                    return
                line = "x16 %s %s" % (what, arg) + (" reset" if what == "cpu" else "")
                if what == "cpu":
                    self.keys.release()         # the machine is reset
                r = ask(self.m65.host, self.m65.port, line, timeout=10.0)
                self.coreinfo.poke()
                log("cmd", line, "from", self.client_address[0], "->", r)
                self.reply(200, json.dumps({"reply": r or "m65d unreachable"}))
                return
            if c == "x16_nmi":
                if "1" not in self.coreinfo.caps.get("x16nmi", []):
                    self.reply(409, json.dumps({"reply": "NMI: not in this bitstream / daemon"}))
                    return
                c = "restore_tap"
            if c == "reset":
                self.keys.release()
                self.m65.send("reset")
            elif c == "restore_tap":
                for line in ("restore 1", "sleep 0.08", "restore 0"):
                    self.m65.send(line)
            elif c == "freezer":
                for line in ("restore 1", "sleep 1.2", "restore 0"):
                    self.m65.send(line)
            elif c == "utilmenu":               # the boot utility menu (m65d holds ALT and resets)
                self.keys.release()
                self.m65.send("utilmenu")
            elif c == "capslock":
                self.m65.send("capslock %d" % (1 if body.get("on") else 0))
            else:
                self.reply(400, "{}")
                return
            log("cmd", c, "from", self.client_address[0])
            self.reply(200, "{}")
        elif u.path == "/pause":
            s = float(urllib.parse.parse_qs(u.query).get("s", ["60"])[0])
            with self.cap.cv:
                self.cap.pause_until = time.time() + max(0.0, min(s, 3600.0))
            log("capture and audio paused for %.0f s" % s)
            self.reply(200, "{}")
        else:
            self.reply(404, "{}")


    def power_post(self, body):
        """POST /power {op: on | off | cut, confirm}: off needs confirm true, cut the text
        Power.CUT_CONFIRM and an m65d that does not answer"""
        pw, op = self.power, body.get("op")
        if not pw.enabled:
            self.reply(404, "{}")
            return
        if op in ("off", "cut") and self.keys.busy:
            self.reply(409, json.dumps({"ok": False, "msg": "a Files job owns the machine: wait for it (or Reset)"}))
            return
        if op == "cut" and ask(self.m65.host, self.m65.port, "core", timeout=3.0):
            self.reply(409, json.dumps({"ok": False, "msg": "m65d answers: use Power off (the clean shutdown)"}))
            return
        if op in ("off", "cut"):
            self.keys.release()
            self.mouse.release()
        ok, msg = pw.start(op, body.get("confirm"), self.client_address[0])
        log("power", op, "from", self.client_address[0], "->", msg)
        self.reply(200 if ok else 409, json.dumps({"ok": ok, "msg": msg}))


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], ConnectionError):
            return                      # a page that went away mid-reply (closed tab, a client's time-out)
        super().handle_error(request, client_address)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", required=True, help="ADDR:PORT (a LAN address, not 0.0.0.0)")
    ap.add_argument("--m65", required=True, help="the Linux module (m65d control port 4511)")
    ap.add_argument("--video", default="/dev/video0")
    ap.add_argument("--size", default="720x576")
    ap.add_argument("--fps", type=int, default=50)
    ap.add_argument("--audio", default="hw:2,0", help="ALSA capture device of the dongle")
    ap.add_argument("--source", choices=("yuyv", "mjpeg"), default="yuyv",
                    help="yuyv: uncompressed frames, JPEG made here (sharper); mjpeg: the dongle's own JPEG")
    ap.add_argument("--jpegq", type=int, default=3, help="JPEG quantiser for --source yuyv (2 best .. 31)")
    ap.add_argument("--ctl-port", type=int, default=4511, help="m65d's control port (tests: a fake m65d)")
    ap.add_argument("--no-capture", action="store_true",
                    help="never open the dongle (picture and sound absent; page, keys, mouse work)")
    ap.add_argument("--profile", action="append", default=[], metavar="CORE=WxH@FPS",
                    help="capture profile per core (default x16=640x480@60; other cores --size / --fps)")
    ap.add_argument("--mon-port", type=int, default=4510, help="the module's MEGA65 monitor port (m65io)")
    ap.add_argument("--x16-rom", default="", help="X16 ROM file on this PC: keymap legends and PETSCII "
                    "graphics of the X16 keyboard views (read at the start, never served whole)")
    here = os.path.dirname(os.path.abspath(__file__))
    tool = lambda n: shutil.which(n) or next((p for p in (os.path.join(here, "..", "ext", "mega65-tools", "bin", n),
                                                         os.path.join(here, "..", "mega65-tools", "bin", n))
                                              if os.access(p, os.X_OK)), "")
    ap.add_argument("--m65-tool", default=tool("m65"), help="mega65-tools' m65 (load + run a PRG)")
    ap.add_argument("--ftp-tool", default=tool("mega65_ftp"), help="mega65-tools' mega65_ftp (SD card)")
    ap.add_argument("--scp", default="scp", help="scp for the X16 card files")
    ap.add_argument("--ssh-user", default="root")
    ap.add_argument("--spool", default=os.path.join(here, "m65web_spool"), help="uploads / downloads")
    ap.add_argument("--max-upload", type=int, default=64 << 20)
    ap.add_argument("--power-on-cmd", default="", metavar="CMD",
                    help="switches the rig's plug on (split like a shell line, run without a shell)")
    ap.add_argument("--power-off-cmd", default="", metavar="CMD",
                    help="switches the plug off; run only once the module is silent after m65d poweroff")
    ap.add_argument("--power-status-cmd", default="", metavar="CMD", help="prints ON or OFF (recommended)")
    ap.add_argument("--power-ping-cmd", default="ping -n -q -c 1 -W 1 {host}", metavar="CMD",
                    help="one liveness probe of the module, exit 0 = answers ({host} = --m65)")
    ap.add_argument("--reset-wait", type=float, default=8.0,
                    help="seconds from an m65d reset to the MEGA65's READY (Files: reset and retry)")
    a = ap.parse_args()
    host, port = a.bind.rsplit(":", 1)
    pcmd = {k: shlex.split(getattr(a, "power_%s_cmd" % k)) for k in ("on", "off", "status", "ping")}
    if bool(pcmd["on"]) != bool(pcmd["off"]):
        ap.error("--power-on-cmd and --power-off-cmd go together")
    # the Next-compatible core: 720x576 at 50 Hz, 720x480 at 60 Hz (its 50/60 bit; keys zxn / zxn60)
    profiles = {"x16": ("640x480", 60), "zxn": ("720x576", 50), "zxn60": ("720x480", 60)}
    for p in a.profile:
        m = re.match(r"^(\w+)=(\d+x\d+)@(\d+)$", p)
        if not m:
            ap.error("--profile CORE=WxH@FPS")
        profiles[m.group(1)] = (m.group(2), int(m.group(3)))
    Handler.m65 = M65(a.m65, a.ctl_port)
    Handler.cap = Capture(a.video, a.size, a.fps, a.source, a.jpegq, profiles)
    Handler.cap.disabled = a.no_capture
    Handler.coreinfo = CoreInfo(a.m65, a.ctl_port, active=lambda: Handler.cap.proc is not None or Handler.cap.wanted())
    Handler.coreinfo.listeners.append(Handler.cap.set_core)
    pw = Handler.power = Power(a.m65, a.ctl_port, pcmd["on"], pcmd["off"], pcmd["status"], pcmd["ping"], Handler.coreinfo)
    Handler.m65.paused = pw.blocked
    Handler.cap.off = pw.off
    # m65d is not asked while the module goes down, nor while it is off (the plug status says when it
    # comes back; without a status command m65d itself is the only sign)
    Handler.coreinfo.paused = lambda: pw.enabled and (pw.state == "shutting down" or pw.off() and bool(pw.status_cmd))
    Handler.keys = Keys(Handler.m65, core=lambda: Handler.coreinfo.core, fam=lambda: Handler.coreinfo.fam)
    Handler.mouse = Mouse(a.m65, a.ctl_port)
    Handler.mouse.paused = pw.blocked
    Handler.chargen = Chargen(a.m65)
    Handler.chargen.port = a.mon_port
    Handler.au = Audio(a.audio, Handler.cap)
    Handler.jobs = Jobs(a, Handler.keys, Handler.mouse, Handler.chargen, Handler.coreinfo, Handler.m65)
    Handler.x16rom = load_x16_rom(a.x16_rom)
    Handler.x16views = build_x16_views(Handler.x16rom)
    global ZXN_VIEWS
    ZXN_VIEWS = build_zxn_views()
    srv = Server((host, int(port)), Handler)
    log("m65web on http://%s:%s/" % (host, port))
    signal.signal(signal.SIGTERM, lambda *x: sys.exit(0))      # run the clean-up below
    try:
        srv.serve_forever()
    finally:
        Handler.keys.release()
        if Handler.mouse.b or Handler.mouse.sent_b:      # no buttons left held at m65d
            ask(a.m65, a.ctl_port, "mouse 0 0 0", timeout=1.0)
        Handler.cap.pause_until = time.time() + 1e9
        Handler.cap.stop()
        Handler.au.stop()


if __name__ == "__main__":
    main()
