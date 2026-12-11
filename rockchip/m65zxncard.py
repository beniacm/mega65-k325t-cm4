#!/usr/bin/env python3
"""m65zxncard.py -- file operations on the Next-compatible core's card (core id 6, next-k325t) for
m65d's control port, safe while that core runs.  The card is an image FILE on the module (m65io
serves it to core 6 only: M65_ZXN_IMAGE, default /root/m65/zxnext/card.img): an MBR with a FAT32
partition (types 0B / 0C), or a FAT32 file system from sector 0.  m65d command `zxncard <op> ...`:

  ls [dir] | df | get <path> | put <upload name> [dir] | rm <path> | mkdir <path>
  -- the same operations, paths, replies and upload directory (/run/m65/upload, RAM) as the X16's
  `x16card` (m65x16card.py, whose helpers this module uses); replies say "Next restarted" where the
  X16's say "X16 restarted".

Safety (as for the X16):
  * Writes (put / rm / mkdir) while core 6 runs: the machine is HELD IN RESET (INPUT ctrl b0 = the
    core's power-on reset) for the change, then released: the boot ROM loads the firmware again and
    the machine starts from its menu (the system keeps FAT state in RAM and would overwrite the change
    otherwise).  Before the change m65io's write counter (stats "wr=") must stand still for
    QUIET_S: a write the core had captured before the hold has been served by then; if it keeps
    moving the operation is refused ("busy") and the machine released.  While another core runs, no
    hold: the image is not served then.
  * After every write m65io gets SIGUSR1: it drops the FPGA's sector cache and re-reads the card's
    partition table.  mtools and m65io share the kernel's page cache of the image file.
  * Reads (ls / df / get) at any time: m65io's write counter before and after must agree, else the
    read is repeated (up to 3 times) or reported as "busy".
  * One upload directory in RAM, at most m65x16card.UPLOAD_MAX bytes; nothing but the image file is
    written persistently."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import m65x16card                            # helpers + x16part (FAT reader)
from m65x16card import x16part

ZXN_CORE_ID = 6
DEFAULT_IMAGE = "/root/m65/zxnext/card.img"
QUIET_S = 0.3                                # m65io's write counter unchanged this long under the hold
QUIET_MAX_S = 3.0


def image_path():
    return os.environ.get("M65_ZXN_IMAGE") or DEFAULT_IMAGE


def fs_offset(dev):
    """(first sector, sectors) of the FAT32 file system in the image: a FAT32 boot sector at sector 0
    (no partition table), else the first MBR entry of type 0B / 0C"""
    s0 = dev.read(0)
    if s0[510:512] == b"\x55\xAA" and s0[0] in (0xEB, 0xE9) and s0[82:90] == b"FAT32   ":
        return 0, dev.sectors
    for e in x16part.mbr_entries(s0):
        if e["type"] in (0x0B, 0x0C) and e["len"]:
            if e["start"] + e["len"] > dev.sectors:
                raise ValueError("MBR entry %d ends beyond the image" % e["n"])
            return e["start"], e["len"]
    raise ValueError("no FAT32 partition (type 0B / 0C) in the image")


def _notify_m65io():
    subprocess.run(["pkill", "-USR1", "-x", "m65io"])


class ZxnCard(m65x16card.X16Card):
    def __init__(self, card, hold, zxn_running, log=print, notify=_notify_m65io, stats=None):
        """card: the image file; hold(on): the machine's reset (INPUT ctrl b0); zxn_running(): core 6
        is configured (the image is served); notify(): tell m65io the image changed; stats(): m65io's
        counters as a dict (default: its stats file)"""
        super().__init__(card, hold, zxn_running, log)
        self.notify = notify
        self.stats = stats or m65x16card._stats

    def _fs(self):
        dev = x16part.Dev(self.card)
        try:
            off, length = fs_offset(dev)
            f = x16part.bpb(dev.read(off))
            x16part.check_fat32(f, "the Next card")
        except Exception:
            os.close(dev.fd)
            raise
        return dev, off, length

    def _consistent(self, fn):
        for _ in range(3):
            w0 = self.stats().get("wr")
            r = fn()
            if self.stats().get("wr") == w0:
                return r
            time.sleep(0.3)
        raise RuntimeError("busy: the Next is writing to its card")

    def _quiet(self):
        """m65io's write counter unchanged for QUIET_S (within QUIET_MAX_S)"""
        t0 = time.monotonic()
        w, since = self.stats().get("wr"), time.monotonic()
        while time.monotonic() - t0 < QUIET_MAX_S:
            time.sleep(0.05)
            w2 = self.stats().get("wr")
            if w2 != w:
                w, since = w2, time.monotonic()
            elif time.monotonic() - since >= QUIET_S:
                return True
        return False

    def _write(self, cmds):
        """mtools commands on the Next's FAT, with the machine held while core 6 runs"""
        dev, off, _ = self._fs()
        os.close(dev.fd)
        tgt = "%s@@%d" % (self.card, off * 512)
        env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
        running = self.x16_running()
        if running:
            self.hold(True)
            if not self._quiet():
                self.hold(False)
                raise RuntimeError("busy: the Next kept writing to its card")
        try:
            for c in cmds:
                r = subprocess.run([c[0], "-i", tgt] + c[1:], env=env, capture_output=True, text=True)
                if r.returncode:
                    raise RuntimeError("%s: %s" % (c[0], (r.stderr or r.stdout).strip()[:200]))
            os.sync()
        finally:
            self.notify()                    # drop the FPGA cache, re-read the table
            if running:
                time.sleep(0.2)
                self.hold(False)
        return running


def command(card, rest, hold, zxn_running, **kw):
    """m65d's `zxncard` command -> one reply line (rest: the command line after "zxncard")"""
    if not isinstance(rest, str):
        rest = " ".join(rest)
    zc = ZxnCard(card, hold, zxn_running, **kw)
    p = rest.strip().split(None, 1)
    op = p[0] if p else ""
    arg = p[1].strip() if len(p) > 1 else ""
    rs = "; Next restarted"
    try:
        if op == "ls":
            return "ok " + json.dumps(zc.ls(arg or "/"), separators=(",", ":"))
        if op == "df":
            return "ok " + json.dumps(zc.df(), separators=(",", ":"))
        if op == "get" and arg:
            lp, n, md5, name = zc.get(arg)
            return "ok %s %d %s %s" % (lp, n, md5, name)
        if op == "put" and arg:
            q = arg.split(None, 1)
            n, restarted = zc.put(q[0], q[1].strip() if len(q) > 1 else "/")
            return "ok put %s %d bytes%s" % (q[0], n, rs if restarted else "")
        if op == "rm" and arg:
            restarted, kind = zc.rm(arg)
            return "ok rm %s%s%s" % (arg, " (empty directory)" if kind == "directory" else "",
                                     rs if restarted else "")
        if op == "mkdir" and arg:
            return "ok mkdir %s%s" % (arg, rs if zc.mkdir(arg) else "")
        return "err zxncard ls [dir] | df | get <path> | put <upload name> [dir] | rm <path> | mkdir <path>"
    except (ValueError, RuntimeError, OSError) as e:
        return "err zxncard %s: %s" % (op, e)


def main(argv):
    """on the module, without m65d (core 6 must NOT be running: no hold is possible here):
         m65zxncard.py ls [dir] | df | get <path> | put <upload name> [dir] | rm <path> | mkdir <path>
       image: M65_ZXN_IMAGE (default /root/m65/zxnext/card.img)"""
    if len(argv) < 2:
        print(main.__doc__)
        return 1
    m65x16card.setup_dirs()
    if argv[1] in ("put", "rm", "mkdir") and m65x16card._stats().get("core") == str(ZXN_CORE_ID):
        print("err zxncard %s: core 6 runs (m65io stats core=6): use m65d's zxncard, which holds the "
              "machine" % argv[1])
        return 1
    r = command(image_path(), " ".join(argv[1:]), lambda on: None, lambda: False)
    print(r)
    return 0 if r.startswith("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
