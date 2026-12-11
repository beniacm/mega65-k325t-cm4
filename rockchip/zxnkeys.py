#!/usr/bin/env python3
"""zxnkeys.py -- input for the Next-compatible core (rk_bridge core id 6, next-k325t): keyboard,
mouse and joystick frames for m65d.  No I/O here: the frame payloads go out as CORE_PUT (0x90)
frames, as the X16's do (m65x16.X16.put: only while STATUS 61 > 0).

Keyboard (CORE_PUT sub 02): PS/2 set-2 scancode bytes with their E0 / F0 / E1 prefixes into the core's
own PS/2 keyboard decoder (third_party/zxnext/src/input/keyboard/ps2_keyb.vhd + keymaps.vhd of the
official core 3.02.04).  That decoder maps the PC keys to the machine's key matrix itself (the US layout
below); the firmware / the system may reprogram the map (nextregs 0x28-0x2B).

  PC key                  the core (default keymap of 3.02.04)
  Left / Right Shift      CAPS SHIFT                Left / Right Ctrl   SYMBOL SHIFT
  Left Alt                EXTEND                    Right Alt           GRAPH
  Backspace               DELETE                    Esc                 BREAK
  ` ~                     EDIT                      Caps Lock           CAPS LOCK
  Tab                     TRUE VIDEO                \\                   INV VIDEO
  arrows                  cursor keys               ; ' , . / - = [ ]   the symbols (SYM + key)

Special keys (verified in the VHDL: keymaps.vhd entries, ps2_keyb.vhd, emu_fnkeys.vhd, zxnext.vhd
hot keys; "NMI" = the multiface NMI button M1):
  PC key             set-2      effect
  F3                 04         50 / 60 Hz (hot key 3; nextreg 0x06 b5 can disable it)
  F4                 0C         soft reset (hot key 4)
  F5 / F6            03 / 0B    expansion bus on / off (hot keys 5 / 6)
  F8                 0A         cpu speed 3.5 / 7 / 14 / 28 MHz (hot key 8; nextreg 0x06 b7)
  F9, Left Win       01, E0 1F  NMI button: a tap (< 1 s, no other key) = multiface NMI
  F10, Right Win     09, E0 27  drive button = divMMC NMI (hot key 10, while divMMC is enabled)
  (none)                        F1 hard reset, F2 scandoubler, F7 scanlines: no entry in the default PS/2
                                keymap (keymaps.vhd 05, 06, 83 = "no action"); the membrane's "NMI +
                                digit" (emu_fnkeys) reads the membrane columns only, which this board
                                has not (tried on the board 2026-12-09: F9 + 1 and the NMI button + 1
                                do nothing).  m65d's `zxn hard_reset` reloads the JTAG core instead.
  Pause/Break        E1 ...     resets the PS/2 keyboard state (stuck keys); F12 (07) release too
  F1 / F2 / F7 / F11 / F12      nothing (default keymap)
INPUT ctrl (0x30) of this core: b1 = NMI button, b3 = drive button, b0 = power-on reset hold
(doc/bridge-zxn.md); SPECIAL below gives the key sequences.

Mouse (sub 03): groups of 4 bytes: buttons (b0 left, b1 right, b2 middle), dx, dy (two's complement,
PS/2 sense: up > 0), dz (low 4 bits, two's complement); one movement packet per group.
Joysticks (sub 05): present mask, then left, right: 2 bytes little endian each, bits 0..11 = right
left down up B C A START Y Z X MODE (1 = pressed; the core's MD pad order: B = fire 1 of Kempston)."""
import os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import m65x16
from m65x16 import EVDEV_SET2                # evdev -> PS/2 set-2 (non-extended keys)

ZXN_CORE_ID = 6
SUB_KEYS, SUB_MOUSE, SUB_PADS = 0x02, 0x03, 0x05
MAX_FRAME = 2047

# evdev -> PS/2 set-2 extended keys (E0 prefix)
EVDEV_EXT = {96: 0x5A, 97: 0x14, 98: 0x4A, 100: 0x11, 102: 0x6C, 103: 0x75, 104: 0x7D, 105: 0x6B,
             106: 0x74, 107: 0x69, 108: 0x72, 109: 0x7A, 110: 0x70, 111: 0x71, 125: 0x1F, 126: 0x27,
             127: 0x2F}
KEY_SYSRQ, KEY_PAUSE = 99, 119
PAUSE_MAKE = bytes([0xE1, 0x14, 0x77, 0xE1, 0xF0, 0x14, 0xF0, 0x77])   # no break code
PRTSC_MAKE = bytes([0xE0, 0x12, 0xE0, 0x7C])
PRTSC_BREAK = bytes([0xE0, 0xF0, 0x7C, 0xE0, 0xF0, 0x12])


def key_bytes(evcode, down):
    """set-2 bytes for an evdev key event; b"" for keys the PS/2 keyboard has not"""
    if evcode == KEY_PAUSE:
        return PAUSE_MAKE if down else b""
    if evcode == KEY_SYSRQ:
        return PRTSC_MAKE if down else PRTSC_BREAK
    if evcode in EVDEV_EXT:
        c = EVDEV_EXT[evcode]
        return bytes([0xE0, c]) if down else bytes([0xE0, 0xF0, c])
    c = EVDEV_SET2.get(evcode)
    if c is None:
        return b""
    return bytes([c]) if down else bytes([0xF0, c])


def keys_frames(data):
    """KEYS frame payloads (sub 02 + bytes) for a byte string, split at MAX_FRAME"""
    return [bytes([SUB_KEYS]) + data[i:i + MAX_FRAME - 1] for i in range(0, len(data), MAX_FRAME - 1)]


# evdev codes used by the sequences below
KEY_1, KEY_2, KEY_7, KEY_F3, KEY_F4, KEY_F5, KEY_F6, KEY_F8, KEY_F9, KEY_F10 = 2, 3, 8, 61, 62, 63, 64, 66, 67, 68
KEY_LEFTSHIFT, KEY_LEFTCTRL, KEY_ENTER, KEY_SPACE = 42, 29, 28, 57


def tap(ev):
    return [key_bytes(ev, True), key_bytes(ev, False)]


def with_nmi(ev):
    """F9 held + a key: the membrane's NMI + digit function keys (emu_fnkeys)"""
    return [key_bytes(KEY_F9, True), key_bytes(ev, True), key_bytes(ev, False), key_bytes(KEY_F9, False)]


# name -> list of byte strings; send one per KEYS frame with STEP_S between them (the core's
# membrane scan has to see a key down before the next one changes; the NMI button needs a release)
STEP_S = 0.05
SPECIAL = {
    "nmi": tap(KEY_F9),                  # multiface NMI (a short tap of the NMI button)
    "drive": tap(KEY_F10),               # divMMC NMI (drive button)
    "soft_reset": tap(KEY_F4),
    "5060": tap(KEY_F3),
    "turbo": tap(KEY_F8),
    "expbus_on": tap(KEY_F5),
    "expbus_off": tap(KEY_F6),
    "kbd_reset": [PAUSE_MAKE],
}

# ---- typing text: the machine's own keys (letters, digits, SYMBOL SHIFT symbols), not the PC's
# US punctuation (the core maps a PC key to ONE key of the machine; Shift + ' cannot give ")
_SYM = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "&": "6", "'": "7", "(": "8", ")": "9",
        "_": "0", "<": "r", ">": "t", ";": "o", '"': "p", "^": "h", "-": "j", "+": "k", "=": "l",
        ":": "z", "?": "c", "/": "v", "*": "b", ",": "n", ".": "m"}
_LETTERS = {c: 30 + i for i, c in enumerate("asdfghjkl")}
_LETTERS.update({c: 16 + i for i, c in enumerate("qwertyuiop")})
_LETTERS.update({c: 44 + i for i, c in enumerate("zxcvbnm")})
_DIGITS = {"1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11}


def text_strokes(text):
    """([(down bytes, up bytes)], skipped) per character: the modifier (if any) and the key pressed, then
    released.  The machine scans its keyboard once per frame: a press must stay down for at least one
    frame (send `down`, wait, send `up`), else the key is missed."""
    out, skipped = [], ""
    for ch in text:
        mod, ev = None, None
        if ch in "\r\n":
            ev = KEY_ENTER
        elif ch == " ":
            ev = KEY_SPACE
        elif ch in _DIGITS:
            ev = _DIGITS[ch]
        elif ch in _LETTERS:
            ev = _LETTERS[ch]
        elif ch.lower() in _LETTERS:
            mod, ev = KEY_LEFTSHIFT, _LETTERS[ch.lower()]
        elif ch in _SYM:
            k = _SYM[ch]
            mod, ev = KEY_LEFTCTRL, _DIGITS.get(k) or _LETTERS[k]
        if ev is None:
            skipped += ch
            continue
        down = (key_bytes(mod, True) if mod else b"") + key_bytes(ev, True)
        up = key_bytes(ev, False) + (key_bytes(mod, False) if mod else b"")
        out.append((down, up))
    return out, skipped


def text_keys(text):
    """(payloads, skipped): KEYS payload bytes per keystroke (modifier down, key down, key up,
    modifier up) for ASCII text on the machine's keyboard (text_strokes in one payload each: for tests
    and tools that pace the bytes themselves; m65d sends text_strokes with a hold)"""
    st, skipped = text_strokes(text)
    return [d + u for d, u in st], skipped


# ---- mouse
def _clip(v, lo, hi):
    return max(lo, min(hi, int(v)))


def mouse_groups(rel_x, rel_y, wheel, buttons):
    """MOUSE payload groups for an evdev movement (rel_y > 0 = down, wheel > 0 = away from the user)
    and the button state (b0 left, b1 right, b2 middle); moves beyond one group's range are split"""
    dx, dy, dz = int(rel_x), -int(rel_y), -int(wheel)
    out = bytearray()
    while True:
        gx, gy, gz = _clip(dx, -128, 127), _clip(dy, -128, 127), _clip(dz, -8, 7)
        out += bytes([buttons & 7, gx & 0xFF, gy & 0xFF, gz & 0x0F])
        dx, dy, dz = dx - gx, dy - gy, dz - gz
        if not (dx or dy or dz):
            return bytes(out)


def mouse_frames(groups):
    """MOUSE frame payloads (sub 03 + whole 4-byte groups) for a byte string of groups"""
    assert len(groups) % 4 == 0
    n = (MAX_FRAME - 1) // 4 * 4
    return [bytes([SUB_MOUSE]) + groups[i:i + n] for i in range(0, len(groups), n)]


# ---- joysticks
MD_R, MD_L, MD_D, MD_U, MD_B, MD_C, MD_A, MD_START, MD_Y, MD_Z, MD_X, MD_MODE = range(12)
# m65input's SNES word (bit 0 B, 1 Y, 2 Select, 3 Start, 4 Up, 5 Down, 6 Left, 7 Right, 8 A, 9 X,
# 10 L, 11 R) -> the core's MD order, by position: bottom face button (SNES B) = MD B = fire 1,
# right (SNES A) = C = fire 2, left (SNES Y) = A, top (SNES X) = Y, L = X, R = Z, Select = MODE
SNES_TO_MD = {0: MD_B, 1: MD_A, 2: MD_MODE, 3: MD_START, 4: MD_U, 5: MD_D, 6: MD_L, 7: MD_R,
              8: MD_C, 9: MD_Y, 10: MD_X, 11: MD_Z}


def snes_to_md(word):
    w = 0
    for s, m in SNES_TO_MD.items():
        if word >> s & 1:
            w |= 1 << m
    return w


def pads_payload(present, left, right):
    """PADS payload: present mask (b0 left, b1 right), then left and right MD words"""
    return bytes([SUB_PADS, present & 3, left & 0xFF, (left >> 8) & 0x0F, right & 0xFF, (right >> 8) & 0x0F])


def pads_from_snes(present, words):
    """m65input.x16_pads()'s (present mask, [SNES words]) -> PADS payload for the two ports"""
    w = list(words) + [0, 0]
    return pads_payload(present & 3, snes_to_md(w[0]), snes_to_md(w[1]))


# ---- sending (the X16's mailbox code: STATUS 61 = free slots is the same byte on this core)
def mailbox(br):
    """put(payload, timeout=1.0) -> bool for m65d's Bridge (an object with .spi.xfer2)"""
    return m65x16.X16(br, "").put


def send_special(put, name, sleep=time.sleep):
    """one SPECIAL sequence, a KEYS frame per step, STEP_S apart; False if a frame was not taken"""
    ok = True
    for step in SPECIAL[name]:
        for f in keys_frames(step):
            ok = put(f) and ok
        sleep(STEP_S)
    return ok
