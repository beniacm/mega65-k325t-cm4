#!/usr/bin/env python3
"""PC checks of core id 4 (VIXEN-32, M2M build) in m65input + m65d, next to the lxshell tests:
    python3 test_core4.py
1. InputHub.set_core per id: cursor encoding, key map, mouse kind and port (ids 1-3 as before).
2. m65d 'key UP' / 'key LEFT': on cores reading the dedicated keys (2, 3, 4) they hold INPUT ctrl
   b4 / b5 and nothing in the matrix; on the MEGA65 (1) they stay SHIFT + cursor in the matrix.
3. core id 4 never attaches the Linux shell (covered too by lxshell/test_m65d_lx.py other_cores).
4. the Amiga's keyboard mode (set from its menu) leaves core id 4 on the MEGA65 key map.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'lxshell'))

import m65input                 # noqa: E402
import m65d                     # noqa: E402


def set_core_table():
    want = {  # id: (matrix_cursor, amiga key map, qmouse, mouse port)
        1: (True, False, False, 2), 2: (False, False, False, 2),
        3: (False, True, True, 1), 4: (False, False, True, 1)}
    for cid, w in want.items():
        h = m65input.InputHub({}, log=lambda *a: None)
        h.set_core(cid)
        got = (h.matrix_cursor, h.amiga, h.qmouse, h._mouse_port())
        assert got == w, (cid, got, w)
        rate = h.ax.rate
        assert rate == (m65input.AMIGA_MOUSE_RATE if w[2] else m65input.MOUSE_RATE), (cid, rate)
    print('PASS set_core: ids 1-4 (4 = MEGA65 key map + Amiga mouse on port 1)')


class Spi:
    def __init__(self):
        self.inputs = []

    def xfer2(self, b):
        if b[0] == 0x30:
            self.inputs.append(list(b[1:]))
        return [0] * len(b)


def scripted_cursor():
    for cid in (1, 2, 3, 4):
        d = m65d.Daemon.__new__(m65d.Daemon)
        d.br = m65d.Bridge.__new__(m65d.Bridge)
        d.br.spi = Spi()
        d.inp = m65input.InputHub(m65d.KEYPOS if hasattr(m65d, 'KEYPOS') else {}, log=lambda *a: None)
        d.inp.set_core(cid)
        d.ctrl, d.ja, d.jb, d.cols = 0, 0, 0, [0] * 9
        d.input_dirty, d.pots_override, d.sent, d.lat = True, None, None, []
        d.lx, d.lx_retry, d.lx_kbd, d.core = None, 0.0, None, cid
        d.lx_core, d.lx_probed, d.lx_settle = None, False, 0.0
        d.keyq, d.key_until = [], 0.0
        for key, bit in (('UP', 0x10), ('LEFT', 0x20)):
            assert d.command('key ' + key + ' 50').startswith('ok')
            seen = []
            end = time.monotonic() + 0.3
            while time.monotonic() < end:
                d.run_keys(time.time())
                d.push_input()
                if d.br.spi.inputs:
                    seen.append(d.br.spi.inputs[-1])
                time.sleep(0.002)
            ctrl_or = 0
            cols_or = [0] * 9
            for s in seen:
                ctrl_or |= s[0]
                cols_or = [a | b for a, b in zip(cols_or, s[3:12])]
            if cid == 1:
                assert not ctrl_or & 0x30 and any(cols_or), (cid, key, ctrl_or, cols_or)
            else:
                assert ctrl_or & 0x30 == bit and not any(cols_or), (cid, key, ctrl_or, cols_or)
            assert d.lx is None
    print('PASS key UP / LEFT: dedicated keys on ids 2-4, SHIFT + cursor matrix on id 1')


def amiga_mode_not_on_4():
    h = m65input.InputHub({}, log=lambda *a: None)
    h.set_core(3)
    h.set_amiga_keyboard('mega65')
    h.set_core(4)
    codes = [c for c in m65input.KEYMAP if c not in m65input.CURSOR_UP_LEFT]
    bad = [c for c in codes if h._names(c) != m65input.KEYMAP[c]]
    assert not bad, bad[:5]
    assert h._m65_shifted is not None
    print('PASS Amiga MEGA65 keyboard mode: core id 4 keeps the MEGA65 key map (%d keys)' % len(codes))


if __name__ == '__main__':
    set_core_table()
    scripted_cursor()
    amiga_mode_not_on_4()
