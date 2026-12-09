#!/usr/bin/env python3
"""test_m65zxncard.py -- the Next card tool (m65zxncard.py) on a scratch image, on the PC.

  python3 rockchip/test_m65zxncard.py WORKDIR [--control NAME]

Builds a 64 MB image in WORKDIR (MBR, FAT32 partition at sector 2048, mkfs.fat) and a second one with
the FAT32 file system from sector 0; m65x16card's upload directories are redirected into WORKDIR.  A
fake m65io stats function and fake hold / notify record what the tool does.  Checks:
  C1 put / ls / get round trip (md5), the name as on the card; put into a subdirectory made by mkdir
  C2 core 6 running: hold(True) before the change, m65io notified, hold(False) after; reply "Next
     restarted"; not running: no hold
  C3 the Next keeps writing (stats wr= moving under the hold): refused "busy", image unchanged,
     machine released
  C4 rm of a non-empty directory refused; rm of a file, then of the empty directory
  C5 a superfloppy image (FAT32 at sector 0) is found; an image without FAT32: an error, no write
  C6 a read while the counter moves every time: "busy"
Controls (--control): wrong_offset (the partition is assumed at sector 0) -> C1 fails;
no_hold (writes without the hold) -> C2 fails; no_quiet (no busy check) -> C3 fails.
Exit 0 = all checks as required."""
import hashlib, json, os, shutil, struct, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import m65x16card
import m65zxncard

args = sys.argv[1:]
control = None
if "--control" in args:
    i = args.index("--control")
    control = args[i + 1]
    del args[i:i + 2]
W = os.path.abspath(args[0])
shutil.rmtree(W, ignore_errors=True)
os.makedirs(W)
m65x16card.UPLOAD = os.path.join(W, "upload")
m65x16card.UPLOAD_OUT = os.path.join(W, "upload", "out")
m65x16card.setup_dirs()

if control == "wrong_offset":
    m65zxncard.fs_offset = lambda dev: (0, dev.sectors)
if control == "no_hold":
    m65zxncard.ZxnCard._write_orig = m65zxncard.ZxnCard._write

    def _nohold(self, cmds):
        h = self.hold
        self.hold = lambda on: None
        try:
            return m65zxncard.ZxnCard._write_orig(self, cmds)
        finally:
            self.hold = h
    m65zxncard.ZxnCard._write = _nohold
if control == "no_quiet":
    m65zxncard.ZxnCard._quiet = lambda self: True

fails = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def mkimage(path, mb, partitioned):
    size = mb * 1024 * 1024
    part = path + ".part"
    psize = size - (2048 * 512 if partitioned else 0)
    with open(part, "wb") as f:
        f.truncate(psize)
    subprocess.run(["mkfs.fat", "-F", "32", "-s", "1", "-n", "NEXTCARD", part], check=True,
                   stdout=subprocess.DEVNULL)
    with open(path, "wb") as o:
        if partitioned:
            mbr = bytearray(512)
            mbr[446:462] = struct.pack("<BBBBBBBBII", 0, 0, 0, 0, 0x0C, 0, 0, 0, 2048, psize // 512)
            mbr[510:512] = b"\x55\xAA"
            o.write(bytes(mbr) + bytes(2047 * 512))
        o.write(open(part, "rb").read())
    os.remove(part)


class Rig:
    def __init__(self, running, moving=False):
        self.running, self.moving, self.wr, self.log = running, moving, 0, []

    def hold(self, on):
        self.log.append("hold%d" % on)

    def notify(self):
        self.log.append("notify")

    def stats(self):
        if self.moving and "hold1" in self.log and "hold0" not in self.log[self.log.index("hold1"):]:
            self.wr += 1                     # the Next writes while held (a stuck write)
        if self.moving == "always":
            self.wr += 1
        return {"wr": str(self.wr)}


def cmd(img, rig, line):
    return m65zxncard.command(img, line, rig.hold, lambda: rig.running, notify=rig.notify, stats=rig.stats)


def upload(name, data):
    with open(os.path.join(m65x16card.UPLOAD, name), "wb") as f:
        f.write(data)


img = os.path.join(W, "card.img")
mkimage(img, 64, True)
payload = bytes(range(256)) * 300 + b"tail"

# C1 round trip (not running)
rig = Rig(False)
upload("game.nex", payload)
r = cmd(img, rig, "put game.nex")
check(r.startswith("ok put game.nex %d bytes" % len(payload)) and "restarted" not in r, "C1 put: " + r)
r = cmd(img, rig, "ls")
ents = json.loads(r[3:])["entries"] if r.startswith("ok ") else []
check(any(e["name"].lower() == "game.nex" and e["size"] == len(payload) for e in ents), "C1 ls shows game.nex: " + r[:120])
r = cmd(img, rig, "get game.nex")
ok = r.startswith("ok ") and r.split()[3] == hashlib.md5(payload).hexdigest()
check(ok, "C1 get md5: " + r[:120])
r = cmd(img, rig, "mkdir games")
check(r.startswith("ok mkdir games"), "C1 mkdir: " + r)
upload("x.tap", b"tape" * 100)
r = cmd(img, rig, "put x.tap games")
r2 = cmd(img, rig, "ls games")
check(r.startswith("ok put") and r2.startswith("ok ") and "x.tap" in r2.lower(), "C1 put into games: " + r2[:120])
check("hold1" not in rig.log and rig.log.count("notify") >= 3, "C1 not running: no hold, m65io notified (%s)" % rig.log)

# C2 running: hold around the change
rig = Rig(True)
upload("b.bas", b"10 PRINT 1\n")
r = cmd(img, rig, "put b.bas")
check(r.endswith("; Next restarted"), "C2 reply: " + r)
check(rig.log == ["hold1", "notify", "hold0"], "C2 hold, notify, release in order (%s)" % rig.log)

# C3 the Next keeps writing under the hold
rig = Rig(True, moving=True)
before = hashlib.md5(open(img, "rb").read()).hexdigest()
upload("c.bas", b"20 GOTO 10\n")
r = cmd(img, rig, "put c.bas")
after = hashlib.md5(open(img, "rb").read()).hexdigest()
check(r.startswith("err") and "busy" in r and before == after and rig.log[-1] == "hold0",
      "C3 refused while the Next writes, image unchanged, released: %s %s" % (r, rig.log))

# C4 rm
rig = Rig(False)
r = cmd(img, rig, "rm games")
check(r.startswith("err") and "not empty" in r, "C4 rm non-empty directory refused: " + r)
r1 = cmd(img, rig, "rm games/x.tap")
r2 = cmd(img, rig, "rm games")
r3 = cmd(img, rig, "ls")
check(r1.startswith("ok rm") and r2.startswith("ok rm games (empty directory)") and '"games"' not in r3.lower(),
      "C4 rm file then empty directory: %s | %s" % (r1, r2))

# C5 superfloppy; no FAT32
sf = os.path.join(W, "sf.img")
mkimage(sf, 64, False)
upload("d.bin", b"\x01" * 1000)
r = cmd(sf, Rig(False), "put d.bin")
r2 = cmd(sf, Rig(False), "ls")
check(r.startswith("ok put") and "d.bin" in r2.lower(), "C5 superfloppy: " + r2[:100])
bad = os.path.join(W, "bad.img")
with open(bad, "wb") as f:
    f.write(b"\x00" * (4 * 1024 * 1024))
upload("e.bin", b"\x02" * 10)
r = cmd(bad, Rig(False), "put e.bin")
check(r.startswith("err") and set(open(bad, "rb").read()) == {0}, "C5 no FAT32: refused, untouched: " + r)

# C6 reads while the counter always moves
r = cmd(img, Rig(False, moving="always"), "ls")
check(r.startswith("err") and "busy" in r, "C6 read while writing: " + r)

print("%s (%d failed checks)" % ("TEST FAIL" if fails else "TEST PASS", len(fails)))
sys.exit(1 if fails else 0)
