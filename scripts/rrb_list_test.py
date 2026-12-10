#!/usr/bin/env python3
"""rrb_list_test.py -- RRB list mode (XCTL bit 5, docs/rrb_list_mode.md) against plain GOTOX.

Draws 25 16-bit character rows (each its own copy, LINESTEP 256 -- a badline per row, as in
real use; LINESTEP 0 only refetches the row buffer by accident) twice:
  A) list mode: 40 background glyphs, LIST token, 3 list entries -> one 2-glyph object at
     (absolute X 50), (X 150, Y offset 3 down), (REL +100 -> X 250, FLIPX)
  B) reference: the same row written out with ordinary GOTOX tokens and the object's tokens
  C) list mode v2 (XCTL bit 6): the plain background rows, the same three objects from the
     global object table (X 50; REL +100; X 250 FLIPX; Y 0, 25 rows high, stride 0)
and compares the HDMI captures pixel by pixel (expected: identical).  Also: B with the bit off
must equal B with the bit on (list mode changes nothing in rows without a LIST token).
  D) v2, two-row full-colour objects at Y = 8k + 3 (height 2, stride = the object's row size)
     against per-row plain GOTOX rows: row k the top part (Y offset 3 down, mask $F8), row k+1
     the bottom part (5 up, mask $07) and the object's second row's top part, row k+2 its bottom
  E) v2 on a short row (20 background glyphs, then $FFFF; CHRCOUNT 40) against the plain short
     row with the objects (X 20; REL +40; X 100 FLIPX, all inside the glyphs' extent) written
     out before its $FFFF; rows are packed at their own length (a $FFFF row advances the next
     row by its length).  E2: the same with LINESTEP 256 (only the short-row advance places the
     rows): reference and v2 must still match E
  F) a VIC-II sprite (0: X 100, Y 10, solid 24x21) above the first text row, top border opened
     (TBDRPOS 0), captured with XCTL bit 6 off and on (255 objects, copied every frame at the
     top of the frame): the sprite's rows must be identical
  G) V400 (50 rows, one line per glyph row), fast RRB, 80 background glyphs: v2 two-row objects
     (case D's) at X 0, 10, 600 at Y = 8k + 3 (alone, and three in one row) against plain GOTOX
     rows painted with XCTL bit 5 on (the list mode lead makes them complete); G2: 15 one-glyph
     two-row objects, 30 parts in one row.  The late-pixel counter (23) must stay 0 with the
     lead; without it the plain reference is late on its badlines (printed, expected > 0).
  H) three full-colour layers per row with the fast token path (XCTL bit 7, with 4 and 5):
     H1 3 x 81 glyphs on DBLRR's schedule (the old path completes there), bit 7 off == on, and
     V200 one line per painting with bit 7 (counters); H2 V400 3 x 41 glyphs, bit 7 off == on; H3 V200 and V400 3 x 81 glyphs
     + 12 v2 object parts in one row == the parts as plain tokens; counter 25 < 2590, 23 == 0.
  J) 64 one-glyph v2 objects on one row of 48 tokens (bit 7): timing in V400 (counter 25 <
     2590 for the pile's badline, prints 26 and 10; sparse rows: no pixel compare), and pixels
     over an opaque base on DBLRR's schedule: v2 == plain parts
  L) bullet hell on DBLRR's schedule with bits 3/4/7: 231 v2 objects on one row == plain parts;
     255 objects (2 KB list row): counter 25 < 5180
  M) list mode v3 (32-byte entries, 1023 objects, buckets): M1 1023 one-glyph objects spread
     over the screen == plain parts (DBLRR's schedule, bits 3/4/7) and their collisions
     (groups / collides-with masks, circles) via $FFD7200-8C against the model; M2 multi-row
     objects (heights 1..4, objects spanning rows) == plain parts; M3 the pair budget
     ($FFD7288: truncated, status bit 2); M4 designed circles; level 3
  K2) XCTL bit 3 on rows that paint nothing (GOTOX tokens only) after dense rows == over an
     opaque base of spaces; with the lead + bit 7, v2 (empty table) + bit 7, and 4 px (level 4)
  N) level 4, XCTL2 $FFD71F1 bit 0 (4 px painting, step 7): the register; cases H, J, L, M run
     with XCTL2 0 and 1 -- every 4 px capture == its 2 px capture; 255 objects on one row in ONE
     line per painting (V400, no DBLRR): counter 25 < 2590, 23 == 0.  Skipped below level 4.
  K) XCTL bit 3: sparse rows after dense rows show no stale pixels (== the same rows over an
     opaque base of spaces), also with the lead and the fast token path
  I) list mode v2 collisions: objects placed to collide / not collide (groups, mask 0, group 0,
     ...; I2: collides-with masks (+15): bullets that never pair with each other, a player
     negative Y, REL, width, height, touching edges); the table $FFD71A0-BF, the partners
     ($FFD71C1/C2), the count ($FFD71C3) and $FFD71C0 against a model; IRQ pending with the
     enable set (the IRQ itself is tested from BASIC)
  G3) the same as G with DBLRR ($D051 = $C0) on its schedule: V400 timing with 25 rows (paints
     every other line, each painting shown on two lines), the two-line list mode lead.
     Restores $D031/$D07B/$D05B/$D054/$D051 and XCTL.
Stops the CPU (monitor t1) while it runs, so BASIC 65 cannot touch the VIC-IV; leaves the
VIC-IV changed (reset afterwards).

    scripts/rrb_list_test.py [--keep] [--bit7]
      --keep: leave picture A on screen
      --no-n: skip case N (it repeats H, J, L and M twice)
      --bit7: run every case with XCTL bits 4 + 7 (fast RRB + fast token path) kept on; the cases
              keep the other XCTL bits they do not set (H switches bit 7 off itself where it
              compares with the old path).  Expected: the same PASS.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rasterdma_test import peek, poke, mon                  # monitor helpers

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XCTL, SCR, COLOFS = 0xFFD71F0, 0x40000, 0x4000            # row: screen $40000, colour offset $4000
OBJ, OBJCOL = 0x48000, 0x6000                             # object data (clear of the 25 rows)
TAB = 0x58000                                             # v3 object table (32 KB: 1023 x 32)
OBJD, OBJDCOL = 0x48100, 0x6100                           # D: two-row object (rows 6 bytes apart)
FCM_G = 0x1400                                            # D: full-colour glyphs (data at $50000)
SPR_PTRS, SPR_DATA, SPR_Y = 0x1FF8, 0x1F00, 10            # F: sprite pointers / data (bank 0)
COLRAM = 0xFF80000
BG = 40
NOISE = 20                                                # px
ROWS, STEP = 25, 256                                      # rows, bytes per row (screen and colour)


REC = None                                                # case N: captures recorded here


def capture():
    out = subprocess.run([os.path.join(ROOT, "scripts/capture.sh"), "-n", "4"], capture_output=True,
                         text=True).stdout
    path = [l.split("file:")[1].strip() for l in out.splitlines() if "file:" in l][-1]
    from PIL import Image
    img = Image.open(path).convert("RGB")
    if REC is not None:
        REC.append((path, img))
    return path, img


def load(addr, data):
    """binary load through the serial monitor ('l', as m65run does: ~190 KB/s)"""
    import socket
    import time
    s = socket.create_connection((os.environ.get("M65_HOST") or sys.exit("set M65_HOST=<module> (the Linux module's address)"), 4510), timeout=5)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    data = bytes(data)
    for o in range(0, len(data), 4096):
        chunk = data[o:o + 4096]
        a = addr + o
        s.settimeout(0.05)
        try:
            while s.recv(65536):
                pass
        except socket.timeout:
            pass
        s.settimeout(3)
        s.sendall(("l%x %x" % (a, (a + len(chunk)) & 0xFFFF)).encode() + b"\r" + chunk)
        out, t0 = b"", time.time()
        while not out.rstrip(b"\r\n ").endswith(b"\n.") and time.time() - t0 < 5:
            try:
                out += s.recv(65536)
            except socket.timeout:
                break
    s.close()


def w(v):
    return [v & 0xFF, v >> 8 & 0xFF]


def gotox(x, yoff=0, neg=0):
    """GOTOX screen word: X 9..0, sign 12, Y offset 15..13"""
    return w(x | neg << 12 | yoff << 13)


# the object: two glyphs (screen codes 1 'A' red, 2 'B' yellow) and end-of-list
OBJ_S = w(1) + w(2) + w(0xFFFF)
OBJ_C = [0x00, 2, 0x00, 7, 0, 0]


def entry(word0, mask=0xFF, flipx=0, flipy=0, transp=0, behind=0):
    w1 = mask | (OBJ >> 16 & 0xF) << 8 | flipx << 12 | flipy << 13 | transp << 14 | behind << 15
    return w(word0) + w(w1) + w(OBJ & 0xFFFF) + w(OBJCOL)


def background(n=BG):
    s, c = [], []
    for i in range(n):
        s += w(160)                       # reverse space = solid block
        c += [0x00, 6 if i % 2 else 14]   # blue / light blue stripes
    return s, c


def setup(scr, col, chars, step=STEP, linestep=None, rows=ROWS, colofs=COLOFS, v400=False):
    """scr/col: one row (every row its own copy) or a list of rows rows; rows step bytes apart.
    v400: 2 x 25 rows of one line per glyph row ($D031 bit 3, $D07B, $D05B 0), else V200"""
    rows_s = scr if isinstance(scr[0], list) else [scr] * rows
    rows_c = col if isinstance(col[0], list) else [col] * rows
    s, c = [], []
    for rs, rc in zip(rows_s, rows_c):
        assert len(rs) <= step and len(rc) <= step and (step - len(rs)) % 2 == 0
        s += rs + [0x20, 0] * ((step - len(rs)) // 2)
        c += rc + [0] * (step - len(rc))
    load(SCR, s)
    load(COLRAM + colofs, c)
    linestep = step if linestep is None else linestep
    poke(0xFFD305D, [peek(0xFFD305D)[0] & 0x7F])              # HOTREG off: BASIC's VIC-II writes
                                                              # would recompute LINESTEP etc.
    if v400:                                                  # as the B65 V400 demo does it
        poke(0xFFD3031, [peek(0xFFD3031)[0] | 8])
        poke(0xFFD307B, [rows - 1])
        poke(0xFFD305B, [0])
    else:
        poke(0xFFD3031, [peek(0xFFD3031)[0] & ~8])            # V200, 25 rows of 8 lines x 2: the
        poke(0xFFD307B, [rows - 1])                           # V400 demos leave the VIC-IV in V400
        poke(0xFFD305B, [1])                                  # (HOTREG is off: set the three)
    poke(0xFFD3054, [peek(0xFFD3054)[0] | 1])                 # CHR16
    poke(0xFFD3058, [linestep & 0xFF, linestep >> 8])         # LINESTEP
    poke(0xFFD305E, [chars & 0xFF])
    d063 = peek(0xFFD3063)[0]
    poke(0xFFD3060, [SCR & 0xFF, SCR >> 8 & 0xFF, SCR >> 16 & 0xFF,
                     (d063 & 0xC0) | ((chars >> 8) & 3) << 4 | (SCR >> 24 & 0x0F)])
    poke(0xFFD3064, [colofs & 0xFF, colofs >> 8])


def xctl(bit5, bit6=0):
    x = peek(XCTL)[0] & ~0x60
    poke(XCTL, [x | bit5 << 5 | bit6 << 6])


SOFT = [0xA5, 0x5A] * 8                                   # bytes 16..31 (software block): noise


def v2obj(x, rel=0, y=0, h=ROWS, flipx=0, mask=0xFF, obj=OBJ, objcol=OBJCOL, stride=0, grp=0,
          width=0, yrel=0, wth=0, circ=0):
    """32-byte list mode v3 entry (docs/rrb_list_mode.md "v3 table"); grp: collision group mask
    (+7), width: collision box width in pixels (+14, 0 = 8), wth: collides-with mask (+15, 0 =
    grp), circ: +5 bit 7 (circle); bytes 16..31 belong to software (noise here: never read)"""
    return w(x | rel << 10) + w((y & 0x3FF) | yrel << 10) \
        + [mask, (h & 0x3F) | circ << 7, (obj >> 16 & 0xF) | flipx << 4, grp] \
        + w(obj & 0xFFFF) + w(objcol) + w(stride) + [width, wth] + SOFT


def v2table(tab):
    """object table at TAB, count (10 bits: $FFD71FB, then $FFD728B), HOLD off (XCTL bit 6 must
    be off while the registers change)"""
    n = len(tab) // 32
    load(TAB, tab)
    poke(0xFFD71F8, [TAB & 0xFF, TAB >> 8 & 0xFF, TAB >> 16 & 0xF, n & 0xFF])
    poke(0xFFD728B, [n >> 8])
    poke(0xFFD71FC, [0])


def parts(r, objs, rows_s, rows_c):
    """plain GOTOX tokens of the v2 objects (x, y, height) covering character row r: per object
    the top part of object row r - y//8 (Y offset y%8 down, mask $FF << y%8), then the bottom
    part of the object row above (8 - y%8 up, the complementary mask) -- the VIC-IV's order"""
    s, c = [], []
    for x, y, h in objs:
        k, o = r - y // 8, y % 8
        for row, yoff, neg, mask in ((k, o, 1, 0xFF << o & 0xFF), (k - 1, (8 - o) % 8, 0, (1 << o) - 1)):
            if 0 <= row < h and mask and (row == k or o):
                s += gotox(x, yoff, neg) + rows_s[row][:-2]
                c += [0x10 | (8 if mask != 0xFF else 0), mask] + rows_c[row][:-2]
    return s, c


def main():
    mon("t1", 0.3)          # stop the CPU: BASIC 65's interrupt and editor write VIC registers
    x_orig = peek(XCTL)[0]
    try:
        if "--bit7" in sys.argv:            # every case with fast RRB + the fast token path
            poke(XCTL, [x_orig | 0x90])
        run()
    finally:
        if "--keep" not in sys.argv:
            xctl(0)
            poke(XCTL, [x_orig])
        mon("t0", 0.3)


def run():
    poke(OBJ, OBJ_S)
    poke(COLRAM + OBJCOL, OBJ_C)
    bs, bc = background()

    # B) reference: plain GOTOX tokens
    # A raster line ends visibly where its LAST glyph was painted (VIC-IV RRB rule).  List rows
    # keep the extent of their ordinary part; the plain reference gets the same by repainting
    # its last background glyph after the objects.
    ref_s = bs + gotox(50) + OBJ_S[:4] + gotox(150, 3, 1) + OBJ_S[:4] + gotox(250) + OBJ_S[:4] \
        + gotox(8 * (BG - 1)) + bs[-2:]
    ref_c = bc + [0x10, 0xFF] + OBJ_C[:4] + [0x10, 0xFF] + OBJ_C[:4] + [0x10, 0xFF] \
        + [0x40, 2, 0x40, 7] + [0x10, 0xFF] + bc[-2:]         # FLIPX: colour byte 0 bit 6
    xctl(0)
    setup(bs, bc, BG)                                         # same start state for every picture
    setup(ref_s, ref_c, len(ref_s) // 2)
    p_off, img_off = capture()
    xctl(1)
    p_ref, img_ref = capture()

    # A) list mode: LIST token after the background, then the entries (read from chip RAM)
    lst_s = bs + w(0xFFFC) + entry(50) + entry(150 | 1 << 12 | 3 << 13) \
        + entry(100 | 1 << 10, flipx=1) + w(0xFFFF)
    lst_c = bc + [0, 0]
    setup(bs, bc, BG)
    setup(lst_s, lst_c + [0] * (len(lst_s) - len(lst_c)), BG + 1)   # CHRCOUNT up to LIST
    p_lst, img_lst = capture()

    # C) list mode v2: plain rows, objects from the global table (copied by the VIC-IV per frame)
    tab = v2obj(50) + v2obj(100, rel=1) + v2obj(250, flipx=1)
    xctl(0)
    poke(TAB, tab)
    poke(0xFFD71F8, [TAB & 0xFF, TAB >> 8 & 0xFF, TAB >> 16 & 0xF, 3])
    poke(0xFFD71FC, [0])
    setup(bs, bc, BG)
    xctl(0, 1)
    p_v2, img_v2 = capture()

    from PIL import ImageChops

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    n1, e1 = diff(img_off, img_ref)
    n2, e2 = diff(img_lst, img_ref)
    n3, e3 = diff(img_v2, img_ref)
    print("reference, bit 5 off vs on: %d px differ %s" % (n1, e1))
    print("list mode vs reference:     %d px differ %s" % (n2, e2))
    print("list mode v2 vs reference:  %d px differ %s" % (n3, e3))
    print("captures: off %s, ref %s, list %s, v2 %s"
          % tuple(os.path.basename(p) for p in (p_off, p_ref, p_lst, p_v2)))

    # D) v2 two-row objects at Y = 8k + 3 (full colour: the Y offsets matter) against plain rows
    d054 = peek(0xFFD3054)[0]
    for g in range(4):                                        # glyph g: every pixel row its colour
        poke(FCM_G * 64 + 64 * g, [1 + (3 * g + y) % 15 for y in range(8) for _ in range(8)])
    d_s = [w(FCM_G) + w(FCM_G + 1) + w(0xFFFF), w(FCM_G + 2) + w(FCM_G + 3) + w(0xFFFF)]
    d_c = [[0, 1, 0, 1, 0, 0]] * 2
    poke(OBJD, d_s[0] + d_s[1])                               # object row 1 = row 0 + 6 bytes
    poke(COLRAM + OBJDCOL, d_c[0] + d_c[1])
    d_objs = [(50, 8 * 2 + 3, 2), (150, 8 * 3 + 3, 2), (250, 8 * 12 + 3, 2)]   # rows 2-4, 3-5, 12-14
    ref_rows, ref_cols = [], []
    for r in range(ROWS):
        ps, pc = parts(r, d_objs, d_s, d_c)
        ref_rows.append(bs + ps)
        ref_cols.append(bc + pc)
    n_tok = max(len(x) for x in ref_rows) // 2
    for rs, rc in zip(ref_rows, ref_cols):                    # same CHRCOUNT for every row: pad
        while len(rs) // 2 < n_tok:                           # with GOTOX (paints nothing), then
            rs += gotox(8 * (BG - 1))                         # repaint the last background glyph
            rc += [0x10, 0xFF]                                # (the line's visible end, as in B)
        rs += gotox(8 * (BG - 1)) + bs[-2:]
        rc += [0x10, 0xFF] + bc[-2:]
    xctl(0)
    v2table(b"".join(bytes(v2obj(x, y=y, h=h, obj=OBJD, objcol=OBJDCOL, stride=6))
                     for x, y, h in d_objs))
    poke(0xFFD3054, [d054 | 4])                               # FCLRHI: glyphs > $FF full colour
    setup(ref_rows, ref_cols, n_tok + 2)
    p_dref, img_dref = capture()
    setup(bs, bc, BG)
    xctl(0, 1)
    p_dv2, img_dv2 = capture()
    xctl(0)
    poke(0xFFD3054, [d054])
    n4, e4 = diff(img_dv2, img_dref)
    print("D two-row objects vs rows:  %d px differ %s  (ref %s, v2 %s)"
          % (n4, e4, os.path.basename(p_dref), os.path.basename(p_dv2)))

    # E) v2 on a short row: the objects replace the row's $FFFF (rows packed at their length)
    # The objects stay inside the 20 glyphs' extent (X < 160): pixels no glyph paints are stale
    # raster buffer content, undefined in both pictures.  The reference repaints the last
    # background glyph after the objects so its line ends where the v2 row's does (B's trick).
    e_s, e_c = bs[:40] + w(0xFFFF), bc[:40] + [0, 0]
    eref_s = bs[:40] + gotox(20) + OBJ_S[:4] + gotox(60) + OBJ_S[:4] + gotox(100) + OBJ_S[:4] \
        + gotox(8 * 19) + bs[38:40] + w(0xFFFF)
    eref_c = bc[:40] + [0x10, 0xFF] + OBJ_C[:4] + [0x10, 0xFF] + OBJ_C[:4] + [0x10, 0xFF] \
        + [0x40, 2, 0x40, 7] + [0x10, 0xFF] + bc[38:40] + [0, 0]
    v2table(v2obj(20) + v2obj(40, rel=1) + v2obj(100, flipx=1))
    shots = {}
    for name, rs, rc, bit6, ls in (("ref", eref_s, eref_c, 0, None), ("v2", e_s, e_c, 1, None),
                                   ("ref256", eref_s, eref_c, 0, 256), ("v2_256", e_s, e_c, 1, 256)):
        xctl(0)
        setup(rs, rc, BG, step=len(rs), linestep=ls)
        xctl(0, bit6)
        shots[name] = capture()
    xctl(0)
    n5, e5 = diff(shots["v2"][1], shots["ref"][1])
    n6, e6 = diff(shots["ref256"][1], shots["ref"][1])
    n7, e7 = diff(shots["v2_256"][1], shots["ref"][1])
    print("E short row, v2 vs ref:     %d px differ %s  (%s)"
          % (n5, e5, " ".join(os.path.basename(p) for p, _ in shots.values())))
    print("E2 LINESTEP 256: ref %d px %s, v2 %d px %s differ (short-row advance)" % (n6, e6, n7, e7))

    # F) a sprite above the first text row while the v2 copy (255 objects) runs at the frame top
    regs = {a: peek(a)[0] for a in (0xFFD3000, 0xFFD3001, 0xFFD3010, 0xFFD3015, 0xFFD3017,
                                    0xFFD301C, 0xFFD301D, 0xFFD3027, 0xFFD3048, 0xFFD3049,
                                    0xFFD3055, 0xFFD3057, 0xFFD305F, 0xFFD306B, 0xFFD306C,
                                    0xFFD306D, 0xFFD306E)}
    keep = [peek(SPR_DATA + o, 16) for o in range(0, 64, 16)] + [peek(SPR_PTRS, 1)]
    try:
        xctl(0)
        setup(bs, bc, BG)
        v2table(b"".join(bytes(v2obj(2 * k, y=8 * 20, h=1)) for k in range(255)))
        poke(SPR_DATA, [0xFF] * 63 + [0])                     # solid 24 x 21
        poke(SPR_PTRS, [SPR_DATA // 64])
        poke(0xFFD306C, [SPR_PTRS & 0xFF, SPR_PTRS >> 8 & 0xFF, 0])   # 8-bit pointers, bank 0
        for a, m in ((0xFFD3010, 0xFE), (0xFFD3017, 0xFE), (0xFFD301C, 0xFE), (0xFFD301D, 0xFE),
                     (0xFFD3055, 0xFE), (0xFFD3057, 0xFE), (0xFFD305F, 0xFE), (0xFFD306B, 0xFE)):
            poke(a, [regs[a] & m])                            # sprite 0: plain VIC-II sprite
        poke(0xFFD3000, [100, SPR_Y])
        poke(0xFFD3027, [1])
        poke(0xFFD3048, [0, regs[0xFFD3049] & 0xF0])          # TBDRPOS 0: open the top border
        p_fns, img_fns = capture()                            # no sprite yet
        poke(0xFFD3015, [regs[0xFFD3015] | 1])
        p_foff, img_foff = capture()
        xctl(0, 1)
        p_fon, img_fon = capture()
    finally:
        xctl(0)
        for a, v in regs.items():
            poke(a, [v])
        for o, b in enumerate(keep[:4]):
            poke(SPR_DATA + 16 * o, list(b))
        poke(SPR_PTRS, list(keep[4]))
    dd = ImageChops.difference(img_foff, img_fns)
    rows = sorted({i // dd.size[0] for i, p in enumerate(dd.getdata()) if max(p) > 40})
    if rows:
        box = (0, rows[0], img_foff.size[0], rows[-1] + 1)
        n8, e8 = diff(img_fon.crop(box), img_foff.crop(box))
        print("F sprite rows %d-%d, bit 6 off vs on: %d px differ %s  (%s %s %s)"
              % (rows[0], rows[-1], n8, e8, os.path.basename(p_fns), os.path.basename(p_foff),
                 os.path.basename(p_fon)))
    else:
        n8 = NOISE + 1
        print("F sprite not visible (no difference with / without it): %s %s"
              % (os.path.basename(p_fns), os.path.basename(p_foff)))

    # G) V400 + fast RRB: objects at the left edge on the badlines (first raster line budget)
    ok_g = case_g(d_s, d_c)
    # H) three full-colour layers per row with the fast token path (XCTL bit 7)
    ok_h = case_h(d_s, d_c)
    # I) list mode v2 collisions ($FFD71A0-C3)
    ok_i = case_i()
    # J) a pile of 64 objects on one row (expansion time)
    ok_j = case_j()
    # K) XCTL bit 3: unpainted raster buffer pixels show as background
    ok_k = case_k()
    # K2) XCTL bit 3 on rows that paint nothing (lead, v2, 4 px)
    ok_k2 = case_k2()
    # L) bullet hell: 231 / 255 objects on one row (2 KB list rows, expansion overlapping painting)
    ok_l = case_l()
    # M) list mode v3: 1023 objects, buckets, collisions page, budget, circles
    ok_m = case_m()
    # N) level 4: XCTL2 bit 0 (4 px painting) == 2 px pictures (H, J, L, M), 255 in one line
    ok_n = case_n(d_s, d_c) if "--no-n" not in sys.argv else True

    # a handful of pixels differ between any two captures of the same picture (capture noise)
    print("RRB_LIST_TEST_%s" % ("PASS" if max(n1, n2, n3, n4, n5, n6, n7, n8) <= NOISE and ok_g
                                and ok_h and ok_i and ok_j and ok_k and ok_k2 and ok_l and ok_m and ok_n
                                else "FAIL"))


FCM_H = 0x1410                                            # H: full-colour layer glyphs ($50400)


def case_h(d_s, d_c):
    """H: rows of three full-colour layers (GOTOX 0 opaque, GOTOX 3 and 5 transparent; FLIPX /
    FLIPY mixed in; glyph pixels 1..15, or 0 = transparent) with the fast token path (XCTL bit
    7, with bits 4 and 5: fast RRB, the list mode lead):
      H1 3 x 81 glyphs on DBLRR's schedule (V400 timing, 25 rows, $D051 = $C0: two lines per
         painting, so the old path completes): bit 7 off == on; and V200 (one line per
         painting) with bit 7: counters only;
      H2 V400 (50 rows), 3 x 41 glyphs: bit 7 off == on (the old path completes in one line);
      H3 V200 and V400, 3 x 81 glyphs + 6 two-row v2 objects at Y = 8*10 + 3 (12 parts in row
         11), bits 6 + 7  ==  the parts as plain GOTOX tokens, bits 5 + 7;
    and for every bit 7 picture counter 23 (late) == 0 and 25 (longest painting) < 2590."""
    from PIL import ImageChops
    regs = {a: peek(a)[0] for a in (0xFFD3031, 0xFFD307B, 0xFFD305B, 0xFFD3054, 0xFFD3051)}
    x0 = peek(XCTL)[0]
    for g in range(4):                                        # glyph g: pixel (x, y)
        poke(FCM_H * 64 + 64 * g, [0 if (x + y + g) % 5 == 0 else 1 + (3 * g + y + 5 * x) % 15
                                   for y in range(8) for x in range(8)])
    objcol = 0x7E00
    poke(COLRAM + objcol, d_c[0] + d_c[1])

    def rows3(n_glyphs, nrows):
        """three layers per row (screen, colour lists per row)"""
        rs, rc = [], []
        for r in range(nrows):
            s_, c_ = [], []
            for ly in range(3):
                s_ += gotox((0, 3, 5)[ly])
                c_ += [0x10 if ly == 0 else 0x90, 0xFF]
                for i in range(n_glyphs):
                    s_ += w(FCM_H + (i + r + ly) % 4)
                    c_ += [(0x40 if (i + r) % 5 == 1 else 0) | (0x80 if (i + r) % 7 == 2 else 0),
                           1 + (ly * 5 + r + i) % 15]
            rs.append(s_)
            rc.append(c_)
        return rs, rc

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    def shot(rs, rc, chars, bits, nrows, v400, d051=0x80):
        poke(XCTL, [x0 & ~0xE0 | 0x10])                       # list mode / bit 7 off while set up
        poke(0xFFD3051, [d051])
        setup(rs, rc, chars, step=640, rows=nrows, colofs=0, v400=v400)
        poke(XCTL, [x0 & ~0xE0 | 0x10 | bits])
        return late_capture()

    def counters_ok(name, c):
        good = c[23] == 0 and c[25] < 2590
        print("  %s: late %d (must be 0), longest painting %d cycles (must be < 2590)%s"
              % (name, c[23], c[25], "" if good else "  <-- FAIL"))
        return good

    ok = True
    try:
        poke(0xFFD3054, [regs[0xFFD3054] | 4])                # FCLRHI: glyphs > $FF full colour
        # H1: on DBLRR's schedule both paths complete (the old one needs ~4400 cycles per
        # painting); V200 with one line per painting only with bit 7 (its picture shows each
        # glyph row one raster line earlier than DBLRR's, so it is checked by the counters)
        rs, rc = rows3(81, 25)
        p_db0 = shot(rs, rc, 246, 0x20, 25, True, 0xC0)       # old path, DBLRR schedule
        p_db1 = shot(rs, rc, 246, 0xA0, 25, True, 0xC0)       # fast token path, same
        n, e = diff(p_db0[1], p_db1[1])
        print("H1 3 x 81 full-colour glyphs on the DBLRR schedule, bit 7 off vs on: %d px differ "
              "%s; old path longest painting %d, bit 7 %d (< 5180)  (%s %s)"
              % (n, e, p_db0[2][25], p_db1[2][25], os.path.basename(p_db0[0]),
                 os.path.basename(p_db1[0])))
        ok = ok and n <= NOISE and p_db1[2][25] < 5180 and p_db1[2][23] == 0
        p_on = shot(rs, rc, 246, 0xA0, 25, False)             # V200, one line per painting
        ok = counters_ok("H1 V200 bit 7, one line per painting", p_on[2]) and ok
        # H2
        rs2, rc2 = rows3(41, 50)
        p_off = shot(rs2, rc2, 126, 0x20, 50, True)
        p_on2 = shot(rs2, rc2, 126, 0xA0, 50, True)
        n, e = diff(p_off[1], p_on2[1])
        print("H2 V400 3 x 41 full-colour glyphs, bit 7 off vs on: %d px differ %s; old path "
              "longest painting %d" % (n, e, p_off[2][25]))
        ok = counters_ok("H2 bit 7", p_on2[2]) and ok and n <= NOISE
        # H3
        objs = [(40 + 100 * k, 83, 2) for k in range(6)]
        for v400, nrows in ((False, 25), (True, 50)):
            name = "H3 V400" if v400 else "H3 V200"
            rs, rc = rows3(81, nrows)
            ps_rows, pc_rows = [], []
            for r in range(nrows):
                ps, pc = parts(r, objs, d_s, d_c)
                # the line's visible end stays the last layer's (repaint its last glyph after
                # the parts, as in D)
                ps_rows.append(rs[r] + ps + gotox(5 + 8 * 80) + rs[r][-2:])
                pc_rows.append(rc[r] + pc + [0x90, 0xFF] + rc[r][-2:])
            n_tok = max(len(x) for x in ps_rows) // 2
            for a_, b_ in zip(ps_rows, pc_rows):                # same CHRCOUNT: pad in front of
                while len(a_) // 2 < n_tok:                     # the repaint with GOTOX tokens
                    a_[-4:-4] = gotox(8 * 79)
                    b_[-4:-4] = [0x10, 0xFF]
            p_ref = shot(ps_rows, pc_rows, n_tok, 0xA0, nrows, v400)
            poke(XCTL, [x0 & ~0xE0 | 0x10])
            v2table(b"".join(bytes(v2obj(x, y=y, h=h, obj=OBJD, objcol=objcol, stride=6))
                             for x, y, h in objs))
            p_v2 = shot(rs, rc, 246, 0xC0, nrows, v400)
            n, e = diff(p_v2[1], p_ref[1])
            print("%s 3 x 81 glyphs + 12 v2 object parts vs plain parts (bit 7): %d px differ %s"
                  % (name, n, e))
            ok = counters_ok(name + " v2", p_v2[2]) and counters_ok(name + " ref", p_ref[2]) \
                and ok and n <= NOISE
    finally:
        poke(XCTL, [x0])
        for a, v in regs.items():
            poke(a, [v])
    return ok


COL = 0xFFD71A0                                           # I: collision table, $C0-$C3 at +$20


def col_model(objs, none=255):
    """expected collision result for objects (x, xrel, y, yrel, mask, h, grp, width[, wth[,
    circ]]): REL X/Y from the previous object, Y signed 10 bit, box X..X+W-1 x Y..Y+8H-1;
    collide if both draw masks and group masks are non-zero, each group meets the other's
    collides-with mask (+15; 0 = the group mask), the boxes share a character row 0..63 and
    the boxes overlap -- or with circles (radius W/2 about the box centre; doubled units below)
    circle/circle by the centre distance, circle/box by the distance to the box, touching
    counts; the first partner is the lowest-numbered one (none: `none`)"""
    boxes, ax, ay = [], 0, 0
    for o in objs:
        x, xrel, y, yrel, mask, h, grp, width = o[:8]
        wth = (o[8] if len(o) > 8 else 0) or grp
        circ = o[9] if len(o) > 9 else 0
        ax = (ax + x) % 1024 if xrel else x % 1024
        ay = (ay + y) % 1024 if yrel else y % 1024
        y0 = ay - 1024 if ay >= 512 else ay
        hh = (h % 64) or 1
        ww = width or 8
        y1 = y0 + 8 * hh - 1
        boxes.append(dict(x0=ax, x1=ax + ww - 1, y0=y0, y1=y1, g=grp, act=mask != 0 and grp != 0,
                          wth=wth, w=ww, h=hh, c=circ, fr=max(y0 // 8, 0), lr=min(y1 // 8, 63)))

    def out(c, lo, hi):
        return lo - c if c < lo else (c - hi if c > hi else 0)

    def hit(a, b):
        if not (a["act"] and b["act"] and a["g"] & b["wth"] and b["g"] & a["wth"]):
            return False
        if max(a["fr"], b["fr"]) > min(a["lr"], b["lr"]):
            return False                                  # no shared row 0..63
        ca = (2 * a["x0"] + a["w"], 2 * a["y0"] + 8 * a["h"])
        cb = (2 * b["x0"] + b["w"], 2 * b["y0"] + 8 * b["h"])
        if a["c"] and b["c"]:
            dx, dy, r = ca[0] - cb[0], ca[1] - cb[1], a["w"] + b["w"]
        elif a["c"] or b["c"]:
            c, bx = (a, b) if a["c"] else (b, a)
            cc = ca if a["c"] else cb
            dx = out(cc[0], 2 * bx["x0"], 2 * bx["x0"] + 2 * bx["w"])
            dy = out(cc[1], 2 * bx["y0"], 2 * bx["y0"] + 16 * bx["h"])
            r = c["w"]
        else:
            return a["x0"] <= b["x1"] and b["x0"] <= a["x1"] and a["y0"] <= b["y1"] \
                and b["y0"] <= a["y1"]
        return dx * dx + dy * dy <= r * r

    n = max(len(boxes), 256)
    part = [none] * n
    for i, a in enumerate(boxes):
        for j in range(i + 1, len(boxes)):
            if hit(a, boxes[j]):
                part[i] = min(part[i], j)
                part[j] = min(part[j], i)
    bits = [p != none for p in part]
    return bits, part, sum(bits)


def case_i():
    """I: list mode v2 collisions.  Objects placed to collide / not collide (groups, mask 0,
    group 0, negative Y, REL, width, height, touching edges); after two frames the table at
    $FFD71A0-BF, the partners ($FFD71C1/C2), the count ($FFD71C3) and the status ($FFD71C0: bit 0
    a collision, bit 7 IRQ pending with bit 1 enabled) must match the model; then a table where
    nothing collides; the IRQ enable is cleared again at the end (the CPU is stopped)."""
    import time
    x0 = peek(XCTL)[0]
    cases = (
        ("I colliding", [(10, 0, 10, 0, 255, 1, 1, 0), (14, 0, 14, 0, 255, 1, 1, 0),
                         (14, 0, 14, 0, 255, 1, 2, 0), (16, 0, 16, 0, 255, 1, 3, 0),
                         (12, 0, 12, 0, 0, 1, 1, 0), (2, 1, 0, 1, 255, 1, 1, 0),
                         (300, 0, -5, 0, 255, 1, 4, 0), (300, 0, 2, 0, 255, 1, 4, 0),
                         (300, 0, 3, 0, 255, 1, 0, 0), (500, 0, 100, 0, 255, 1, 8, 1),
                         (501, 0, 100, 0, 255, 1, 8, 0), (499, 0, 107, 0, 255, 1, 8, 2),
                         (700, 0, 200, 0, 255, 4, 16, 255), (950, 0, 231, 0, 255, 1, 16, 0),
                         (955, 0, 231, 0, 255, 1, 16, 0), (1020, 0, 500, 0, 255, 63, 32, 8),
                         (1, 1, 503, 0, 255, 1, 32, 0)]),
        ("I apart", [(40 * k, 0, 8 * k, 0, 255, 1, 255, 8) for k in range(20)]),
        # I2: collides-with masks (+15): bullets (group 1, with 2) never pair with each other but
        # with the player (group 2, with 1); with 4: nobody; +15 = 0: the group mask (legacy)
        ("I2 collides-with", [(100 + 2 * k, 0, 50, 0, 255, 1, 1, 0, 2) for k in range(8)]
                             + [(104, 0, 52, 0, 255, 1, 2, 0, 1), (104, 0, 52, 0, 255, 1, 2, 0, 4),
                                (104, 0, 52, 0, 255, 1, 1, 0, 0), (104, 0, 52, 0, 255, 1, 3, 0, 0)]))
    ok = True
    lvl = peek(0xFFD71FD)[0]                                  # K325T extension level
    print("I feature level $FFD71FD = %d (expected >= 3)" % lvl)
    ok = lvl >= 3
    try:
        poke(COL + 0x20, [0x01])                              # IRQ off, clear bits 0 and 7
        for name, objs in cases:
            xctl(0)
            v2table(b"".join(bytes(v2obj(o[0], rel=o[1], y=o[2], yrel=o[3], mask=o[4], h=o[5],
                                         grp=o[6], width=o[7], wth=o[8] if len(o) > 8 else 0))
                             for o in objs))
            xctl(0, 1)
            time.sleep(0.2)                                   # a few frames: a pass each
            poke(COL + 0x20, [0x01])                          # clear, then one more pass
            time.sleep(0.1)
            got = list(peek(COL, 16)) + list(peek(COL + 16, 16))
            st = peek(COL + 0x20, 4)
            bits, part, count = col_model(objs)
            exp = [sum(1 << b for b in range(8) if bits[8 * n + b]) for n in range(32)]
            parts = []
            for k in range(len(objs) + 2):
                poke(COL + 0x21, [k])
                parts.append(peek(COL + 0x22)[0])
            good = got == exp and st[3] == count and parts == part[:len(objs) + 2] \
                and (st[0] & 1) == (1 if count else 0) and (st[0] & 0x80) == (0x80 if count else 0)
            print("%s: %d objects collided (expected %d), status $%02X, table %s, partners %s%s"
                  % (name, st[3], count, st[0], "ok" if got == exp else "differs %s" % got[:4],
                     parts[:len(objs)], "" if good else "  <-- FAIL (expected %s)" % part[:len(objs)]))
            ok = ok and good
        # IRQ enable: bit 1 reads back, bit 7 pending once a colliding frame came
        xctl(0)
        v2table(b"".join(bytes(v2obj(x, rel=xr, y=y, yrel=yr, mask=m, h=h, grp=g, width=wd))
                         for x, xr, y, yr, m, h, g, wd in cases[0][1]))
        xctl(0, 1)
        poke(COL + 0x20, [0x03])                              # enable, clear
        time.sleep(0.1)
        st = peek(COL + 0x20)[0]
        print("I IRQ enabled: status $%02X (expected $83: pending, enabled, a collision)" % st)
        ok = ok and st == 0x83
    finally:
        poke(COL + 0x20, [0x01])                              # IRQ off, cleared
        xctl(0)
        poke(XCTL, [x0])
    return ok


def case_j():
    """J: 64 one-glyph v2 objects on one row (a pile on the floor); rows of 48 tokens = 6 groups
    of 4 x (GOTOX, one full-colour glyph), fast RRB + fast token path.
      J timing: V400, one line per painting, no base: counter 25 (longest painting: the pile's
        badline = fetch + expansion of 64 parts + painting) < 2590, 23 (late) == 0; prints 26
        (first object part) and 10 (expansion).  No pixel comparison: the rows are sparse, so
        their gaps show the raster buffer's history, which differs between two different rows.
      J pixels: the same rows over an opaque 80-glyph base (the background() stripes) on DBLRR's
        V400 schedule (25 rows, two lines per painting: base + rows + 64 parts need more than one
        line), v2 (bits 6 + 7) == the object parts as plain GOTOX tokens (bits 5 + 7)."""
    from PIL import ImageChops
    from rrb_diag import read_counter
    regs = {a: peek(a)[0] for a in (0xFFD3031, 0xFFD307B, 0xFFD305B, 0xFFD3054, 0xFFD3051)}
    x0 = peek(XCTL)[0]
    for g in range(4):
        poke(FCM_H * 64 + 64 * g, [0 if (x + y + g) % 5 == 0 else 1 + (3 * g + y + 5 * x) % 15
                                   for y in range(8) for x in range(8)])
    obj, objcol = 0x48300, 0x7E20
    poke(obj, w(FCM_H + 1) + w(0xFFFF))
    poke(COLRAM + objcol, [0, 1, 0, 0])
    o_s, o_c = [w(FCM_H + 1) + w(0xFFFF)], [[0, 1, 0, 0]]
    objs = [(10 * k, 80, 1) for k in range(64)]                # all in row 10
    bs, bc = background(80)

    def rows(nrows, base):
        rs, rc = [], []
        for r in range(nrows):
            s_, c_ = (list(bs), list(bc)) if base else ([], [])
            for g in range(6):
                for t in range(4):
                    s_ += gotox(100 * g + 20 * t) + w(FCM_H + t)
                    c_ += [0x10, 0xFF, 0, 1 + (g + t + r) % 15]
            rs.append(s_)
            rc.append(c_)
        return rs, rc

    def with_parts(rs, rc):
        ps_rows, pc_rows = [], []
        for r in range(len(rs)):
            ps, pc = parts(r, objs, o_s, o_c)
            ps_rows.append(rs[r] + ps)
            pc_rows.append(rc[r] + pc)
        n_tok = max(len(x) for x in ps_rows) // 2
        for a_, b_ in zip(ps_rows, pc_rows):
            while len(a_) // 2 < n_tok:                        # GOTOX: paints nothing
                a_ += gotox(560)
                b_ += [0x10, 0xFF]
        return ps_rows, pc_rows, n_tok

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    ok = True
    try:
        poke(0xFFD3054, [regs[0xFFD3054] | 4])
        # J timing: V400 one line per painting, 48-token rows, v2
        poke(0xFFD3051, [0x80])
        poke(XCTL, [x0 & ~0xE0 | 0x10])
        v2table(b"".join(bytes(v2obj(x, y=y, h=h, obj=obj, objcol=objcol)) for x, y, h in objs))
        rs, rc = rows(50, False)
        setup(rs, rc, 48, step=512, rows=50, colofs=0, v400=True)
        poke(XCTL, [x0 & ~0xE0 | 0xD0])                        # v2: bits 4 + 6 + 7
        p_t = late_capture()
        exp_max = read_counter(10)
        c = p_t[2]
        good = c[23] == 0 and c[25] < 2590
        print("J timing, 64 objects on a 48-token row (V400, bit 7): longest painting %d (< 2590), "
              "first object part %d, expansion %d, late %d%s  (%s)" % (c[25], c[26], exp_max, c[23],
              "" if good else "  <-- FAIL", os.path.basename(p_t[0])))
        ok = good
        # J pixels: opaque base, DBLRR's V400 schedule (25 rows), v2 vs plain parts
        rs, rc = rows(25, True)
        ps_rows, pc_rows, n_tok = with_parts(rs, rc)
        poke(XCTL, [x0 & ~0xE0 | 0x10])
        poke(0xFFD3051, [0xC0])
        setup(ps_rows, pc_rows, n_tok, step=512, rows=25, colofs=0, v400=True)
        poke(XCTL, [x0 & ~0xE0 | 0xB0])                        # plain parts: bits 4 + 5 + 7
        p_ref = late_capture()
        poke(XCTL, [x0 & ~0xE0 | 0x10])
        setup(rs, rc, 128, step=512, rows=25, colofs=0, v400=True)
        poke(XCTL, [x0 & ~0xE0 | 0xD0])                        # v2: bits 4 + 6 + 7
        p_v2 = late_capture()
        n, e = diff(p_v2[1], p_ref[1])
        cv, cr = p_v2[2], p_ref[2]
        good = n <= NOISE and cv[23] == 0 and cr[23] == 0 and cv[25] < 5180 and cr[25] < 5180
        print("J pixels, opaque base + 48 tokens + 64 objects (DBLRR schedule), v2 vs plain parts: "
              "%d px differ %s; longest painting v2 %d, ref %d (< 5180), late %d/%d%s  (%s %s)"
              % (n, e, cv[25], cr[25], cv[23], cr[23], "" if good else "  <-- FAIL",
                 os.path.basename(p_v2[0]), os.path.basename(p_ref[0])))
        ok = ok and good
    finally:
        poke(XCTL, [x0])
        for a, v in regs.items():
            poke(a, [v])
    return ok


def case_k():
    """K: XCTL bit 3 (unpainted pixels show as background).  Dense rows (80 solid glyphs) and
    sparse rows (a few glyphs behind GOTOX tokens, the last at X 632) in turn, V200: with bit 3
    the sparse rows must equal the same rows painted over an opaque base of 80 spaces (bit 3
    off) -- also with XCTL bits 5 + 7 (the lead, the fast token path).  Without bit 3 the
    sparse rows show the dense rows' stale pixels (printed, expected > 0)."""
    from PIL import ImageChops
    x0 = peek(XCTL)[0]
    rows_s, rows_c, ref_s, ref_c = [], [], [], []
    for r in range(ROWS):
        if r % 2 == 0:
            s_ = sum((w(160) for i in range(80)), [])
            c_ = sum(([0, 1 + (i + r) % 15] for i in range(80)), [])
            rows_s.append(s_); rows_c.append(c_); ref_s.append(s_); ref_c.append(c_)
        else:
            s_ = gotox(100) + sum((w(1 + i + r % 20) for i in range(3)), []) + gotox(400) \
                + w(160) + w(160) + gotox(632) + w(160)
            c_ = [0x10, 0xFF] + [0, 2, 0, 3, 0, 4] + [0x10, 0xFF] + [0, 5, 0, 6] + [0x10, 0xFF, 0, 7]
            base_s = sum((w(32) for i in range(80)), [])
            base_c = sum(([0, 1 + (i + r) % 15] for i in range(80)), [])
            rows_s.append(s_); rows_c.append(c_)
            ref_s.append(base_s + s_); ref_c.append(base_c + c_)
    n_tok = max(len(x) for x in ref_s) // 2
    for rs, rc in ((rows_s, rows_c), (ref_s, ref_c)):
        for a_, b_ in zip(rs, rc):
            while len(a_) // 2 < n_tok:                        # GOTOX past the end: paints nothing
                a_ += gotox(640)
                b_ += [0x10, 0xFF]

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    ok = True
    try:
        for name, bits in (("K", 0x00), ("K lead + bit 7", 0xB0)):
            poke(XCTL, [x0 & ~0xF8 | 0x10])
            setup(ref_s, ref_c, n_tok)
            poke(XCTL, [x0 & ~0xF8 | 0x10 | bits])
            p_ref, img_ref = capture()
            poke(XCTL, [x0 & ~0xF8 | 0x10])
            setup(rows_s, rows_c, n_tok)
            poke(XCTL, [x0 & ~0xF8 | 0x18 | bits])               # + bit 3
            p_on, img_on = capture()
            poke(XCTL, [x0 & ~0xF8 | 0x10 | bits])               # without bit 3: stale pixels
            p_off, img_off = capture()
            n, e = diff(img_on, img_ref)
            n0, e0 = diff(img_off, img_ref)
            print("%s sparse rows with bit 3 vs over a base of spaces: %d px differ %s; without "
                  "bit 3 %d px (stale, expected > 0)  (%s %s %s)" % (name, n, e, n0,
                  os.path.basename(p_ref), os.path.basename(p_on), os.path.basename(p_off)))
            ok = ok and n <= NOISE
    finally:
        poke(XCTL, [x0])
    return ok


def case_k2():
    """K2: XCTL bit 3 on rows that paint nothing: dense rows (80 solid glyphs) and rows of GOTOX
    tokens only (X 640: nothing painted, no $FFFF -- a $FFFF at a row's start would be a short
    row of 2 bytes) in turn, V200: with bit 3 the empty rows must equal the same rows over an
    opaque base of 80 spaces (bit 3 off) -- also with the lead + bit 7, with v2 (an empty object
    table) + bit 7, and at level 4 each again with XCTL2 bit 0 (4 px painting)."""
    from PIL import ImageChops
    x0 = peek(XCTL)[0]
    lvl = peek(0xFFD71FD)[0]
    x2_0 = peek(XCTL2)[0] if lvl >= 4 else 0
    rows_s, rows_c, ref_s, ref_c = [], [], [], []
    for r in range(ROWS):
        if r % 2 == 0:
            s_ = sum((w(160) for i in range(80)), [])
            c_ = sum(([0, 1 + (i + r) % 15] for i in range(80)), [])
            rows_s.append(s_); rows_c.append(c_); ref_s.append(s_); ref_c.append(c_)
        else:
            rows_s.append(gotox(640)); rows_c.append([0x10, 0xFF])
            ref_s.append(sum((w(32) for i in range(80)), []))
            ref_c.append(sum(([0, 1 + (i + r) % 15] for i in range(80)), []))
    n_tok = max(len(x) for x in ref_s) // 2
    for rs, rc in ((rows_s, rows_c), (ref_s, ref_c)):
        for a_, b_ in zip(rs, rc):
            while len(a_) // 2 < n_tok:                        # GOTOX past the end: paints nothing
                a_ += gotox(640)
                b_ += [0x10, 0xFF]

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    variants = [("K2", 0x00, 0), ("K2 lead + bit 7", 0xB0, 0), ("K2 v2 + bit 7", 0xC0, 0)]
    if lvl >= 4:
        variants += [(n + " 4 px", b, 1) for n, b, _ in variants if b & 0x80]
    ok = True
    try:
        # v2: no objects (count 0, no load)
        poke(0xFFD71F8, [TAB & 0xFF, TAB >> 8 & 0xFF, TAB >> 16 & 0xF, 0])
        poke(0xFFD728B, [0])
        poke(0xFFD71FC, [0])
        for name, bits, q in variants:
            if lvl >= 4:
                poke(XCTL2, [q])
            poke(XCTL, [x0 & ~0xF8 | 0x10])
            setup(ref_s, ref_c, n_tok)
            poke(XCTL, [x0 & ~0xF8 | 0x10 | bits])
            p_ref, img_ref = capture()
            poke(XCTL, [x0 & ~0xF8 | 0x10])
            setup(rows_s, rows_c, n_tok)
            poke(XCTL, [x0 & ~0xF8 | 0x18 | bits])               # + bit 3
            p_on, img_on = capture()
            n, e = diff(img_on, img_ref)
            print("%s rows that paint nothing, with bit 3 vs over a base of spaces: %d px differ "
                  "%s%s  (%s %s)" % (name, n, e, "" if n <= NOISE else "  <-- FAIL",
                  os.path.basename(p_ref), os.path.basename(p_on)))
            ok = ok and n <= NOISE
    finally:
        poke(XCTL, [x0])
        if lvl >= 4:
            poke(XCTL2, [x2_0])
    return ok


def case_l():
    """L: bullet hell, all objects on one row (row 10), rows of 48 tokens (6 x 4 x (GOTOX, one
    full-colour glyph)), DBLRR's V400 schedule (25 rows, two lines per painting), XCTL bits 4 + 7
    (fast token path) + 3 (unpainted pixels as background: the rows are sparse, no base layer):
      L pixels: 231 one-glyph v2 objects (bits 6) == the same parts as plain GOTOX tokens (bit 5)
        -- 48 + 2 x 231 = 510 tokens, the most a plain row holds (1 KB); counters 25 < 5180, 23 0;
      L 255: 255 objects (v2 rows use 2 KB): counter 25 < 5180 (timing only)."""
    from PIL import ImageChops
    from rrb_diag import read_counter
    regs = {a: peek(a)[0] for a in (0xFFD3031, 0xFFD307B, 0xFFD305B, 0xFFD3054, 0xFFD3051)}
    x0 = peek(XCTL)[0]
    for g in range(4):
        poke(FCM_H * 64 + 64 * g, [0 if (x + y + g) % 5 == 0 else 1 + (3 * g + y + 5 * x) % 15
                                   for y in range(8) for x in range(8)])
    obj, objcol = 0x48300, 0x7E20
    poke(obj, w(FCM_H + 1) + w(0xFFFF))
    poke(COLRAM + objcol, [0, 1, 0, 0])
    o_s, o_c = [w(FCM_H + 1) + w(0xFFFF)], [[0, 1, 0, 0]]
    rs, rc = [], []
    for r in range(25):
        s_, c_ = [], []
        for g in range(6):
            for t in range(4):
                s_ += gotox(100 * g + 20 * t) + w(FCM_H + t)
                c_ += [0x10, 0xFF, 0, 1 + (g + t + r) % 15]
        rs.append(s_)
        rc.append(c_)

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    ok = True
    try:
        poke(0xFFD3054, [regs[0xFFD3054] | 4])
        poke(0xFFD3051, [0xC0])                                # DBLRR on its V400 schedule
        # rows 1020 bytes apart: the VIC-IV's row advance is 10 bits (LINESTEP 1024 would be 0)
        for n in (231, 255):
            objs = [((631 * k) // n, 80, 1) for k in range(n)]
            poke(XCTL, [x0 & ~0xF8 | 0x10])
            v2table(b"".join(bytes(v2obj(x, y=y, h=h, obj=obj, objcol=objcol)) for x, y, h in objs))
            setup(rs, rc, 48, step=1020, rows=25, colofs=0, v400=True)
            poke(XCTL, [x0 & ~0xF8 | 0xD8])                    # v2 + bits 3, 4, 7
            p_v2 = late_capture()
            exp_max = read_counter(10)
            cv = p_v2[2]
            if n == 231:
                ps_rows, pc_rows = [], []
                for r in range(25):
                    ps, pc = parts(r, objs, o_s, o_c)
                    ps_rows.append(rs[r] + ps)
                    pc_rows.append(rc[r] + pc)
                n_tok = max(len(x) for x in ps_rows) // 2
                for a_, b_ in zip(ps_rows, pc_rows):
                    while len(a_) // 2 < n_tok:
                        a_ += gotox(640)
                        b_ += [0x10, 0xFF]
                poke(XCTL, [x0 & ~0xF8 | 0x10])
                setup(ps_rows, pc_rows, n_tok, step=1020, rows=25, colofs=0, v400=True)
                poke(XCTL, [x0 & ~0xF8 | 0xB8])                # plain parts + bits 3, 4, 5, 7
                p_ref = late_capture()
                cr = p_ref[2]
                nd, e = diff(p_v2[1], p_ref[1])
                good = nd <= NOISE and cv[23] == 0 and cr[23] == 0 and cv[25] < 5180 and cr[25] < 5180
                print("L 231 objects on one row (DBLRR, bits 3/4/7), v2 vs plain parts: %d px differ "
                      "%s; longest painting v2 %d, ref %d (< 5180), expansion %d, late %d/%d%s  (%s %s)"
                      % (nd, e, cv[25], cr[25], exp_max, cv[23], cr[23], "" if good else "  <-- FAIL",
                         os.path.basename(p_v2[0]), os.path.basename(p_ref[0])))
            else:
                good = cv[23] == 0 and cv[25] < 5180
                print("L 255 objects on one row (DBLRR, bits 3/4/7, 2 KB list row): longest painting "
                      "%d (< 5180), expansion %d, late %d%s  (%s)" % (cv[25], exp_max, cv[23],
                      "" if good else "  <-- FAIL", os.path.basename(p_v2[0])))
            ok = ok and good
    finally:
        poke(XCTL, [x0])
        for a, v in regs.items():
            poke(a, [v])
    return ok


COL3 = 0xFFD7200                                          # M: the v3 collision page
XCTL2 = 0xFFD71F1                                         # N: bit 0 = 4 px painting (level 4)


def case_n(d_s, d_c):
    """N: level 4, XCTL2 ($FFD71F1) bit 0 = 4 px painting (with XCTL bits 4 + 7).
      N reg: reads back bit 0 only (bits 7..1 read 0), cleared by writing 0; level 4 at
        $FFD71FD and $FFD728C (below level 4: N is skipped, not failed).
      N H/J/L/M: the cases run twice, XCTL2 0 and XCTL2 1 (the cases set XCTL themselves and
        never touch XCTL2); every capture of the 4 px run == the same capture of the 2 px run
        (<= NOISE px), and both runs pass on their own.
      N 255: 255 one-glyph objects on one row in ONE raster line per painting (V400, no DBLRR),
        bits 3/4/6/7 + XCTL2: counter 25 < 2590, late pixels (23) 0 (timing only: the 2 px path
        does not fit; the pixels are L's, compared on DBLRR above)."""
    global REC
    from PIL import ImageChops
    from rrb_diag import read_counter
    lv = peek(0xFFD71FD)[0], peek(COL3 + 0x8C)[0]
    if lv[0] < 4:
        print("N level %d / %d: no XCTL2 (4 px painting) -- skipped" % lv)
        return True

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    ok = lv == (4, 4)
    x2_orig = peek(XCTL2)[0]
    try:
        got = []
        for v in (0x01, 0xFF, 0x00):
            poke(XCTL2, [v])
            got.append(peek(XCTL2)[0])
        good = got == [1, 1, 0]
        print("N level %d / %d (expected 4 / 4); XCTL2 write 1/$FF/0 reads %s (expected [1, 1, 0])%s"
              % (lv + (got, "" if good and ok else "  <-- FAIL")))
        ok = ok and good
        for name, fn in (("H", lambda: case_h(d_s, d_c)), ("J", case_j), ("L", case_l),
                         ("M", case_m)):
            runs = []
            for q in (0, 1):
                poke(XCTL2, [q])
                REC = []
                print("N %s with XCTL2 = %d:" % (name, q))
                r = fn()
                runs.append((r, REC))
                REC = None
            (r0, c0), (r1, c1) = runs
            worst, where = 0, ""
            for (pa, ia), (pb, ib) in zip(c0, c1):
                nd, e = diff(ia, ib)
                if nd >= worst:
                    worst, where = nd, "%s %s %s" % (e, os.path.basename(pa), os.path.basename(pb))
            good = r0 and r1 and len(c0) == len(c1) and worst <= NOISE
            print("N %s: 2 px run %s, 4 px run %s, %d captures each, worst pair %d px differ %s%s"
                  % (name, "PASS" if r0 else "FAIL", "PASS" if r1 else "FAIL", len(c0), worst,
                     where, "" if good else "  <-- FAIL"))
            ok = ok and good
        poke(XCTL2, [1])
        ok = n_255_one_line() and ok
    finally:
        REC = None
        poke(XCTL2, [x2_orig])
    return ok


def n_255_one_line():
    """N 255 (see case_n): case L's rows and objects, V400 one line per painting (no DBLRR)."""
    from rrb_diag import read_counter
    regs = {a: peek(a)[0] for a in (0xFFD3031, 0xFFD307B, 0xFFD305B, 0xFFD3054, 0xFFD3051)}
    x0 = peek(XCTL)[0]
    for g in range(4):
        poke(FCM_H * 64 + 64 * g, [0 if (x + y + g) % 5 == 0 else 1 + (3 * g + y + 5 * x) % 15
                                   for y in range(8) for x in range(8)])
    obj, objcol = 0x48300, 0x7E20
    poke(obj, w(FCM_H + 1) + w(0xFFFF))
    poke(COLRAM + objcol, [0, 1, 0, 0])
    rs, rc = [], []
    for r in range(25):
        s_, c_ = [], []
        for g in range(6):
            for t in range(4):
                s_ += gotox(100 * g + 20 * t) + w(FCM_H + t)
                c_ += [0x10, 0xFF, 0, 1 + (g + t + r) % 15]
        rs.append(s_)
        rc.append(c_)
    try:
        poke(0xFFD3054, [regs[0xFFD3054] | 4])
        poke(0xFFD3051, [regs[0xFFD3051] & 0x3F])             # no DBLRR: one line per painting
        n = 255
        objs = [((631 * k) // n, 80, 1) for k in range(n)]
        poke(XCTL, [x0 & ~0xF8 | 0x10])
        v2table(b"".join(bytes(v2obj(x, y=y, h=h, obj=obj, objcol=objcol)) for x, y, h in objs))
        setup(rs, rc, 48, step=1020, rows=25, colofs=0, v400=True)
        poke(XCTL, [x0 & ~0xF8 | 0xD8])                        # v2 + bits 3, 4, 7
        p, img, cv = late_capture()
        exp_max = read_counter(10)
        good = cv[23] == 0 and cv[25] < 2590
        print("N 255 objects on one row in ONE line (V400, no DBLRR, bits 3/4/7 + XCTL2): longest "
              "painting %d (< 2590), expansion %d, late %d%s  (%s)" % (cv[25], exp_max, cv[23],
              "" if good else "  <-- FAIL", os.path.basename(p)))
    finally:
        poke(XCTL, [x0])
        for a, v in regs.items():
            poke(a, [v])
    return good


def col3_read(n):
    """the v3 page: collided bits of objects 0..1023, count, status, partners of objects 0..n-1"""
    raw = b"".join(peek(COL3 + 16 * i, 16) for i in range(8))
    bits = [bool(raw[k // 8] >> (k % 8) & 1) for k in range(1024)]
    st = peek(COL3 + 0x80, 16)
    count = st[6] | (st[7] & 3) << 8
    parts = []
    for k in range(n):
        poke(COL3 + 0x82, [k & 0xFF, k >> 8])
        p = peek(COL3 + 0x84, 2)
        parts.append(p[0] | (p[1] & 3) << 8)
    return bits, count, st[0], parts


def case_m():
    """M: list mode v3.  M1: 1023 one-glyph objects spread over 25 rows (about 80 parts per row,
    most objects straddle two rows: 1918 bucket entries) on DBLRR's V400 schedule with bits
    3/4/7, v2 (bits 6) == the same parts as plain GOTOX tokens (bit 5), counters 23 == 0 and 25
    < 5180; the same objects carry groups (bullets: group 1 with 2; every 10th a "player":
    group 2 with 1; every 7th a circle, width 6..13): the collision page ($FFD7200-7F, count
    $86-87, partners $82-85 of the first 40) against col_model, status bits 2/3 clear.
    M2: 300 objects of heights 1..4 (object rows of different glyphs, stride 4) at arbitrary Y
    == plain parts.  M3: 255 objects in one place with a pair budget of 100 ($FFD7288):
    status bit 2 (truncated), fewer than 255 collided; budget 0: all 255, bit 2 clear.
    M4: designed circles (circle/circle touching and apart, circle/box side and corner) against
    the model.  The level reads 3 at $FFD71FD and $FFD728C."""
    import time
    from PIL import ImageChops
    from rrb_diag import read_counter
    regs = {a: peek(a)[0] for a in (0xFFD3031, 0xFFD307B, 0xFFD305B, 0xFFD3054, 0xFFD3051)}
    x0 = peek(XCTL)[0]
    for g in range(4):
        poke(FCM_H * 64 + 64 * g, [0 if (x + y + g) % 5 == 0 else 1 + (3 * g + y + 5 * x) % 15
                                   for y in range(8) for x in range(8)])
    obj, objcol = 0x48300, 0x7E20                       # one glyph (case L's object)
    poke(obj, w(FCM_H + 1) + w(0xFFFF))
    poke(COLRAM + objcol, [0, 1, 0, 0])
    o_s, o_c = [w(FCM_H + 1) + w(0xFFFF)], [[0, 1, 0, 0]]
    obj4, objcol4 = 0x48400, 0x7E40                     # 4 object rows, glyphs 1, 2, 3, 0
    o4_s = [w(FCM_H + (1 + r) % 4) + w(0xFFFF) for r in range(4)]
    o4_c = [[0, 1, 0, 0]] * 4
    poke(obj4, sum(o4_s, []))
    poke(COLRAM + objcol4, sum(o4_c, []))
    rs, rc = [], []
    for r in range(25):
        s_, c_ = [], []
        for g in range(6):
            for t in range(4):
                s_ += gotox(100 * g + 20 * t) + w(FCM_H + t)
                c_ += [0x10, 0xFF, 0, 1 + (g + t + r) % 15]
        rs.append(s_)
        rc.append(c_)

    def diff(a, b):
        d = ImageChops.difference(a, b)
        pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata()) if max(p) > 40]
        return len(pts), pts[:6]

    def compare(name, objs, tab, os_, oc_):
        """v2 (the table) vs the plain parts of objs (x, y, h) with object rows os_/oc_"""
        poke(XCTL, [x0 & ~0xF8 | 0x10])
        v2table(tab)
        setup(rs, rc, 48, step=512, rows=25, colofs=0, v400=True)
        poke(XCTL, [x0 & ~0xF8 | 0xD8])                    # v2 + bits 3, 4, 7
        p_v2 = late_capture()
        ps_rows, pc_rows = [], []
        for r in range(25):
            ps, pc = parts(r, objs, os_, oc_)
            ps_rows.append(rs[r] + ps)
            pc_rows.append(rc[r] + pc)
        n_tok = max(len(x) for x in ps_rows) // 2
        for a_, b_ in zip(ps_rows, pc_rows):
            while len(a_) // 2 < n_tok:
                a_ += gotox(640)
                b_ += [0x10, 0xFF]
        poke(XCTL, [x0 & ~0xF8 | 0x10])
        setup(ps_rows, pc_rows, n_tok, step=1020 if n_tok > 256 else 512, rows=25, colofs=0,
              v400=True)
        poke(XCTL, [x0 & ~0xF8 | 0xB8])                    # plain parts + bits 3, 4, 5, 7
        p_ref = late_capture()
        nd, e = diff(p_v2[1], p_ref[1])
        cv, cr = p_v2[2], p_ref[2]
        good = nd <= NOISE and cv[23] == 0 and cr[23] == 0 and cv[25] < 5180 and cr[25] < 5180
        print("%s: v2 vs plain parts (%d tokens per row): %d px differ %s; longest painting v2 %d, "
              "ref %d (< 5180), late %d/%d%s  (%s %s)"
              % (name, n_tok, nd, e, cv[25], cr[25], cv[23], cr[23], "" if good else "  <-- FAIL",
                 os.path.basename(p_v2[0]), os.path.basename(p_ref[0])))
        return good

    def collisions(name, objs, nparts):
        time.sleep(0.2)
        poke(COL3 + 0x80, [0x01])                          # clear, then one more pass
        time.sleep(0.1)
        bits, count, st, part = col3_read(nparts)
        mb, mp, mc = col_model(objs, none=1023)
        mb = (mb + [False] * 1024)[:1024]
        good = bits == mb and count == mc and part == mp[:nparts] and st & 0x0C == 0 \
            and (st & 1) == (1 if mc else 0)
        bad = [k for k in range(1024) if bits[k] != mb[k]][:8]
        badp = [k for k in range(nparts) if part[k] != mp[k]][:8]
        print("%s: %d collided (model %d), status $%02X, bits %s, partners %s%s"
              % (name, count, mc, st, "ok" if not bad else "differ at %s" % bad,
                 "ok" if not badp else "differ at %s" % badp, "" if good else "  <-- FAIL"))
        return good

    ok = True
    try:
        lv = peek(0xFFD71FD)[0], peek(COL3 + 0x8C)[0]
        print("M level $FFD71FD / $FFD728C = %d / %d (expected >= 3, the same)" % lv)
        ok = lv[0] >= 3 and lv[0] == lv[1]
        poke(COL3 + 0x88, [0, 0])                          # no pair budget
        poke(COL3 + 0x80, [0x01])
        poke(0xFFD3054, [regs[0xFFD3054] | 4])
        poke(0xFFD3051, [0xC0])                            # DBLRR on its V400 schedule
        # M1: 1023 objects spread over the screen
        objs, cobjs, tab = [], [], []
        for k in range(1023):
            x, y = (k * 157) % 625, (k * 61) % 192
            player = k % 10 == 0
            circ = 1 if k % 7 == 0 else 0
            wd = 6 + k % 8 if circ else 8
            grp, wth = (2, 1) if player else (1, 2)
            objs.append((x, y, 1))
            cobjs.append((x, 0, y, 0, 0xFF, 1, grp, wd, wth, circ))
            tab += v2obj(x, y=y, h=1, obj=obj, objcol=objcol, grp=grp, width=wd, wth=wth,
                         circ=circ)
        ok = compare("M1 1023 objects", objs, bytes(tab), o_s, o_c) and ok
        poke(XCTL, [x0 & ~0xF8 | 0xD8])                    # (the v2 table again for the pass)
        ok = collisions("M1 collisions of 1023 objects (+15 masks, circles)", cobjs, 40) and ok
        # M2: multi-row objects (heights 1..4) spanning rows
        objs, tab = [], []
        for k in range(300):
            x, y, h = (k * 211) % 625, (k * 37) % 170, 1 + k % 4
            objs.append((x, y, h))
            tab += v2obj(x, y=y, h=h, obj=obj4, objcol=objcol4, stride=4)
        ok = compare("M2 300 objects of heights 1..4", objs, bytes(tab), o4_s, o4_c) and ok
        # M3: the pair budget
        xctl(0)
        poke(XCTL, [x0 & ~0xF8 | 0x10])
        v2table(b"".join(bytes(v2obj(100 + k % 3, y=50, h=1, grp=1)) for k in range(255)))
        poke(COL3 + 0x88, [100, 0])
        poke(XCTL, [x0 & ~0xF8 | 0x50])
        time.sleep(0.2)
        poke(COL3 + 0x80, [0x01])
        time.sleep(0.1)
        bits, count, st, _ = col3_read(0)
        good = st & 0x04 == 0x04 and 0 < count < 255
        print("M3 budget 100 pairs: %d of 255 collided, status $%02X (bit 2: truncated)%s"
              % (count, st, "" if good else "  <-- FAIL"))
        ok = ok and good
        poke(COL3 + 0x88, [0, 0])
        time.sleep(0.2)
        poke(COL3 + 0x80, [0x01])
        time.sleep(0.1)
        bits, count, st, _ = col3_read(0)
        good = st & 0x04 == 0 and count == 255
        print("M3 no budget: %d of 255 collided, status $%02X%s" % (count, st, "" if good else "  <-- FAIL"))
        ok = ok and good
        # M4: designed circles
        cobjs = [(100, 0, 100, 0, 255, 2, 1, 16, 0, 1), (124, 0, 100, 0, 255, 2, 1, 16, 0, 1),
                 (116, 0, 100, 0, 255, 2, 1, 16, 0, 1), (300, 0, 100, 0, 255, 2, 2, 16, 0, 1),
                 (314, 0, 114, 0, 255, 1, 2, 8, 0, 0), (314, 0, 104, 0, 255, 1, 2, 8, 0, 0),
                 (500, 0, 100, 0, 255, 2, 4, 16, 0, 1), (520, 0, 110, 0, 255, 2, 4, 16, 0, 1),
                 (510, 0, 103, 0, 255, 2, 4, 16, 0, 1), (700, 0, 100, 0, 255, 2, 8, 16, 0, 1),
                 (704, 0, 104, 0, 255, 1, 8, 4, 0, 0)]
        poke(XCTL, [x0 & ~0xF8 | 0x10])
        v2table(b"".join(bytes(v2obj(o[0], y=o[2], mask=o[4], h=o[5], grp=o[6], width=o[7],
                                     wth=o[8], circ=o[9])) for o in cobjs))
        poke(XCTL, [x0 & ~0xF8 | 0x50])
        ok = collisions("M4 circles", cobjs, len(cobjs)) and ok
    finally:
        poke(COL3 + 0x88, [0, 0])
        poke(COL3 + 0x80, [0x01])
        poke(XCTL, [x0])
        for a, v in regs.items():
            poke(a, [v])
    return ok


def late_capture():
    """capture with the list mode counters cleared before; returns the late-pixel count (23),
    the longest painting (25: line start -> end of the row's tokens, pixel cycles; a painting
    cut off by the next line start counts ~2592) and the latest first object (26)"""
    from rrb_diag import read_counter, CLR
    poke(CLR, [0])
    p, img = capture()
    return p, img, {n: read_counter(n) for n in (23, 25, 26)}


def case_g(d_s, d_c):
    """G / G2: V400 (50 rows of one line per glyph row), 80 background glyphs, fast RRB, v2
    two-row objects at Y = 8k + 3 (G: case D's object, X 0, 10 and 600, alone and three in one
    row; G2: 15 one-glyph objects, 30 parts in one row).  The reference is the same picture with
    plain GOTOX rows (80 background glyphs, the parts, a repaint of the last background glyph);
    painted with XCTL bit 5 on (no LIST token: only the list mode lead) it is complete on every
    line, so the whole screen is compared.  The late-pixel counter must stay 0 for the
    reference with the lead and for v2; the reference with bits 5/6 off is incomplete on its
    badlines (objects painted after 80 glyphs and the row fetch): informational."""
    from PIL import ImageChops
    regs = {a: peek(a)[0] for a in (0xFFD3031, 0xFFD307B, 0xFFD305B, 0xFFD3054, 0xFFD3051)}
    x0 = peek(XCTL)[0]
    bs, bc = background(80)
    obj_e, objcol_g = 0x48200, 0x7E00                         # G2 object; colour of G's objects
    poke(obj_e, w(FCM_G) + w(0xFFFF) + w(FCM_G + 2) + w(0xFFFF))      # one glyph per object row
    poke(COLRAM + objcol_g, d_c[0] + d_c[1])                  # G: case D's object (stride 6)
    poke(COLRAM + objcol_g + 0x10, [0, 1, 0, 0, 0, 1, 0, 0])  # G2 (stride 4)
    e_s, e_c = [w(FCM_G) + w(0xFFFF), w(FCM_G + 2) + w(0xFFFF)], [[0, 1, 0, 0]] * 2
    # name, objects, object rows (screen, colour), data, colour, stride, rows, $D051
    cases = (("G", [(0, 83, 2), (10, 163, 2), (600, 243, 2), (0, 323, 2), (10, 323, 2),
                    (600, 323, 2)], d_s, d_c, OBJD, objcol_g, 6, 50, 0x80),
             ("G2", [(42 * k, 163, 2) for k in range(15)], e_s, e_c, obj_e, objcol_g + 0x10, 4,
              50, 0x80),
             # G3: DBLRR ($D051 bit 6) on its own schedule: V400 timing with 25 rows (a painting
             # every other line, shown on two lines: the V200 look with twice the RRB time);
             # list mode uses the two-line lead there
             ("G3", [(0, 83, 2), (10, 163, 2), (600, 43, 2), (0, 123, 2), (10, 123, 2),
                    (600, 123, 2)], d_s, d_c, OBJD, objcol_g, 6, 25, 0xC0))
    ok = True
    try:
        poke(0xFFD3054, [regs[0xFFD3054] | 4])                # FCLRHI: glyphs > $FF full colour
        for name, objs, os_, oc_, oaddr, ocol, stride, nrows, d051 in cases:
            poke(0xFFD3051, [d051])                           # NORRDEL (bit 7) + DBLRR (bit 6)
            rows_s, rows_c = [], []
            for r in range(nrows):
                ps, pc = parts(r, objs, os_, oc_)
                rows_s.append(bs + ps)
                rows_c.append(bc + pc)
            n_tok = max(len(x) for x in rows_s) // 2
            for rs, rc in zip(rows_s, rows_c):                # same CHRCOUNT for every row (D)
                while len(rs) // 2 < n_tok:
                    rs += gotox(8 * 79)
                    rc += [0x10, 0xFF]
                rs += gotox(8 * 79) + bs[-2:]                 # the line's visible end: 640
                rc += [0x10, 0xFF] + bc[-2:]
            # 50 rows x 512 bytes: screen $40000-$463FF, colour RAM $0000-$63FF
            shots = {}
            for shot, bit5, bit6 in (("off", 0, 0), ("ref", 1, 0), ("v2", 0, 1)):
                poke(XCTL, [x0 & ~0x60 | 0x10])               # fast RRB, list mode off
                if bit6:
                    v2table(b"".join(bytes(v2obj(x, y=y, h=h, obj=oaddr, objcol=ocol,
                                                 stride=stride)) for x, y, h in objs))
                    setup(bs, bc, 80, step=512, rows=nrows, colofs=0, v400=True)
                else:
                    setup(rows_s, rows_c, n_tok + 2, step=512, rows=nrows, colofs=0, v400=True)
                poke(XCTL, [x0 & ~0x60 | 0x10 | bit5 << 5 | bit6 << 6])
                shots[shot] = late_capture()
            poke(XCTL, [x0 & ~0x60 | 0x10])

            def diff(a, b):
                d = ImageChops.difference(a, b)
                pts = [(i % a.size[0], i // a.size[0]) for i, p in enumerate(d.getdata())
                       if max(p) > 40]
                return len(pts), pts[:6]
            n, e = diff(shots["v2"][1], shots["ref"][1])
            n0, e0 = diff(shots["off"][1], shots["ref"][1])
            cr, cv, co = shots["ref"][2], shots["v2"][2], shots["off"][2]
            print("%s v2 vs ref (lead): %d px differ %s; late pixels ref %d, v2 %d (must be 0); "
                  "longest painting ref %d, v2 %d cycles (must be < 2590, DBLRR 5180: none cut off); first "
                  "object of a v2 line at most %d cycles after its line start"
                  % (name, n, e, cr[23], cv[23], cr[25], cv[25], cv[26]))
            print("%s ref without the lead vs with: %d px differ %s, late pixels %d (expected > 0:"
                  " the plain badlines are late)  (%s)" % (name, n0, e0, co[23],
                  " ".join(os.path.basename(p) for p, _, _ in shots.values())))
            limit = 5180 if d051 & 0x40 else 2590             # DBLRR: two lines per painting
            ok = ok and n <= NOISE and cr[23] == 0 and cv[23] == 0 and cr[25] < limit \
                and cv[25] < limit
    finally:
        poke(XCTL, [x0])
        for a, v in regs.items():
            poke(a, [v])
    return ok


if __name__ == "__main__":
    main()
