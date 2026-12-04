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
- No authentication: bind it to a LAN address only.  Only the fixed commands below reach m65d.
Python standard library only.
"""
import argparse
import http.server
import json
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
    print(time.strftime("%H:%M:%S"), *a, flush=True)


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


class M65:
    """Ordered sender of control commands to m65d (one short TCP connection per command)."""

    def __init__(self, host):
        self.host = host
        self.q = []
        self.cv = threading.Condition()
        self.last_err = ""
        threading.Thread(target=self.run, daemon=True).start()

    def send(self, line):
        with self.cv:
            self.q.append(line)
            self.cv.notify()

    def run(self):
        while True:
            with self.cv:
                while not self.q:
                    self.cv.wait()
                line = self.q.pop(0)
            if line.startswith("sleep "):
                time.sleep(float(line.split()[1]))
                continue
            try:
                with socket.create_connection((self.host, 4511), timeout=3) as s:
                    s.sendall((line + "\n").encode())
                    s.settimeout(3)
                    r = s.recv(4096).decode("latin-1").strip()
                if not r.startswith("ok"):
                    self.last_err = "%s -> %s" % (line, r)
                    log("m65d:", self.last_err)
                else:
                    self.last_err = ""
            except OSError as e:
                self.last_err = "m65d unreachable: %s" % e
                log(self.last_err)


class Chargen:
    """The upper-case / graphics character set (2 KB at $2D000 in the MEGA65's ROM), read once
    through the serial monitor port of the module (m65io, TCP 4510) and kept."""

    def __init__(self, host):
        self.host = host
        self.data = None
        self.lock = threading.Lock()

    def read256(self, addr):
        import re
        with socket.create_connection((self.host, 4510), timeout=3) as s:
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
    def __init__(self, m65):
        self.m65 = m65
        self.lock = threading.Lock()
        self.cols = [0] * 9
        self.ded = 0
        self.restore = 0
        self.owner = None       # page session that holds keys
        self.seq = -1
        self.stamp = 0.0
        threading.Thread(target=self.watchdog, daemon=True).start()

    def apply(self, cols, restore, ded=0):
        if cols != self.cols or ded != self.ded:
            self.cols, self.ded = cols, ded
            self.m65.send("keys " + " ".join("%02x" % c for c in cols) + " %02x" % ded)
        if restore != self.restore:
            self.restore = restore
            self.m65.send("restore %d" % restore)

    def update(self, sid, seq, down):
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
            self.apply(cols, restore, ded)

    def release(self):
        with self.lock:
            self.apply([0] * 9, 0)

    def watchdog(self):
        while True:
            time.sleep(0.5)
            with self.lock:
                if (any(self.cols) or self.ded or self.restore) and time.time() - self.stamp > 1.5:
                    log("keys: no report for 1.5 s, releasing")
                    self.apply([0] * 9, 0)


class Capture:
    def __init__(self, dev, size, fps, source="yuyv", jpegq=3):
        self.dev, self.size, self.fps = dev, size, fps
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
        threading.Thread(target=self.manage, daemon=True).start()

    def wanted(self):
        return (time.time() >= self.pause_until
                and (self.viewers > 0 or time.time() - self.last_leave < 5.0))

    def fresh(self, timeout=8.0):
        """A frame captured after this call (None when paused or no picture arrives).  Starts the
        capture if it is not running and keeps it open for 5 s more, so a series of requests
        does not reopen the device each time."""
        with self.cv:
            if time.time() < self.pause_until:
                return None
            self.last_leave = time.time()
            asked = self.seq
            ok = self.cv.wait_for(lambda: self.proc is not None and self.seq > asked + 1
                                  and self.seq - self.start_seq >= 25, timeout=timeout)
            self.last_leave = time.time()
            return self.frame if ok else None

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
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "v4l2"]
        if self.source == "mjpeg":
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
        log("capture started (pid %d)" % p.pid)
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
            log("capture stopped")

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
                    self.frame = buf[a:b + 2]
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
        return (time.time() >= self.cap.pause_until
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
#bar{height:30px;display:flex;gap:8px;align-items:center;padding:0 8px;background:#151515}
#bar button{background:#2a2a2a;color:#ddd;border:1px solid #444;border-radius:3px;padding:2px 8px}
#st{margin-left:auto;white-space:nowrap}
#wrap{height:calc(100% - 30px);display:flex;justify-content:center;align-items:center}
#scr{height:100%;aspect-ratio:4/3;max-width:100%;object-fit:fill;image-rendering:auto;background:#111}
#scr.sharp{image-rendering:pixelated}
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
#kbd .k.held{background:#c8a000;color:#000;border-color:#fff}
#kbd .k.held .pc,#kbd .k.held .sh{color:#000}
#kbd .k.latch{outline:2px solid #6c6}
#kbd .k.dead{background:#17171c;color:#555;border-color:#333;cursor:default}
#kbd .xl{color:#999;font-size:11px;margin:5px 2px 0}
#kbd .note{color:#999;font-size:11px;margin:2px 2px 0}
#help{position:fixed;top:36px;left:8px;background:#151515e8;border:1px solid #444;padding:8px 12px;display:none;line-height:1.5}
.on{outline:2px solid #6c6}
</style></head><body>
<div id="bar">
 <button id="bfs">Full screen</button>
 <button id="bres">RESTORE</button>
 <button id="bfrz">Freezer</button>
 <button id="brst">Reset</button>
 <button id="butl">Utilities</button>
 <button id="bsnd">Sound: off</button>
 <button id="bpix">Pixels: smooth</button>
 <button id="bkbd">Keyboard</button>
 <button id="bkv">Layout: PC</button>
 <button id="bhelp">Keys</button>
 <span id="st">connecting</span>
</div>
<div id="wrap"><img id="scr" alt=""></div>
<div id="kbd"></div>
<div id="help">Keys are positional, as on the USB keyboard at the machine:<br>
Esc = RUN/STOP &nbsp; Page Up = RESTORE (hold 1 s: freezer) &nbsp; Page Down = &pound;<br>
Backspace/Del = INST/DEL &nbsp; Insert = INST &nbsp; Home = CLR/HOME &nbsp; End = &uarr;<br>
Ctrl = CTRL &nbsp; Alt = ALT &nbsp; Right Alt or Win = MEGA &nbsp; Tab = TAB &nbsp; Scroll Lock = NO SCROLL &nbsp; Pause = HELP<br>
` - = [ ] ; ' \ &nbsp;&rarr;&nbsp; &larr; + - @ * : ; = &nbsp;&nbsp; F2/4/6/8/10/12 = SHIFT + F1/3/5/7/9/11<br>
The browser keeps a few combinations for itself (Ctrl+W, Ctrl+T, Ctrl+N, Alt+Tab).<br>
Click the picture first so the page has the keyboard.</div>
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
addEventListener('keydown', e => { e.preventDefault(); if (e.repeat || down.has(e.code)) return; if (e.code == 'CapsLock') { capsToggle(); return; } down.add(e.code); report(); });
addEventListener('keyup', e => { e.preventDefault(); if (down.delete(e.code)) report(); });
function allup(){ if (down.size){ down.clear(); latched.clear(); report(); } }
// ---- on-screen keyboard, two pictures of the same key map: in the shape of a PC keyboard (each key
// shows the MEGA65 key it sends) or in the shape of the MEGA65's keyboard (each key shows, in blue,
// the PC key for it).  Held keys light up; keys can be clicked or touched; clicked modifiers latch
// until the next key.  Green: the graphic characters on the key fronts (left with MEGA, right with
// SHIFT), from the machine's own character set; digit keys: the colours with CTRL / MEGA.
const KM = __KEYMAP__, kbd = document.getElementById('kbd'), latched = new Set();
let keyEl = {}, idEl = [], kview = 'pc', capsOn = false, kfont = null;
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
  e.className = 'k' + (k.dead ? ' dead' : ''); e.append(k.legend);
  if (k.pc) { const x = document.createElement('span'); x.className = 'pc'; x.textContent = k.pc; e.appendChild(x); }
  if (k.sh) { const x = document.createElement('span'); x.className = 'sh'; x.textContent = k.sh; e.appendChild(x); }
  if (!k.dead) {
    e.addEventListener('pointerdown', ev => { ev.preventDefault(); kbdPress(k.id, e, ev); });
    const up = ev => { ev.preventDefault(); kbdRelease(k.id); };
    e.addEventListener('pointerup', up); e.addEventListener('pointercancel', up); e.addEventListener('pointerleave', up);
  }
  if (k.m65) (keyEl[k.m65] = keyEl[k.m65] || []).push(e);
  idEl.push([k, e]); row.appendChild(e);
}
function kbdBuild(){
  kbd.textContent = ''; keyEl = {}; idEl = [];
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
function kbdPress(id, el, ev){
  if (id == 'M65:CAPS' || id == 'CapsLock') { capsToggle(); return; }
  if (MODIDS.has(id) || id == 'M65:SHIFTLOCK') {             // latch: toggle
    if (down.has(id)) { down.delete(id); latched.delete(id); } else { down.add(id); if (id != 'M65:SHIFTLOCK') latched.add(id); }
    report(); return;
  }
  try { el.setPointerCapture(ev.pointerId); } catch (e) {}
  down.add(id); report();
}
function kbdRelease(id){
  if (MODIDS.has(id) || id == 'M65:SHIFTLOCK' || id == 'M65:CAPS' || id == 'CapsLock' || !down.has(id)) return;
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
function kbdView(v){ kview = v == 'mega65' ? 'mega65' : 'pc'; bkv.textContent = 'Layout: ' + (kview == 'pc' ? 'PC' : 'MEGA65'); try { localStorage.setItem('m65kview', kview); } catch (e) {} kbdBuild(); }
bkv.onclick = () => kbdView(kview == 'pc' ? 'mega65' : 'pc');
try { kbdView(localStorage.getItem('m65kview') || 'pc'); } catch (e) { kbdView('pc'); }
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
let lastseq = -1, stalled = 0;
function startStream(){ scr.src = '/stream?' + Date.now(); }
startStream();
setInterval(async () => {
  try {
    const s = await (await fetch('/state')).json();
    let t = s.paused > 0 ? 'picture paused for a test (' + Math.ceil(s.paused) + ' s)' :
            s.running ? 'live' : 'no picture' + (s.err ? ': ' + s.err : '');
    if (s.m65err) t += ' | ' + s.m65err;
    st.textContent = t;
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
            km = {"codes": CODES, "restore": RESTORE_CODE, "views": build_views(), "petscii": KEY_PETSCII}
            self.reply(200, PAGE.replace("__KEYMAP__", json.dumps(km)), "text/html; charset=utf-8")
        elif path == "/state":
            with cap.cv:
                st = {"running": cap.proc is not None, "seq": cap.seq, "viewers": cap.viewers,
                      "audio": self.au.proc is not None, "listeners": self.au.listeners,
                      "paused": max(0.0, cap.pause_until - time.time()), "err": cap.err,
                      "m65err": self.m65.last_err}
            self.reply(200, json.dumps(st))
        elif path == "/chargen":
            d = self.chargen.get()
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

    def frame(self, png):
        f = self.cap.fresh()
        if f is None:
            paused = max(0.0, self.cap.pause_until - time.time())
            self.reply(503, json.dumps({"error": "paused" if paused else "no picture", "paused": paused,
                                        "err": self.cap.err}))
            return
        if png:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "mjpeg", "-i", "pipe:0",
                                "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
                               input=f, capture_output=True)
            if r.returncode or not r.stdout:
                self.reply(500, json.dumps({"error": r.stderr.decode("latin-1")[-200:]}))
                return
            self.reply(200, r.stdout, "image/png")
        else:
            self.reply(200, f, "image/jpeg")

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
        raw = self.rfile.read(n) if 0 < n <= 65536 else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        if u.path == "/keys":
            down = [c for c in body.get("down", []) if isinstance(c, str)][:24]
            self.keys.update(str(body.get("sid")), int(body.get("seq", 0)), down)
            self.reply(200, "{}")
        elif u.path == "/cmd":
            c = body.get("cmd")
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


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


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
    a = ap.parse_args()
    host, port = a.bind.rsplit(":", 1)
    Handler.m65 = M65(a.m65)
    Handler.keys = Keys(Handler.m65)
    Handler.chargen = Chargen(a.m65)
    Handler.cap = Capture(a.video, a.size, a.fps, a.source, a.jpegq)
    Handler.au = Audio(a.audio, Handler.cap)
    srv = Server((host, int(port)), Handler)
    log("m65web on http://%s:%s/" % (host, port))
    signal.signal(signal.SIGTERM, lambda *x: sys.exit(0))      # run the clean-up below
    try:
        srv.serve_forever()
    finally:
        Handler.keys.release()
        Handler.cap.pause_until = time.time() + 1e9
        Handler.cap.stop()
        Handler.au.stop()


if __name__ == "__main__":
    main()
