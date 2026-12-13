"""m65cores.py -- the core registry of m65d: which cores `core NAME` starts and where each comes from.

The file (M65_CORES, default /root/m65/cores.conf; see cores.conf.example) has one core per line:

    NAME  ID  SOURCE  [@main|@list]  [TITLE ...]

  NAME    lower-case letters, digits, '_' (up to 16, starting with a letter); not slot1 / toggle
  ID      the core id its bitstream reports in the bridge's STATUS byte 52 (1..255)
  SOURCE  flash:0 | flash:1   a configuration flash slot (as before)
          jtag:/path/x.bit     a bitstream file, loaded into the FPGA over JTAG (rockchip/m65jtag.py)
  @main / @list   optional: where the browser viewer offers the core -- a button of its own (@main)
          or an entry of its "Other cores" list (@list); without it flash cores are buttons and JTAG
          cores are list entries (files written before the marker existed keep working)
  TITLE   shown by the browser viewer (default: NAME)

The two flash cores are always there, without the file too: mega65 (id 1) in slot 0 and the core
that M65_SLOT1 names in slot 1 (c64 2, amiga 3, x16 5).  A flash:N line may only repeat them (to give
a title); anything else in a flash line is reported and ignored.  JTAG cores come after them, in file
order; several may share an id (e.g. a test build of a core), but no name may be used twice.  A bad
line is reported and skipped; the rest of the file still counts.
"""
import os
import re

FLASH_IDS = {"mega65": 1, "c64": 2, "amiga": 3, "x16": 5}
TITLES = {"mega65": "MEGA65", "c64": "C64", "amiga": "Amiga", "x16": "X16"}
RESERVED = ("slot1", "toggle")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,15}$")
DEFAULT_PATH = "/root/m65/cores.conf"


MARKERS = {"@main": True, "@list": False}


class Core:
    def __init__(self, name, cid, source, where, title=None, main=None):
        self.name, self.id, self.source, self.where = name, cid, source, where
        self.title = title or TITLES.get(name, name)
        self.main = (source == "flash") if main is None else main     # a button of its own in the viewer

    @property
    def jtag(self):
        return self.source == "jtag"

    @property
    def src(self):
        """the SOURCE column as written: flash:0, flash:1, jtag:/path"""
        return "%s:%s" % (self.source, self.where)

    def __repr__(self):
        return "Core(%s, %d, %s, %r)" % (self.name, self.id, self.src, self.title)


def defaults(slot1):
    s1 = slot1 if slot1 in ("c64", "amiga", "x16") else "c64"
    return [Core("mega65", 1, "flash", 0), Core(s1, FLASH_IDS[s1], "flash", 1)]


def parse(text, slot1):
    """(list of Core, list of problems) from the file's text"""
    cores = defaults(slot1)
    problems = []
    by_name = {c.name: c for c in cores}
    for n, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        f = line.split()
        if len(f) < 3:
            problems.append("line %d: NAME ID SOURCE [TITLE] expected" % n)
            continue
        name, cid, src = f[0], f[1], f[2]
        main = MARKERS.get(f[3]) if len(f) > 3 else None
        title = " ".join(f[4:] if main is not None else f[3:]) or None
        if len(f) > 3 and f[3].startswith("@") and main is None:
            problems.append("line %d: marker %r is not @main or @list (taken as the title)" % (n, f[3]))
        if not NAME_RE.match(name) or name in RESERVED:
            problems.append("line %d: bad core name %r" % (n, name))
            continue
        try:
            cid = int(cid, 0)
            if not 1 <= cid <= 255:
                raise ValueError
        except ValueError:
            problems.append("line %d: core id %r is not 1..255" % (n, f[1]))
            continue
        kind, _, where = src.partition(":")
        if kind == "flash":
            slot = {"0": 0, "1": 1}.get(where)
            want = cores[slot] if slot is not None else None
            if want is None or want.name != name or want.id != cid:
                problems.append("line %d: %s %d %s ignored: flash slot %s holds %s (id %s; slot 1 from "
                                "M65_SLOT1)" % (n, name, cid, src, where, want.name if want else "?",
                                                want.id if want else "?"))
                continue
            if title:
                want.title = title
            if main is not None:
                want.main = main
            continue
        if kind != "jtag" or not where.startswith("/") or not where.endswith(".bit"):
            problems.append("line %d: source %r is not flash:0, flash:1 or jtag:/path/file.bit" % (n, src))
            continue
        if name in by_name:
            problems.append("line %d: core name %r used twice" % (n, name))
            continue
        c = Core(name, cid, "jtag", where, title, main)
        cores.append(c)
        by_name[name] = c
    return cores, problems


class Registry:
    """the file, re-read when it changes (mtime / size), so a new line is live without a restart"""

    def __init__(self, path=None, slot1=lambda: "c64", log=lambda m: None):
        self.path = path or os.environ.get("M65_CORES", DEFAULT_PATH)
        self.slot1 = slot1
        self.log = log
        self.stamp = None
        self.cores, self.problems = defaults(slot1()), []

    def refresh(self):
        try:
            st = os.stat(self.path)
            stamp = (st.st_mtime, st.st_size, self.slot1())
        except OSError:
            stamp = (None, None, self.slot1())
        if stamp == self.stamp:
            return self.cores
        self.stamp = stamp
        text = ""
        if stamp[0] is not None:
            try:
                text = open(self.path).read()
            except OSError as e:
                self.problems = ["%s: %s" % (self.path, e)]
        self.cores, self.problems = parse(text, self.slot1())
        for p in self.problems:
            self.log("m65d: cores.conf %s" % p)
        return self.cores

    def get(self, name):
        return next((c for c in self.refresh() if c.name == name), None)

    def jtag_cores(self):
        return [c for c in self.refresh() if c.jtag]

    def main_jtag(self):
        """the JTAG cores marked @main, in file order (Ctrl+Alt+F3, F4, ... at the module's keyboard)"""
        return [c for c in self.refresh() if c.jtag and c.main]
