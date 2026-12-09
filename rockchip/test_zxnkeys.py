#!/usr/bin/env python3
"""test_zxnkeys.py -- zxnkeys.py (keyboard, mouse, pad frames of the Next-compatible core), on the PC.

  python3 rockchip/test_zxnkeys.py <core src dir> [--control NAME]

<core src dir> = the official core's src/ (zxnext-k325t: third_party/zxnext/src): the default PS/2
keymap (input/keyboard/keymaps.vhd) is parsed and our table checked against it.  Checks:
  K1 make / break bytes: plain, E0-extended, Pause (make only), PrtScr, unknown keys
  K2 against the core's keymap: every letter / digit lands on its Spectrum matrix position, Shift =
     CAPS, Ctrl = SYMBOL, Enter, Space; F3 F4 F5 F6 F8 are the function keys 3 4 5 6 8; F1 F2 F7 have
     no entry (so SPECIAL reaches them as NMI + digit, emu_fnkeys: row A11 1..5 -> F1..F5, row A12
     0 9 8 7 6 -> F10 F9 F8 F7 F6) and SPECIAL's sequences hit the intended function
  K3 typing text: letters, capitals (CAPS), symbols (SYMBOL SHIFT), skipped characters
  K4 mouse groups: split of large moves, up > 0, wheel, frame lengths
  K5 pads: SNES word -> MD word for every bit, PADS payload layout
  K6 send_special: one KEYS frame (sub 02) per step
Controls (each must FAIL): wrong_entry (KEY_A sends 1B) -> K2; no_ext (extended keys without E0)
-> K1; mouse_sign (dy not negated) -> K4; pad_swap (SNES B -> MD C) -> K5."""
import os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import zxnkeys as Z

args = sys.argv[1:]
control = None
if "--control" in args:
    i = args.index("--control")
    control = args[i + 1]
    del args[i:i + 2]
SRC = args[0]

if control == "wrong_entry":
    Z.EVDEV_SET2 = {**Z.EVDEV_SET2, 30: 0x1B}
if control == "no_ext":
    Z.EVDEV_SET2 = {**Z.EVDEV_SET2, **Z.EVDEV_EXT}
    Z.EVDEV_EXT = {}
if control == "mouse_sign":
    _mg = Z.mouse_groups
    Z.mouse_groups = lambda x, y, w, b: _mg(x, -y, w, b)
if control == "pad_swap":
    Z.SNES_TO_MD = {**Z.SNES_TO_MD, 0: Z.MD_C, 8: Z.MD_B}

fails = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


# ---- the core's default keymap: 512 entries (256 plain, 256 extended), 9 bits each
txt = open(os.path.join(SRC, "input/keyboard/keymaps.vhd")).read()
body = txt[txt.index("signal ram_q"):txt.index(");", txt.index("signal ram_q"))]
body = "\n".join(l.split("--")[0] for l in body.splitlines())
ents = [int(v, 2) for v in re.findall(r'"([01]{9})"', body)]
assert len(ents) == 512, len(ents)


def entry(code, ext=False):
    return ents[(256 if ext else 0) + code]


def decode(bs):
    """(ext, code) of a single make code"""
    if bs[:1] == b"\xE0":
        return True, bs[1]
    return False, bs[0]


# K1
check(Z.key_bytes(30, True) == b"\x1C" and Z.key_bytes(30, False) == b"\xF0\x1C", "K1 A: 1C / F0 1C")
check(Z.key_bytes(103, True) == b"\xE0\x75" and Z.key_bytes(103, False) == b"\xE0\xF0\x75", "K1 Up: E0 75 / E0 F0 75")
check(Z.key_bytes(125, True) == b"\xE0\x1F", "K1 Left Win: E0 1F")
check(Z.key_bytes(119, True) == bytes.fromhex("E11477E1F014F077") and Z.key_bytes(119, False) == b"", "K1 Pause: make only")
check(Z.key_bytes(99, True) == bytes.fromhex("E012E07C") and Z.key_bytes(99, False) == bytes.fromhex("E0F07CE0F012"), "K1 PrtScr")
check(Z.key_bytes(240, True) == b"", "K1 unknown key: nothing")

# K2: the Spectrum matrix (row = address line A8..A15, col 0..4)
SPEC = {}
for r, keys in enumerate(["^zxcv", "asdfg", "qwert", "12345", "09876", "poiuy", "\nlkjh", " #mnb"]):
    for c, k in enumerate(keys):
        SPEC[k] = (r, c)
EV = {**{c: e for c, e in Z._LETTERS.items()}, **{d: e for d, e in Z._DIGITS.items()}, "\n": Z.KEY_ENTER, " ": Z.KEY_SPACE}
bad = []
for ch, ev in EV.items():
    ext, code = decode(Z.key_bytes(ev, True))
    e = entry(code, ext)
    if e >> 6 & 3 or ((e >> 3) & 7, e & 7) != SPEC[ch]:
        bad.append("%r ev %d -> %02x entry %s" % (ch, ev, code, format(e, "09b")))
check(not bad, "K2 letters, digits, Enter, Space on their matrix keys %s" % bad[:4])
e = entry(decode(Z.key_bytes(Z.KEY_LEFTSHIFT, True))[1])
check(e >> 6 & 3 == 1 and e & 7 == 7, "K2 Left Shift = CAPS SHIFT (%s)" % format(e, "09b"))
e = entry(decode(Z.key_bytes(Z.KEY_LEFTCTRL, True))[1])
check(e >> 6 & 3 == 2 and e & 7 == 7, "K2 Left Ctrl = SYMBOL SHIFT (%s)" % format(e, "09b"))
for ev, fk in ((Z.KEY_F3, 3), (Z.KEY_F4, 4), (Z.KEY_F5, 5), (Z.KEY_F6, 6), (Z.KEY_F8, 8)):
    e = entry(decode(Z.key_bytes(ev, True))[1])
    check(e >> 6 & 3 == 3 and (e & 7) + 1 == fk, "K2 evdev %d -> function key F%d (%s)" % (ev, fk, format(e, "09b")))
for ev, name in ((59, "F1"), (60, "F2"), (65, "F7")):
    e = entry(decode(Z.key_bytes(ev, True))[1])
    check(e == 0b000000111, "K2 %s has no default entry (%s): reached as NMI + digit" % (name, format(e, "09b")))


def nmi_fkey(seq):
    """function key that emu_fnkeys produces for [F9 make, key make, key break, F9 break]"""
    if len(seq) != 4 or decode(seq[0]) != (False, 0x01):
        return None
    ext, code = decode(seq[1])
    e = entry(code, ext)
    r, c = (e >> 3) & 7, e & 7
    if r == 3:
        return c + 1                         # S_MF_ROW_A11: fnkeys(5 downto 1) <= not cols(4 downto 0)
    if r == 4:
        return 10 - c                        # S_MF_ROW_A12: fnkeys(10 downto 6) <= cols 0..4
    return None


def tap_fkey(seq):
    ext, code = decode(seq[0])
    if (ext, code) in ((False, 0x01), (True, 0x1F)):
        return 9                             # ps2_keyb: multiface NMI button
    if (ext, code) in ((False, 0x09), (True, 0x27)):
        return 10                            # divMMC NMI button
    e = entry(code, ext)
    return (e & 7) + 1 if e >> 6 & 3 == 3 else None


want = {"nmi": 9, "drive": 10, "soft_reset": 4, "5060": 3, "turbo": 8, "expbus_on": 5, "expbus_off": 6}
for name, fk in want.items():
    seq = Z.SPECIAL[name]
    got = nmi_fkey(seq) if len(seq) == 4 else tap_fkey(seq)
    check(got == fk, "K2 SPECIAL %s -> F%s (want F%d)" % (name, got, fk))
check(Z.SPECIAL["kbd_reset"][0][:1] == b"\xE1", "K2 SPECIAL kbd_reset = Pause (E1: matrix reset)")

# K3 typing
p, sk = Z.text_keys('aB1"[')
check(p[0] == b"\x1C\xF0\x1C", "K3 a")
check(p[1] == b"\x12\x32\xF0\x32\xF0\x12", "K3 B with CAPS SHIFT: %s" % p[1].hex())
check(p[2] == b"\x16\xF0\x16", "K3 1")
check(p[3] == b"\x14\x4D\xF0\x4D\xF0\x14", "K3 \" = SYMBOL + P: %s" % p[3].hex())
check(sk == "[" and len(p) == 4, "K3 [ skipped")
st, sk = Z.text_strokes('B')
check(st == [(b"\x12\x32", b"\xF0\x32\xF0\x12")], "K3 text_strokes: B = (CAPS + B down, B + CAPS up) for a held press")
check("hard_reset" not in Z.SPECIAL and "scanlines" not in Z.SPECIAL,
      "K3 no SPECIAL for F1 / F2 / F7 (no PS/2 entry; the membrane NMI + digit is not on this board)")

# K4 mouse
g = Z.mouse_groups(300, -10, 1, 1)
grp = [g[i:i + 4] for i in range(0, len(g), 4)]
s8 = lambda v: v - 256 if v > 127 else v
check(len(grp) == 3 and sum(s8(x[1]) for x in grp) == 300, "K4 dx 300 split in 3 groups (%s)" % g.hex())
check(s8(grp[0][2]) == 10 and all(x[0] == 1 for x in grp), "K4 evdev up (rel_y -10) -> dy +10, buttons in every group")
check(grp[0][3] == 0x0F, "K4 wheel up (+1) -> dz -1 (low 4 bits F)")
check(Z.mouse_groups(0, 0, 0, 4) == b"\x04\x00\x00\x00", "K4 a button change alone is one group")
fr = Z.mouse_frames(Z.mouse_groups(100000, 0, 0, 0))
check(all(len(f) <= Z.MAX_FRAME and (len(f) - 1) % 4 == 0 and f[0] == 3 for f in fr) and len(fr) > 1, "K4 frames <= 2047 bytes, whole groups")

# K5 pads
check(Z.snes_to_md(1 << 0) == 1 << Z.MD_B, "K5 SNES B (bottom) -> MD B = fire 1")
check(sorted(Z.snes_to_md(1 << b) for b in range(12)) == [1 << b for b in range(12)], "K5 a one-to-one bit map")
check(Z.snes_to_md((1 << 4) | (1 << 7)) == (1 << Z.MD_U) | (1 << Z.MD_R), "K5 up + right")
pl = Z.pads_from_snes(1, [(1 << 0) | (1 << 3)])
check(pl == bytes([5, 1, 0x90, 0x00, 0, 0]), "K5 payload: sub, present, left lo/hi, right lo/hi (%s)" % pl.hex())
check(Z.pads_payload(3, 0xFFF, 0x800) == bytes([5, 3, 0xFF, 0x0F, 0x00, 0x08]), "K5 12-bit words")

# K6 sending a SPECIAL sequence: one KEYS frame per step
sent = []
Z.send_special(lambda f: sent.append(f) or True, "nmi", sleep=lambda t: None)
check([f.hex() for f in sent] == ["0201", "02f001"], "K6 nmi frames %s" % [f.hex() for f in sent])

print("%s (%d failed checks)" % ("TEST FAIL" if fails else "TEST PASS", len(fails)))
sys.exit(1 if fails else 0)
