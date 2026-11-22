#!/usr/bin/env python3
"""Tests of the shell's Machine and Kickstart choices (lxamiga/machine.py + the shell's menu items).

    AEXP=~/projects/mega65/aexp-lx python3 test_machine.py [-v]

The ROM files here are synthetic: a Kickstart header (magic, version, revision) followed by a byte
pattern -- never real ROM content.  Uses test_lxshell's Rig (Python model of the host master).
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_lxshell as T                 # noqa: E402
from test_lxshell import Rig, tmpdir, started, nav_to, menu_data   # noqa: E402
from lxamiga import m2m as hb            # noqa: E402
from lxamiga import machine as mc        # noqa: E402
from lxamiga import model as mdl         # noqa: E402
from lxcore import settings as st        # noqa: E402
from lxcore import display               # noqa: E402


def fake_rom(ver, rev, size=512 << 10, salt=0):
    """a synthetic ROM image: header + pattern (not a Kickstart)"""
    magic = 0x14 if size == 512 << 10 else 0x11
    head = bytes([0x11, magic, 0x4E, 0xF9, 0x00, 0xF8, 0x00, 0xD2, 0, 0, 0xFF, 0xFF,
                  ver >> 8, ver & 0xFF, rev >> 8, rev & 0xFF])
    body = bytes(((i * 13) + ver + rev + salt) & 0xFF for i in range(size - 16))
    return head + body


# the user's set on the Radxa rig (names and versions; content synthetic)
USER_ROMS = {'kick13.rom': (34, 5, 256 << 10), 'kick204.rom': (37, 175, 512 << 10),
             'kick31.rom': (40, 63, 512 << 10), 'kick40063.rom': (40, 63, 512 << 10),
             'kick40068.rom': (40, 68, 512 << 10)}

# the user's settings file on the rig (2026-11-22), the values that matter here
USER_VALUES = {"CHIPSET:AGA Chipset": 1, "CHIPSET:ECS Chipset": 0, "CHIPSET:OCS Chipset": 0,
               "CPU:68000 CPU": 0, "CPU:68020 CPU": 1, "FAST:128 MB Z3 (68020)": 0,
               "FAST:2 MB Fast RAM": 0, "FAST:4 MB Fast RAM": 0, "FAST:8 MB Fast RAM": 1,
               "FAST:No Fast RAM": 0, "IDE:IDE Hard Disk": 1, "MEM:1M Chip (ECS)": 1,
               "MEM:512K Chip only": 0, "MEM:512K+512K Slow": 0, "FILTER:No Filter": 1,
               "FILTER:Lanczos": 0, "HDMI:576p 50 Hz 4:3": 1, "HDMI:720p 50 Hz 16:9": 0,
               "shell:rtc": 0}


def put_roms(d, roms=USER_ROMS, link='kick40068.rom'):
    out = {}
    for name, (v, r, size) in roms.items():
        data = fake_rom(v, r, size, salt=len(name))
        with open(os.path.join(d, name), 'wb') as f:
            f.write(data)
        out[name] = data
    p = os.path.join(d, 'kick.rom')
    if os.path.lexists(p):
        os.remove(p)
    if link:
        os.symlink(link, p)
    return out


def rig(tmp, roms=USER_ROMS, link='kick40068.rom', values=None, menu=None):
    r = Rig(tmp, kick=False, menu=menu,
            settings=None if values is None else {'format': 1, 'menu_id': 'E6132EE0', 'values': values})
    r.roms = put_roms(r.dir, roms, link)
    return r


def bit(words, n):
    return words[n // 16] >> (n % 16) & 1


def cmenu():
    return json.loads(menu_data()[0])['c_menu']


def loaded(r, name):
    data = r.roms[name]
    return bytes(r.m.kick[:len(data)]) == data


def highlighted(r):
    rows = r.screen()
    return [rows[y] for y in range(36) if r.m.vram[1][y * 45 + 21] == display.SA_STD_INV]


def dimmed(r):
    rows = r.screen()
    return [rows[y][22:44].strip() for y in range(36) if r.m.vram[1][y * 45 + 21] == display.SA_DIM]


def text(r):
    return '\n'.join(r.screen())


def settings(r):
    return st.load(os.path.join(r.dir, 'amiga.settings'))


# --------------------------------------------------------------------------------------------- units

def test_rom_header_and_names():
    assert mc.rom_header(fake_rom(34, 5, 256 << 10)[:16], 256 << 10) == (34, 5)
    assert mc.rom_header(fake_rom(40, 68)[:16], 512 << 10) == (40, 68)
    assert mc.rom_header(fake_rom(40, 68)[:16], 256 << 10) is None           # $1114 in a 256 KB file
    assert mc.rom_header(fake_rom(34, 5, 256 << 10)[:16], 512 << 10) == (34, 5)  # doubled 1.3
    swapped = bytes(b for i in range(0, 16, 2) for b in (fake_rom(40, 68)[i + 1], fake_rom(40, 68)[i]))
    assert mc.rom_header(swapped, 512 << 10) is None
    assert mc.rom_header(b'AMIROMTYPE1' + bytes(5), 512 << 10) is None
    names = {(34, 5): '1.3', (33, 180): '1.2', (37, 175): '2.04', (37, 300): '2.05', (37, 350): '2.05',
             (39, 106): '3.0', (40, 63): '3.1', (40, 68): '3.1', (46, 143): '3.1.4', (47, 96): '3.2'}
    for vr, n in names.items():
        assert mc.kick_version_name(*vr) == n, (vr, n)
    r = mc.Rom('kick40068.rom', 512 << 10, (40, 68))
    assert r.version() == '3.1 (40.68)' and r.label(23) == ' 3.1 (40.68) kick40068'
    long = mc.Rom('Kickstart v3.1 rev 40.68 (1993)(Commodore)(A1200).rom', 512 << 10, (40, 68))
    assert len(long.label(23)) == 23 and long.label(23).endswith('~')


def test_scan_roms():
    with tmpdir() as tmp:
        put_roms(tmp)
        for name, size in (('kick_bad.rom', 1000), ('notkick.rom', 512 << 10), ('kick.adf', 901120)):
            with open(os.path.join(tmp, name), 'wb') as f:
                f.write(bytes(size))
        roms = mc.scan_roms(tmp)
        assert [r.name for r in roms] == ['kick13.rom', 'kick204.rom', 'kick31.rom', 'kick40063.rom',
                                          'kick40068.rom'], roms        # the symlink kick.rom: alias
        assert [r.version() for r in roms] == ['1.3 (34.5)', '2.04 (37.175)', '3.1 (40.63)',
                                               '3.1 (40.63)', '3.1 (40.68)']
        assert mc.link_target(tmp) == 'kick40068.rom'
        os.remove(os.path.join(tmp, 'kick.rom'))
        with open(os.path.join(tmp, 'kick.rom'), 'wb') as f:     # kick.rom as a file of its own
            f.write(fake_rom(39, 106))
        assert 'kick.rom' in [r.name for r in mc.scan_roms(tmp)] and mc.link_target(tmp) == 'kick.rom'
        os.remove(os.path.join(tmp, 'kick.rom'))
        os.symlink('gone.rom', os.path.join(tmp, 'kick.rom'))
        assert mc.link_target(tmp) is None


def test_resolve():
    roms = [mc.Rom(n, s, (v, r)) for n, (v, r, s) in USER_ROMS.items()]
    by = {n: r for n, r in ((r.name, r) for r in roms)}
    assert mc.resolve('a500', 'auto', roms) == (by['kick13.rom'], '')
    assert mc.resolve('a600', 'auto', roms) == (by['kick31.rom'], '')         # 40.63 (no 2.05 here)
    assert mc.resolve('a1200', 'auto', roms) == (by['kick40068.rom'], '')
    no13 = [r for r in roms if r.name != 'kick13.rom']
    assert mc.resolve('a500', 'auto', no13) == (by['kick204.rom'], 'no 1.3 ROM')
    only13 = [by['kick13.rom']]
    assert mc.resolve('a1200', 'auto', only13) == (by['kick13.rom'], 'no 3.1 (40.68) ROM')
    a600 = roms + [mc.Rom('kick37350.rom', 512 << 10, (37, 350))]
    assert mc.resolve('a600', 'auto', a600)[0].name == 'kick37350.rom'
    assert mc.resolve('custom', 'kick204.rom', roms) == (by['kick204.rom'], '')
    assert mc.resolve('custom', 'gone.rom', roms, 'AGA Chipset') == (by['kick40068.rom'], 'gone.rom missing')
    # Custom + Auto: by the chipset line
    assert mc.resolve('custom', 'auto', roms, 'OCS Chipset')[0].name == 'kick13.rom'
    assert mc.resolve('custom', 'auto', roms, 'AGA Chipset')[0].name == 'kick40068.rom'
    assert mc.resolve('a500', 'auto', []) == (None, 'no kick*.rom file')


def test_effective_and_settings_strings():
    with tmpdir() as tmp:
        put_roms(tmp)
        assert mc.effective({}, tmp) == ('custom', 'kick40068.rom')            # migration: as today
        assert mc.effective({'shell:machine': 'a500', 'shell:kickstart': 'auto'}, tmp) == ('a500', 'auto')
        assert mc.effective({'shell:machine': 'bogus'}, tmp) == ('custom', 'auto')
        os.remove(os.path.join(tmp, 'kick.rom'))
        assert mc.effective({}, tmp) == ('custom', 'auto')
        p = os.path.join(tmp, 'amiga.settings')
        st.save(p, {'CPU:68000 CPU': 1, 'shell:machine': 'a500', 'shell:kickstart': 'kick13.rom'}, 0xE6132EE0)
        with open(p) as f:
            raw = json.load(f)
        raw['values']['FILTER:junk'] = 'x'                     # a string outside "shell:": dropped
        with open(p, 'w') as f:
            json.dump(raw, f)
        assert st.load(p) == {'CPU:68000 CPU': 1, 'shell:machine': 'a500', 'shell:kickstart': 'kick13.rom'}
        # the shell before this change (its load) reads the same file without failing
        old = {k: int(v) for k, v in raw['values'].items() if v in (0, 1, True, False)}
        assert old == {'CPU:68000 CPU': 1}


def test_disabled_and_constrain():
    for data, mid, defaults in (menu_data(), T.harness_menu('AA719CD5')):
        mdef = hb.menu_from_m2m(json.loads(data), True, 45, [])
        txt = {n: mdef.items[n].text.strip() for n in range(len(mdef.items))}
        off = {txt[n] for n in mc.disabled(mdef, 'a500')}
        assert off >= {'AGA Chipset', '68020 CPU', '128 MB Z3 (68020)'} and not off & {
            'OCS Chipset', 'ECS Chipset', '1M Chip (ECS)', '8 MB Fast RAM', 'IDE Hard Disk'}, off
        if 'CPUFAST' in mdef.data['core_groups']:
            assert 'Fast 68020' in off and 'Fast 68020' not in {txt[n] for n in mc.disabled(mdef, 'a1200')}
        off1200 = {txt[n] for n in mc.disabled(mdef, 'a1200')}
        assert off1200 >= {'512K+512K Slow', '512K Chip only', '1M Chip (ECS)', 'OCS Chipset', 'ECS Chipset',
                           '68000 CPU', '2 MB Fast RAM'} and '128 MB Z3 (68020)' not in off1200
        assert {txt[n] for n in mc.disabled(mdef, 'a600')} >= {'512K+512K Slow', '512K Chip only', 'OCS Chipset',
                                                               'AGA Chipset', '68020 CPU', '128 MB Z3 (68020)'}
        assert mc.disabled(mdef, 'custom') == set()
        # a stored AGA + 68020 + Z3 under the A500: the A500's lines
        sel = st.selection_from_values(mdef, {'CHIPSET:AGA Chipset': 1, 'CPU:68020 CPU': 1,
                                              'FAST:128 MB Z3 (68020)': 1, 'IDE:IDE Hard Disk': 1})
        fixed = mc.constrain(mdef, sel, 'a500')
        assert sorted(fixed) == ['CHIPSET', 'CPU', 'FAST'], fixed
        on = {txt[n] for n in range(len(sel)) if sel[n] and mdef.items[n].cfm_bit is not None}
        assert {'OCS Chipset', '68000 CPU', 'No Fast RAM', 'IDE Hard Disk'} <= on
        assert mc.constrain(mdef, sel, 'a500') == []                            # stable
        # A1200: the memory radio is not used: never "corrected"
        sel = st.selection_from_values(mdef, {'CHIPSET:AGA Chipset': 1, 'CPU:68020 CPU': 1,
                                              'MEM:512K Chip only': 1})
        assert mc.constrain(mdef, sel, 'a1200') == []


def test_machine_defaults_all_exist():
    """every line a machine sets or allows is a line of the core's menu (catches a renamed item)"""
    mdef = hb.menu_from_m2m(json.loads(menu_data()[0]), True, 45, [])
    have = set(mc.sel_index(mdef))
    for m, d in mc.DEFAULTS.items():
        for g, v in d.items():
            if isinstance(v, str):
                assert (g, v) in have, (m, g, v)
    for m, rules in mc.ALLOWED.items():
        for g, allowed in rules.items():
            for v in allowed or ():
                assert (g, v) in have, (m, g, v)


# --------------------------------------------------------------------------------------------- shell

def test_migration_keeps_the_user_setup():
    """the user's file (no machine keys) + kick.rom -> kick40068.rom: the same CFM words and the
    same ROM as before; the menu shows Custom + 3.1 (40.68); closing it writes nothing"""
    with tmpdir() as tmp:
        r = started(rig(tmp, values=USER_VALUES))
        mdef = r.sh.mdef
        want = hb.cfm_words(mdef, st.selection_from_values(mdef, USER_VALUES))
        assert r.m.cfm == want and loaded(r, 'kick40068.rom')
        before = os.path.getmtime(os.path.join(r.dir, 'amiga.settings'))
        r.key(r.HELP)
        r.show('main menu, migrated')
        t = text(r)
        assert '| Machine: Custom       |' in t and '| Kickstart: 3.1 (40.68)|' in t, t
        assert '| RAM: 2M Chip (AGA)    |' in t
        assert dimmed(r) == []
        nav_to(r, 'Kickstart:')
        r.key(r.RETURN)
        r.show('Kickstart submenu')
        t = text(r)
        for line in ('| Auto (by machine)     |', '| 1.3 (34.5) kick13     |', '| 2.04 (37.175) kick204 |',
                     '| 3.1 (40.63) kick31    |', '| 3.1 (40.63) kick40063 |', '|*3.1 (40.68) kick40068 |',
                     '| Uses kick40068.rom    |'):
            assert line in t, (line, t)
        r.key(r.RUNSTOP)
        r.key(r.HELP)
        r.run(0.5)
        assert os.path.getmtime(os.path.join(r.dir, 'amiga.settings')) == before
        assert settings(r) == USER_VALUES


def choose_machine(r, name, confirm=True):
    r.key(r.HELP)
    nav_to(r, 'Machine:')
    r.key(r.RETURN)
    nav_to(r, ' ' + name + ' ')
    n0 = len(r.m.events)
    r.key(r.RETURN)
    r.show('confirm %s' % name)
    shown = text(r)
    r.key(r.RETURN if confirm else r.RUNSTOP)
    r.run(1.0)
    return shown, r.m.events[n0:]


def close(r):
    r.key(r.RUNSTOP)
    r.key(r.HELP)
    r.run(0.5)


def test_choose_a500():
    with tmpdir() as tmp:
        r = started(rig(tmp, values=USER_VALUES))
        shown, ev = choose_machine(r, 'Amiga 500')
        for line in ('Switch to the Amiga 500?', 'Chipset:  OCS Chipset', 'CPU:      68000 CPU',
                     'Memory:   512K+512K Slow', 'Fast RAM: No Fast RAM', 'IDE:      off',
                     'Kickstart: 1.3 (34.5) kick13.rom', 'RETURN = switch'):
            assert line in shown, (line, shown)
        assert [e[0] for e in ev] == ['hold', 'release'], ev            # one cold boot, ROM while held
        c = cmenu()
        w = r.m.cfm
        assert bit(w, c['CHIPSET_OCS']) and not bit(w, c['CHIPSET_AGA']) and not bit(w, c['CPU_68020'])
        assert bit(w, c['FAST_NONE']) and not bit(w, c['FAST_8M']) and not bit(w, c['IDE'])
        assert not bit(w, c['MEM_CHIP1M']) and not bit(w, c['MEM_CHIP512'])  # 512K + 512K slow
        assert loaded(r, 'kick13.rom') and r.m.kick[1] == 0x11
        assert not r.m.held()
        r.show('machine submenu after the switch')
        assert '|*Amiga 500' in text(r)
        r.key(r.RUNSTOP)
        t = text(r)
        assert '| Machine: Amiga 500    |' in t and '| Kickstart: Auto 1.3   |' in t, t
        # RAM submenu: the A500's lines only; the cursor never lands on a greyed line
        nav_to(r, 'RAM:')
        r.key(r.RETURN)
        r.show('RAM submenu under the A500')
        assert set(dimmed(r)) == {'AGA Chipset', '128 MB Z3 (68020)', '68020 CPU'}, dimmed(r)
        for _ in range(25):
            h = highlighted(r)
            assert h and not any(x in h[0] for x in ('AGA', 'Z3', '68020')), h
            r.key(r.DOWN)
        close(r)
        v = settings(r)
        assert v['shell:machine'] == 'a500' and v['shell:kickstart'] == 'auto'
        assert v['CHIPSET:OCS Chipset'] == 1 and v['IDE:IDE Hard Disk'] == 0
        assert v['FILTER:No Filter'] == 1 and v['HDMI:576p 50 Hz 4:3'] == 1    # the rest untouched
        # a cold start with this file: the A500 and Kickstart 1.3 at the first release
        r2 = Rig(tmp, kick=False, model=mdl.ModelMaster(menu_id=menu_data()[1], defaults=menu_data()[2]))
        r2.roms = r.roms
        started(r2)
        rel = [e for e in r2.m.events if e[0] == 'release'][0][1]
        assert rel == w and loaded(r2, 'kick13.rom')
        assert not [e for e in r2.m.events if e[0] == 'kick_while_running']


def test_cancel_changes_nothing():
    with tmpdir() as tmp:
        r = started(rig(tmp, values=USER_VALUES))
        cfm = list(r.m.cfm)
        shown, ev = choose_machine(r, 'Amiga 600', confirm=False)
        assert 'Switch to the Amiga 600?' in shown and 'Kickstart: 3.1 (40.63) kick31.rom' in shown, shown
        assert ev == [] and r.m.cfm == cfm and loaded(r, 'kick40068.rom')
        assert '|*Custom' in text(r) and '| Amiga 600' in text(r)
        close(r)
        assert 'shell:machine' not in settings(r)


def test_a1200_and_custom():
    with tmpdir() as tmp:
        r = started(rig(tmp, values=USER_VALUES))
        shown, ev = choose_machine(r, 'Amiga 1200')
        assert 'Memory:   2M Chip (AGA)' in shown and 'IDE:      on' in shown
        assert [e[0] for e in ev] == ['hold', 'release'] and loaded(r, 'kick40068.rom')
        c = cmenu()
        assert bit(r.m.cfm, c['FAST_NONE']) and bit(r.m.cfm, c['CPU_68020']) and bit(r.m.cfm, c['IDE'])
        r.key(r.RUNSTOP)
        nav_to(r, 'RAM:')
        r.key(r.RETURN)
        r.show('RAM submenu under the A1200')
        assert set(dimmed(r)) == {'512K+512K Slow', '512K Chip only', '1M Chip (ECS)', 'OCS Chipset',
                                  'ECS Chipset', '2 MB Fast RAM', '68000 CPU'}, dimmed(r)
        nav_to(r, '128 MB Z3')                                  # allowed for the A1200
        n0 = len(r.m.events)
        r.key(r.RETURN)
        assert [e[0] for e in r.m.events[n0:]] == ['hold', 'release'] and bit(r.m.cfm, c['FAST_Z3'])
        r.key(r.RUNSTOP)
        # Custom: no restart, every line free, the Kickstart pinned to what runs
        nav_to(r, 'Machine:')
        r.key(r.RETURN)
        nav_to(r, 'Custom')
        n0 = len(r.m.events)
        r.key(r.RETURN)
        assert r.m.events[n0:] == []
        r.key(r.RUNSTOP)
        assert '| Kickstart: 3.1 (40.68)|' in text(r)
        nav_to(r, 'RAM:')
        r.key(r.RETURN)
        assert dimmed(r) == []
        close(r)
        v = settings(r)
        assert v['shell:machine'] == 'custom' and v['shell:kickstart'] == 'kick40068.rom'
        assert v['FAST:128 MB Z3 (68020)'] == 1


def test_choose_kickstart_and_auto_follow():
    with tmpdir() as tmp:
        r = started(rig(tmp, values=USER_VALUES))
        r.key(r.HELP)
        nav_to(r, 'Kickstart:')
        r.key(r.RETURN)
        nav_to(r, '2.04 (37.175)')
        n0 = len(r.m.events)
        r.key(r.RETURN)
        r.show('confirm Kickstart')
        assert 'Load Kickstart 2.04 (37.175)?' in text(r) and 'File: kick204.rom' in text(r)
        r.key(r.RETURN)
        r.run(1.0)
        assert [e[0] for e in r.m.events[n0:]] == ['hold', 'release'] and loaded(r, 'kick204.rom')
        # the same ROM again through Auto? Custom + Auto + AGA = 40.68: a change, confirmed
        nav_to(r, 'Auto (by machine)')
        r.key(r.RETURN)
        assert '(Auto for the Amiga 1200)' in text(r), text(r)
        r.key(r.RETURN)
        r.run(1.0)
        assert loaded(r, 'kick40068.rom')
        r.key(r.RUNSTOP)
        assert '| Kickstart: Auto 3.1   |' in text(r)
        # Custom + Auto: the chipset line to OCS loads the A500's ROM in the same cold boot
        nav_to(r, 'RAM:')
        r.key(r.RETURN)
        nav_to(r, 'OCS Chipset')
        n0 = len(r.m.events)
        r.key(r.RETURN)
        r.run(1.0)
        assert [e[0] for e in r.m.events[n0:]] == ['hold', 'release'] and loaded(r, 'kick13.rom')
        # a ROM chosen that is the loaded one: stored, no restart, no question
        r.key(r.RUNSTOP)
        nav_to(r, 'Kickstart:')
        r.key(r.RETURN)
        nav_to(r, '1.3 (34.5)')
        n0 = len(r.m.events)
        r.key(r.RETURN)
        assert r.m.events[n0:] == [] and '|*1.3 (34.5) kick13' in text(r)
        close(r)
        assert settings(r)['shell:kickstart'] == 'kick13.rom'
        assert not [e for e in r.m.events if e[0] == 'kick_while_running']


def test_missing_machine_rom_falls_back():
    roms = {k: v for k, v in USER_ROMS.items() if k != 'kick13.rom'}
    with tmpdir() as tmp:
        r = started(rig(tmp, roms=roms, values=USER_VALUES))
        shown, ev = choose_machine(r, 'Amiga 500')
        assert 'Kickstart: 2.04 (37.175) kick204.rom' in shown and '(no 1.3 ROM found)' in shown, shown
        assert loaded(r, 'kick204.rom')
        r.key(r.RUNSTOP)
        assert '| Kickstart: Auto 2.04! |' in text(r), text(r)
        nav_to(r, 'Kickstart:')
        r.key(r.RETURN)
        r.show('Kickstart submenu, no 1.3')
        assert '| Uses kick204.rom      |' in text(r) and '| (no 1.3 ROM)          |' in text(r)
        close(r)
    # the chosen file removed while off: the start falls back and says why in the log
    with tmpdir() as tmp:
        vals = dict(USER_VALUES, **{'shell:machine': 'custom', 'shell:kickstart': 'kick99.rom'})
        r = started(rig(tmp, values=vals))
        assert loaded(r, 'kick40068.rom')
        assert any('kick99.rom missing' in l for l in r.logs), r.logs


def test_new_rom_appears_in_the_menu():
    with tmpdir() as tmp:
        r = started(rig(tmp, values=USER_VALUES))
        r.key(r.HELP)
        r.key(r.HELP)
        r.run(0.5)
        with open(os.path.join(r.dir, 'kick37350.rom'), 'wb') as f:
            f.write(fake_rom(37, 350))
        r.key(r.HELP)
        nav_to(r, 'Kickstart:')
        r.key(r.RETURN)
        assert '| 2.05 (37.350) kick373~|' in text(r), text(r)
        close(r)


def test_no_settings_no_rom_link():
    """a new install: no settings, no kick.rom, the user's ROM files: Custom + Auto = by the
    factory chipset (OCS): Kickstart 1.3"""
    with tmpdir() as tmp:
        r = started(rig(tmp, link=None))
        assert loaded(r, 'kick13.rom')
        r.key(r.HELP)
        assert '| Machine: Custom       |' in text(r) and '| Kickstart: Auto 1.3   |' in text(r)
        close(r)


def test_constrained_file_at_start():
    """a file that says A500 but holds AGA (edited by hand): the start sets the A500's lines"""
    with tmpdir() as tmp:
        vals = dict(USER_VALUES, **{'shell:machine': 'a500', 'shell:kickstart': 'auto'})
        r = started(rig(tmp, values=vals))
        c = cmenu()
        assert bit(r.m.cfm, c['CHIPSET_OCS']) and not bit(r.m.cfm, c['CPU_68020'])
        assert bit(r.m.cfm, c['FAST_8M']) and bit(r.m.cfm, c['IDE'])   # A500 lines: kept
        assert bit(r.m.cfm, c['MEM_CHIP1M'])                 # 1M chip is an A500 line (ECS Agnus)
        assert loaded(r, 'kick13.rom')
        assert any('does not have' in l for l in r.logs), r.logs


def test_long_press_reloads_the_machine_rom():
    with tmpdir() as tmp:
        vals = dict(USER_VALUES, **{'shell:machine': 'a500', 'shell:kickstart': 'auto'})
        r = started(rig(tmp, values=vals))
        r.m.kick[:16] = bytes(16)
        r.m.long_press(held_ms=1500)
        r.run(4.0)
        assert not r.m.held() and loaded(r, 'kick13.rom')


def test_adopt_knows_the_loaded_rom():
    with tmpdir() as tmp:
        r = started(rig(tmp, values=USER_VALUES))
        st_ = json.load(open(r.state))
        assert st_['kick'] == 'kick40068.rom'
        r2 = Rig(tmp, kick=False, model=r.m)
        r2.roms = r.roms
        started(r2)
        assert r2.sh.kick_loaded == 'kick40068.rom'
        assert [e for e in r.m.events if e[0] == 'release'].__len__() == 1      # adopted, not restarted


if __name__ == '__main__':
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith('test_') and callable(f)]
    bad = 0
    for n, f in tests:
        try:
            f()
            print('PASS', n)
        except Exception:
            bad += 1
            import traceback
            print('FAIL', n)
            traceback.print_exc()
    print('%d/%d passed' % (len(tests) - bad, len(tests)))
    sys.exit(1 if bad else 0)
