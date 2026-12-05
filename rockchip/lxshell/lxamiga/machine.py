"""lxamiga/machine.py -- the shell's MACHINE and KICKSTART choices (no core change: the machine is a set
of the core's own menu lines, the Kickstart a file the shell loads into device 0x0100).

Machine: "Amiga 500", "Amiga 600", "Amiga 1200" or "Custom".  A machine sets chipset, CPU, memory,
IDE and the Kickstart to its defaults in one step and greys out the core lines that do not belong to it
(ALLOWED); "Custom" leaves every line free (the menu as it was before).
Kickstart: "Auto (by machine)" or one of the ROM files in the Amiga directory (kick*.rom, 256 or 512 KB),
each shown with the version from its header.  Auto picks the machine's ROM from the files present
(PREFER); a missing one falls back to the nearest ROM that exists, and the menu says so.

Stored in amiga.settings as two string values (lxcore.settings keeps "shell:" strings):
    "shell:machine": "a500" | "a600" | "a1200" | "custom"
    "shell:kickstart": "auto" | "<file name>"
A file without them (every file written before this) = Custom with the Kickstart that kick.rom is
today (the symlink's target, or kick.rom itself): nothing changes for an existing setup until the
user picks a machine or a Kickstart.  ROM files are the user's own dumps: never bundled or copied.
"""

import os

KICK_SIZES = (256 << 10, 512 << 10)
LINK = 'kick.rom'                       # the old fixed name (tools may still point it somewhere)
K_MACHINE, K_KICK = 'shell:machine', 'shell:kickstart'
AUTO, CUSTOM = 'auto', 'custom'
MAX_ROMS = 12                           # ROM lines in the Kickstart submenu (the window has 28 rows)

# (id, menu text); the order of the menu
MACHINES = (('a500', 'Amiga 500'), ('a600', 'Amiga 600'), ('a1200', 'Amiga 1200'), (CUSTOM, 'Custom'))
MACHINE_TEXT = dict(MACHINES)

# what a machine sets, by core group and item text (the .menu file's lines); IDE / CPUFAST are toggles
DEFAULTS = {
    'a500': {'CHIPSET': 'OCS Chipset', 'CPU': '68000 CPU', 'MEM': '512K+512K Slow',
             'FAST': 'No Fast RAM', 'IDE': False, 'CPUFAST': False},
    'a600': {'CHIPSET': 'ECS Chipset', 'CPU': '68000 CPU', 'MEM': '1M Chip (ECS)',
             'FAST': 'No Fast RAM', 'IDE': True, 'CPUFAST': False},
    # AGA: the core runs 2 MB chip RAM and no slow RAM whatever the memory radio says (the RAM summary
    # shows "2M Chip (AGA)"); 1M is set so a build without the chip cache falls back to the largest
    'a1200': {'CHIPSET': 'AGA Chipset', 'CPU': '68020 CPU', 'MEM': '1M Chip (ECS)',
              'FAST': 'No Fast RAM', 'IDE': True, 'CPUFAST': False},
}
# the lines a machine offers (radio groups: the allowed texts; a toggle: None = free, False = forced
# off).  A group not named here is free.  IDE is free everywhere (a disk, not the machine).
ALLOWED = {
    # A500: OCS or ECS Agnus/Denise (both shipped); 512K chip, +512K slow (A501), or 1M chip (ECS
    # Agnus 8372A: the core switches to ECS with it); Zorro II fast RAM 2 / 4 / 8 MB (A590 / sidecar)
    'a500': {'CHIPSET': ('OCS Chipset', 'ECS Chipset'), 'CPU': ('68000 CPU',),
             'MEM': ('512K+512K Slow', '512K Chip only', '1M Chip (ECS)'),
             'FAST': ('No Fast RAM', '2 MB Fast RAM', '4 MB Fast RAM', '8 MB Fast RAM'),
             'CPUFAST': False},
    # A600: ECS, 1 MB chip (the core has no 2 MB chip RAM without AGA), no slow RAM; fast RAM as from
    # PCMCIA / trapdoor cards (2 / 4 MB) or an 8 MB board
    'a600': {'CHIPSET': ('ECS Chipset',), 'CPU': ('68000 CPU',), 'MEM': ('1M Chip (ECS)',),
             'FAST': ('No Fast RAM', '2 MB Fast RAM', '4 MB Fast RAM', '8 MB Fast RAM'),
             'CPUFAST': False},
    # A1200: AGA, 68020, 2 MB chip (fixed by the core: the memory radio is not used); trapdoor fast
    # RAM 4 / 8 MB, or the 128 MB Zorro III option of the 68020
    'a1200': {'CHIPSET': ('AGA Chipset',), 'CPU': ('68020 CPU',), 'MEM': (),
              'FAST': ('No Fast RAM', '4 MB Fast RAM', '8 MB Fast RAM', '128 MB Z3 (68020)')},
}

# Auto: the machine's Kickstart, best first: (version, revision or None = any revision, own).  own =
# a ROM the machine shipped with; any other pick (a later entry, or after the list any valid ROM,
# NEWEST_FIRST) is a fallback and the menu says that the machine's own ROM is missing.  (3.1.4 / 3.2
# builds for different machines carry the same version: they cannot be told apart by the header.)
PREFER = {
    'a500': ((34, None, True), (33, None, True), (37, 175, False), (40, 63, False)),
    'a600': ((37, 'a600', True), (40, 63, True), (37, None, False)),
    'a1200': ((40, 68, True), (39, 106, True), (47, None, False), (46, None, False)),
}
WANTED = {'a500': '1.3', 'a600': '2.05 / 3.1 (40.63)', 'a1200': '3.1 (40.68)'}
NEWEST_FIRST = {'a500': False, 'a600': True, 'a1200': True}
# Custom + Auto: the machine the chipset line stands for
BY_CHIPSET = {'OCS Chipset': 'a500', 'ECS Chipset': 'a600', 'AGA Chipset': 'a1200'}


# ------------------------------------------------------------------------------------- ROM files
def kick_version_name(ver, rev):
    """the Kickstart release a ROM header's version / revision stands for"""
    if ver == 37:
        return '2.05' if rev >= 299 else '2.04'
    return {30: '1.0', 31: '1.1', 32: '1.1', 33: '1.2', 34: '1.3', 35: '1.3', 36: '2.0', 39: '3.0',
            40: '3.1', 45: '3.9', 46: '3.1.4', 47: '3.2'}.get(ver, 'V%d' % ver)


def rom_header(head, size):
    """(version, revision) from the first 16 bytes of a Kickstart, or None (not a Kickstart header:
    byte-swapped, encrypted, or no ROM).  $1111 4EF9 = 256 KB ROM, $1114 4EF9 = 512 KB (the core
    reads the size from byte 1); a 256 KB ROM doubled to 512 KB keeps $1111 and runs mirrored."""
    if len(head) < 16 or head[0] != 0x11 or head[1] not in (0x11, 0x14) or head[2:4] != b'\x4e\xf9':
        return None
    if head[1] == 0x14 and size != 512 << 10:
        return None
    return head[12] << 8 | head[13], head[14] << 8 | head[15]


class Rom:
    def __init__(self, name, size, vr):
        self.name, self.size, self.vr = name, size, vr

    @property
    def stem(self):
        return self.name[:-4] if self.name.lower().endswith('.rom') else self.name

    def version(self):
        """'1.3 (34.5)', or '?' for a file without a Kickstart header"""
        if self.vr is None:
            return '?'
        return '%s (%d.%d)' % (kick_version_name(*self.vr), self.vr[0], self.vr[1])

    def short(self):
        return '?' if self.vr is None else kick_version_name(*self.vr)

    def label(self, width):
        """the menu line: ' 3.1 (40.68) kick40068', the file name cut to fit"""
        t = ' %s %s' % (self.version(), self.stem)
        return t if len(t) <= width else t[:width - 1] + '~'

    def __repr__(self):
        return 'Rom(%r, %s)' % (self.name, self.version())


def is_kick_name(name):
    low = name.lower()
    return low.startswith('kick') and low.endswith('.rom')


def scan_roms(d):
    """the ROM files of the Amiga directory, by name; kick.rom only when it is a file of its own (a
    symlink is an alias of a listed file).  Reads 16 bytes of each, nothing else."""
    out = []
    try:
        names = sorted(os.listdir(d), key=lambda n: (n.lower(), n))
    except OSError:
        return out
    for n in names:
        if not is_kick_name(n):
            continue
        p = os.path.join(d, n)
        if n == LINK and os.path.islink(p):
            continue
        try:
            if not os.path.isfile(p):
                continue
            size = os.path.getsize(p)
            if size not in KICK_SIZES:
                continue
            with open(p, 'rb') as f:
                head = f.read(16)
        except OSError:
            continue
        out.append(Rom(n, size, rom_header(head, size)))
    return out


def link_target(d):
    """what kick.rom is today: the name of the listed file it points to, 'kick.rom' for a file of its
    own, or None (missing / dangling / pointing outside the directory)"""
    p = os.path.join(d, LINK)
    if os.path.islink(p):
        t = os.readlink(p)
        if os.path.dirname(t) in ('', '.', d) or os.path.dirname(os.path.abspath(os.path.join(d, t))) \
                == os.path.abspath(d):
            name = os.path.basename(t)
            if os.path.isfile(os.path.join(d, name)) and name != LINK:
                return name
        return None
    return LINK if os.path.isfile(p) else None


# ------------------------------------------------------------------------------------- choices
def effective(values, d):
    """(machine, kickstart) in effect for stored values; a file without the keys = Custom + what
    kick.rom is today (or Auto when there is no kick.rom)"""
    m = values.get(K_MACHINE)
    if m not in MACHINE_TEXT:
        m = CUSTOM
    k = values.get(K_KICK)
    if not isinstance(k, str) or not k:
        k = link_target(d) if K_MACHINE not in values else None
        k = k or AUTO
    return m, k


def auto_machine(machine, chipset_text):
    if machine != CUSTOM:
        return machine
    return BY_CHIPSET.get(chipset_text, 'a500')


def pick_auto(machine, roms):
    """(Rom or None, exact): the machine's Kickstart among roms; exact = False for a fallback"""
    valid = [r for r in roms if r.vr is not None]
    for ver, rev, own in PREFER[machine]:
        for r in valid:
            if r.vr[0] != ver:
                continue
            if rev is None or (rev == 'a600' and r.vr[1] >= 299) or r.vr[1] == rev:
                return r, own
    if valid:
        order = sorted(valid, key=lambda r: r.vr, reverse=NEWEST_FIRST[machine])
        return order[0], False
    return (roms[0] if roms else None), False


def resolve(machine, kick, roms, chipset_text=None):
    """the ROM to load: (Rom or None, note).  note = '' when it is what was asked for, else a short
    explanation for the menu and the log (missing machine ROM, missing chosen file)"""
    by_name = {r.name: r for r in roms}
    if kick != AUTO:
        if kick in by_name:
            return by_name[kick], ''
        am = auto_machine(machine, chipset_text)
        r, _ = pick_auto(am, roms)
        return r, ('%s missing' % kick) if r else ('%s missing, no ROM' % kick)
    am = auto_machine(machine, chipset_text)
    r, exact = pick_auto(am, roms)
    if r is None:
        return None, 'no kick*.rom file'
    if exact:
        return r, ''
    return r, 'no %s ROM' % WANTED[am]


def sel_index(mdef):
    """{(group name, item text): item index} of the core's radio / toggle lines"""
    names = mdef.core_groups
    out = {}
    for n, it in enumerate(mdef.items):
        if it.cfm_bit is None or it.g not in names:
            continue
        out[(names[it.g], it.text.strip())] = n
    return out


def group_members(mdef, gname):
    gid = mdef.data['core_groups'].get(gname)
    return [n for n, it in enumerate(mdef.items) if it.cfm_bit is not None and it.g == gid]


def apply_defaults(mdef, sel, machine):
    """the machine's lines into the selection (in place); groups the menu lacks are skipped"""
    idx = sel_index(mdef)
    for g, v in DEFAULTS.get(machine, {}).items():
        members = group_members(mdef, g)
        if not members:
            continue
        if isinstance(v, bool):                  # a toggle
            for n in members:
                sel[n] = v
            continue
        n = idx.get((g, v))
        if n is None:
            continue
        for k in members:
            sel[k] = k == n
    return sel


def disabled(mdef, machine):
    """item indices the machine greys out"""
    out = set()
    rules = ALLOWED.get(machine)
    if not rules:
        return out
    for g, allowed in rules.items():
        for n in group_members(mdef, g):
            it = mdef.items[n]
            if allowed is False or (allowed is not None and it.text.strip() not in allowed):
                out.add(n)
    return out


def constrain(mdef, sel, machine):
    """a stored selection made to fit the machine (a hand-edited or older file): a greyed choice is
    replaced by the machine's default for that group, a greyed toggle goes off.  Returns the list of
    corrected groups (for the log)."""
    off = disabled(mdef, machine)
    fixed = []
    want = apply_defaults(mdef, list(sel), machine)
    for g, allowed in ALLOWED.get(machine, {}).items():
        members = group_members(mdef, g)
        if allowed == ():                       # a line the machine does not use (A1200 memory radio)
            continue
        if any(sel[n] and n in off for n in members) or (members and not any(sel[n] for n in members)
                                                          and not mdef.items[members[0]].single):
            if mdef.items[members[0]].single:
                for n in members:
                    sel[n] = False
            else:
                for n in members:
                    sel[n] = want[n]
            fixed.append(g)
    return fixed


def chipset_text(mdef, sel):
    for n in group_members(mdef, 'CHIPSET'):
        if sel[n]:
            return mdef.items[n].text.strip()
    return None


def describe(mdef, sel):
    """one line per hardware group for the confirmation screen"""
    lines = []
    for g, label in (('CHIPSET', 'Chipset'), ('CPU', 'CPU'), ('MEM', 'Memory'), ('FAST', 'Fast RAM')):
        on = [mdef.items[n].text.strip() for n in group_members(mdef, g) if sel[n]]
        if on:
            t = on[0]
            if g == 'MEM' and chipset_text(mdef, sel) == 'AGA Chipset':
                t = '2M Chip (AGA)'
            lines.append('%-9s %s' % (label + ':', t))
    ide = group_members(mdef, 'IDE')
    if ide:
        lines.append('%-9s %s' % ('IDE:', 'on' if sel[ide[0]] else 'off'))
    return lines
