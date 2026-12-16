#!/usr/bin/env python3
"""m65filehost.py -- keep the MEGA65 Filehost collection on a MEGA65's SD card up to date.

  m65filehost.py import  --from DIR          the one-shot catalogue folder of 3 Dec 2026 -> the state
  m65filehost.py status  [--host H]          state summary; with --host: the card against the manifest
  m65filehost.py adopt   --host H            record the catalogue files already on that card (local only)
  m65filehost.py plan    [--host H]          refresh the public listing, compare, print the plan
  m65filehost.py fetch                       download + unpack + lay out what the plan needs
  m65filehost.py apply   --host H            bring the card in line (adds, replacements; removals listed)
  m65filehost.py verify  --host H [--sample N]  read back what the manifest says is on the card (all, or N)
  m65filehost.py scan    --host H            the card's whole directory (JSON), read-only

Every changing command takes --dry-run.  State: --state DIR or $M65_FILEHOST_STATE.  Rig: --host or
$M65_HOST (root ssh by key; m65d on TCP 4511, the serial monitor on 4510).  Card writes go through
mega65-tools' mega65_ftp (--ftp or $M65_FTP): it allocates every file contiguously, which mounted
disk images need.  Card reads (listing, hashes, cluster chains) are read-only reads of the file
m65io serves (`img=` of m65d's status), through ssh, with the daemons running.

Rules (identical to the catalogue of 3 Dec 2026): public entries only, no login; no ROM, core,
bitstream, firmware, release package or alternate-core entries, no PC programs, no documents;
only files the MEGA65 core can use are laid out (see decide() and candidates()).  The MEGA65's
system files (MEGA65.ROM, MEGA65.D81, *.M65, ...) are never written or deleted.  A card file is
replaced or deleted only when the manifest says this tool (or the 3 Dec catalogue) put it there and
its content on the card still has the manifest's sha256.

Exit codes: 0 done (or nothing to do), 1 error, 2 usage, 3 the Filehost refused (403 / 429 / errors),
4 verification found differences, 5 the rig is not ready (guard, prompt, card identity), 130 interrupted.
"""
import argparse, collections, datetime, hashlib, html, io, json, os, re, shlex, shutil, socket, struct
import subprocess, sys, tempfile, time, unicodedata, urllib.error, urllib.parse, urllib.request, zipfile, zlib

FILEHOST = "https://files.mega65.org/"
UA = "m65filehost/1.0 (MEGA65 card collection updater)"
PACE_API = 0.6           # s between API requests (as the 3 Dec client)
PACE_DL = 1.0            # s between download requests
M65D_PORT, MON_PORT = 4511, 4510
STATE_VERSION = 1

EXIT_OK, EXIT_ERR, EXIT_USAGE, EXIT_HOST, EXIT_VERIFY, EXIT_RIG = 0, 1, 2, 3, 4, 5


class Fail(Exception):
    def __init__(self, msg, code=EXIT_ERR):
        super().__init__(msg)
        self.code = code


# ====================================================================== the card reader (runs on the module)
# Sent through ssh as the program text of `python3 -I -`; arguments as one JSON object.  Opens the
# served file read-only and never writes.  Reads through the same path m65io serves (same page cache
# as m65io's buffered writes).
REMOTE_READER = r'''
import hashlib, json, os, struct, sys
A = json.loads(sys.argv[1])
SECTOR = 512

class Dev:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDONLY)
    def read(self, off, n):
        out = bytearray()
        while len(out) < n:
            d = os.pread(self.fd, n - len(out), off + len(out))
            if not d:
                raise IOError("short read at byte %d" % (off + len(out)))
            out += d
        return bytes(out)

def fat_partition(dev):
    s0 = dev.read(0, SECTOR)
    if s0[510:512] != b"\x55\xaa":
        raise ValueError("sector 0: no 55 AA")
    for i in range(4):
        e = s0[446 + 16 * i:462 + 16 * i]
        typ, start, n = e[4], struct.unpack("<I", e[8:12])[0], struct.unpack("<I", e[12:16])[0]
        if typ in (0x0b, 0x0c) and start and n:
            return i + 1, start
    if s0[82:87] == b"FAT32":
        return 0, 0
    raise ValueError("no FAT32 partition (type 0b / 0c) in the MBR")

class Fat:
    def __init__(self, dev, base):
        self.dev, self.base = dev, base * SECTOR
        b = dev.read(self.base, SECTOR)
        if b[510:512] != b"\x55\xaa" or b[82:87] != b"FAT32":
            raise ValueError("partition start: not a FAT32 boot sector")
        self.bps = struct.unpack("<H", b[11:13])[0]
        self.spc = b[13]
        self.res = struct.unpack("<H", b[14:16])[0]
        self.nfats = b[16]
        self.fatsz = struct.unpack("<I", b[36:40])[0]
        self.root = struct.unpack("<I", b[44:48])[0]
        self.tot = struct.unpack("<I", b[32:36])[0]
        self.serial = "%08X" % struct.unpack("<I", b[67:71])[0]
        self.label = b[71:82].decode("latin-1").rstrip()
        if self.bps != SECTOR:
            raise ValueError("bytes per sector %d" % self.bps)
        self.csize = self.spc * SECTOR
        self.data = self.base + (self.res + self.nfats * self.fatsz) * SECTOR
        raw = dev.read(self.base + self.res * SECTOR, self.fatsz * SECTOR)
        self.fat = memoryview(raw).cast("I")
        self.nclusters = (self.tot - self.res - self.nfats * self.fatsz) // self.spc
    def chain(self, c):
        out, seen = [], set()
        while 2 <= c < 0x0FFFFFF8:
            if c in seen or c >= len(self.fat):
                raise ValueError("bad cluster chain at %d" % c)
            seen.add(c)
            out.append(c)
            c = self.fat[c] & 0x0FFFFFFF
        return out
    def runs(self, cl):
        out = []
        for c in cl:
            if out and out[-1][0] + out[-1][1] == c:
                out[-1][1] += 1
            else:
                out.append([c, 1])
        return out
    def read_chain(self, cl, size):
        h = hashlib.sha256()
        left = size
        for c, n in self.runs(cl):
            while n and left > 0:
                k = min(n, 256)
                d = self.dev.read(self.data + (c - 2) * self.csize, k * self.csize)
                h.update(d[:left])
                left -= min(left, len(d))
                c += k
                n -= k
        if left > 0:
            raise ValueError("chain shorter than the file size")
        return h.hexdigest()
    def walk(self, c=None, path=""):
        c = self.root if c is None else c
        cl = self.chain(c)
        d = b"".join(self.dev.read(self.data + (x - 2) * self.csize, self.csize) for x in cl)
        lfn, lsum = {}, None
        for i in range(0, len(d), 32):
            e = d[i:i + 32]
            if e[0] == 0:
                break
            if e[0] == 0xE5:
                lfn = {}
                continue
            if e[11] == 0x0F:
                if e[0] & 0x40:
                    lfn, lsum = {}, e[13]
                ch = e[1:11] + e[14:26] + e[28:32]
                part = ""
                for k in range(0, 26, 2):
                    u = ch[k] | ch[k + 1] << 8
                    if u in (0, 0xFFFF):
                        break
                    part += chr(u)
                lfn[e[0] & 0x1F] = part
                continue
            if e[11] & 0x08:
                lfn = {}
                continue
            rn, rx = e[0:8].decode("latin-1").rstrip(), e[8:11].decode("latin-1").rstrip()
            name, ext = rn, rx
            if e[12] & 0x08:
                name = name.lower()
            if e[12] & 0x10:
                ext = ext.lower()
            short = name + ("." + ext if ext else "")
            ck = 0
            for b in e[0:11]:
                ck = (((ck & 1) << 7) + (ck >> 1) + b) & 0xFF
            longn = "".join(lfn[k] for k in sorted(lfn)) if lfn and lsum == ck else ""
            lfn = {}
            if short in (".", ".."):
                continue
            nm = longn or short
            full = (path + "/" + nm) if path else nm
            first = struct.unpack("<H", e[20:22])[0] << 16 | struct.unpack("<H", e[26:28])[0]
            size = struct.unpack("<I", e[28:32])[0]
            wt, wd = struct.unpack("<HH", e[22:26])
            date = "%04d-%02d-%02d %02d:%02d:%02d" % (1980 + (wd >> 9), (wd >> 5) & 15, wd & 31,
                                                     wt >> 11, (wt >> 5) & 63, (wt & 31) * 2)
            isdir = bool(e[11] & 0x10)
            yield {"path": full, "short": rn + ("." + rx if rx else ""), "size": size, "attr": e[11],
                   "date": date, "first": first, "dir": isdir}
            if isdir and first >= 2:
                yield from self.walk(first, full)

def main():
    dev = Dev(A["path"])
    part, start = fat_partition(dev)
    fat = Fat(dev, start)
    want = A.get("hash")
    want = None if want is None else ("*" if want == "*" else set(p.upper() for p in want))
    out = {"part": part, "start": start, "serial": fat.serial, "label": fat.label,
           "cluster": fat.csize, "clusters": fat.nclusters, "files": []}
    free = sum(1 for c in range(2, min(len(fat.fat), fat.nclusters + 2)) if fat.fat[c] & 0x0FFFFFFF == 0)
    out["free_bytes"] = free * fat.csize
    for f in fat.walk():
        if not f["dir"]:
            try:
                cl = fat.chain(f["first"]) if f["first"] >= 2 else []
                need = (f["size"] + fat.csize - 1) // fat.csize
                f["clusters"] = len(cl)
                f["runs"] = len(fat.runs(cl))
                f["contiguous"] = len(cl) >= need and f["runs"] <= 1
                if want is not None and (want == "*" or f["path"].upper() in want):
                    f["sha256"] = fat.read_chain(cl, f["size"])
            except Exception as ex:
                f["error"] = str(ex)
        out["files"].append(f)
    json.dump(out, sys.stdout)

main()
'''


# ====================================================================== small helpers
def now_iso():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def crc_file(p):
    c = 0
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            c = zlib.crc32(b, c)
    return c & 0xffffffff


def write_json(path, obj):
    """atomic: a temporary file in the same directory, fsync, rename"""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False, sort_keys=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def fmt_mb(n):
    return "%.1f MB" % (n / 1e6)


class Log:
    """one log file per run in <state>/logs; every line also on stdout"""

    def __init__(self, state_dir, cmd):
        self.f = None
        if state_dir:
            d = os.path.join(state_dir, "logs")
            os.makedirs(d, exist_ok=True)
            self.path = os.path.join(d, "%s_%s.log" % (time.strftime("%Y%m%d-%H%M%S"), cmd))
            self.f = open(self.path, "a", encoding="utf-8")

    def __call__(self, msg=""):
        print(msg, flush=True)
        if self.f:
            for line in str(msg).splitlines() or [""]:
                self.f.write(time.strftime("%H:%M:%S ") + line + "\n")
            self.f.flush()


LOG = Log(None, "")


# ====================================================================== the rig: card reads over ssh
class Rig:
    def __init__(self, host, ssh_user="root", device=None):
        self.host, self.user, self.device = host, ssh_user, device

    def ssh(self, argv, stdin=None, timeout=900):
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "%s@%s" % (self.user, self.host),
               " ".join(shlex.quote(a) for a in argv)]
        r = subprocess.run(cmd, input=stdin, capture_output=True, timeout=timeout)
        if r.returncode != 0:
            raise Fail("ssh %s: %s" % (" ".join(argv[:3]), r.stderr.decode(errors="replace").strip()[-400:]),
                       EXIT_RIG)
        return r.stdout

    def ctl(self, line, timeout=15):
        with socket.create_connection((self.host, M65D_PORT), timeout=timeout) as s:
            s.sendall((line + "\n").encode())
            buf = b""
            while not buf.endswith(b"\n"):
                d = s.recv(65536)
                if not d:
                    break
                buf += d
        return buf.decode(errors="replace").rstrip("\n")

    def served(self):
        """the file m65io serves as the MEGA65's card (m65d status img=...)"""
        if self.device:
            return self.device
        st = self.ctl("status")
        m = re.search(r"\bimg=(\S+)", st)
        if not st.startswith("ok") or not m:
            raise Fail("m65d status names no served card (img=): %r" % st[:200], EXIT_RIG)
        if not re.search(r"\bcore=1\b", st):
            raise Fail("the MEGA65 core is not running (m65d status core=...): %r" %
                       (re.search(r"\bcore=\S+", st) or [""])[0], EXIT_RIG)
        return m.group(1)

    def scan(self, hash_paths=None):
        """the card's FAT32 directory: {serial, label, cluster, files: [{path, size, date, contiguous,
        sha256 (for hash_paths, or all with "*")}]}"""
        arg = json.dumps({"path": self.served(), "hash": hash_paths})
        out = self.ssh(["python3", "-I", "-", arg], stdin=REMOTE_READER.encode())
        return json.loads(out)


def card_index(scan):
    return {f["path"].upper(): f for f in scan["files"]}


def card_id(scan):
    return "vol-%s" % scan["serial"]


# ====================================================================== the MEGA65 side: prompt, mega65_ftp
def screen_text(code):
    c = code & 0x7F if code in (0xA0,) or 0x81 <= code <= 0x9A else code
    if c in (0x20, 0xA0):
        return " "
    if 1 <= c <= 26:
        return chr(64 + c)
    if 0x30 <= c <= 0x39 or c in (0x2E, 0x2C, 0x3A, 0x22, 0x24, 0x28, 0x29):
        return chr(c)
    return "?"


class Mega65:
    MENU_MARK = "EXIT TO BASIC 65"      # a line of the MEGA65 menu system (the card's AUTOBOOT)
    REFUSED = "refusing to start helper"

    def __init__(self, rig, ftp, ftp_port=MON_PORT):
        self.rig, self.ftp_tool, self.port = rig, ftp, ftp_port

    def mon_read(self, addr, length, timeout=2.0):
        out = b""
        for page in range(addr, addr + length, 256):
            with socket.create_connection((self.rig.host, self.port), timeout=3) as s:
                s.sendall(("M%x\r" % page).encode())
                s.settimeout(0.3)
                buf, t0, rows = b"", time.time(), {}
                want = [page + 16 * i for i in range(16)]
                while time.time() - t0 < timeout and any(w not in rows for w in want):
                    try:
                        d = s.recv(65536)
                        if d:
                            buf += d
                    except socket.timeout:
                        pass
                    rows = {int(a, 16): bytes.fromhex(b)
                            for a, b in re.findall(r":([0-9A-F]{8}):([0-9A-F]{32})", buf.decode("latin-1"))}
            if any(w not in rows for w in want):
                raise OSError("monitor read of $%x incomplete" % page)
            out += b"".join(rows[w] for w in want)
        return out[:length]

    def screen(self):
        try:
            vic = self.mon_read(0xFFD3000, 256)
            addr = vic[0x60] | vic[0x61] << 8 | vic[0x62] << 16
            step, width, rows = vic[0x58] | vic[0x59] << 8, vic[0x5E], vic[0x7B] + 1
            if vic[0x54] & 1 or vic[0x11] & 0x20 or not (20 <= width <= 100) or not (10 <= rows <= 60) \
                    or not (width <= step <= 256):
                return None
            ram = self.mon_read(addr, step * rows)
        except (OSError, ValueError, IndexError):
            return None
        return ["".join(screen_text(c) for c in ram[r * step:r * step + width]).rstrip() for r in range(rows)]

    def to_basic(self, wait=60.0):
        """reset; leave the menu system with "/"; at READY type NEW (mega65_ftp needs free memory)"""
        r = self.rig.ctl("reset")
        if not r.startswith("ok"):
            raise Fail("m65d reset: %r" % r, EXIT_RIG)
        t0, left = time.time(), False
        while time.time() - t0 < wait:
            time.sleep(1.0)
            lines = self.screen()
            if lines is None:
                continue
            last = next((l.strip() for l in reversed(lines) if l.strip()), "")
            if last == "READY." and time.time() - t0 >= 2.0:
                self.rig.ctl("type NEW\\n")
                time.sleep(1.0)
                return
            if not left and any(self.MENU_MARK in l.upper() for l in lines):
                time.sleep(1.0)
                self.rig.ctl("type /")
                left = True
        raise Fail("no READY prompt %d s after the reset" % wait, EXIT_RIG)

    def run(self, cmds, cwd, timeout):
        """one mega65_ftp session: the commands, then exit (which resets the MEGA65)"""
        argv = [self.ftp_tool, "-l", "tcp#%s:%d" % (self.rig.host, self.port)]
        for c in cmds + ["exit"]:
            argv += ["-c", c]
        p = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL)
        try:
            out, _ = p.communicate(timeout=timeout)
        except BaseException:
            p.kill()
            p.wait()
            raise
        return p.returncode, out.decode("latin-1", "replace")


def j12_guard(rig):
    """the MEGA65 must not see a second card while we write: `sd image` -> sd=image ... bus=0"""
    r = rig.ctl("sd image")
    if not (r.startswith("ok") and re.search(r"\bsd=image\b", r) and re.search(r"\bbus=0\b", r)):
        raise Fail("J12 guard: `sd image` answered %r (want sd=image ... bus=0)" % r, EXIT_RIG)
    return r


# ====================================================================== the Filehost client
class Filehost:
    """POST to the public php endpoints (no login, the client names itself m65filehost), paced, stops on 403 / 429"""

    def __init__(self):
        self.last = 0.0
        self.requests = 0

    def _pace(self, sec):
        w = sec - (time.time() - self.last)
        if w > 0:
            time.sleep(w)

    def post(self, ep, data=None):
        self._pace(PACE_API)
        body = urllib.parse.urlencode(data).encode() if data else b""
        req = urllib.request.Request(FILEHOST + "php/" + ep, data=body, method="POST",
                                     headers={"User-Agent": UA,
                                              "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            if ex.code in (403, 429):
                raise Fail("Filehost answered HTTP %d on %s: stopping" % (ex.code, ep), EXIT_HOST)
            raise
        finally:
            self.last = time.time()
            self.requests += 1

    def open(self, url, rng=None):
        self._pace(PACE_DL)
        h = {"User-Agent": UA}
        if rng:
            h["Range"] = rng
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120)
        except urllib.error.HTTPError as ex:
            if ex.code in (403, 429):
                raise Fail("Filehost answered HTTP %d on a download: stopping" % ex.code, EXIT_HOST)
            raise
        finally:
            self.last = time.time()
            self.requests += 1


def url_of(location):
    return FILEHOST + urllib.parse.quote(location.replace("../", "", 1))


# ====================================================================== include / exclude rules (3 Dec 2026)
PC_OS = {"Windows", "Mac", "Linux", "Online"}
OVERRIDE = {
    "MakeROM: generate MEGA65 ROM": ("exclude", "rom", None),
    "exomizer 3.1.1": ("exclude", "pc-tool", None),
    "Xemu positional keyboard via Commodore 64/128": ("exclude", "pc-tool (USB keyboard adapter for Xemu)", None),
    "MOUSTER Update to 1351": ("exclude", "hardware-firmware (INI for the mouSTer USB adapter)", None),
    "MEGA65 Style Testcartridge images": ("exclude", "hardware (ROM images to flash an EF1CR cartridge) (borderline)", None),
    "3D-Printable Replacement Cover": ("exclude", "hardware", None),
    "FTDI Adapter PCB for J81": ("exclude", "hardware", None),
    "MOUSTER Update to firmware version 3.23.5313": ("exclude", "hardware-firmware", None),
    "MEGA65 10 Print Variation": ("exclude", "documentation", None),
    "MEGA65 SD Card Essentials - No ROM": ("exclude", "system-files", None),
    "Intro Disk#02": ("exclude", "superseded by the ALL INTRO DISKS collection (borderline)", None),
}
TOPDIR = {
    ("Game", None): "GAMES", ("Demo", None): "DEMOS",
    ("Application", "Music"): "MUSIC", ("Application", "Programming"): "DEV",
    ("Application", "Graphics"): "GFX", ("Application", None): "APPS",
    ("Tool", "Audio Program"): "MUSIC", ("Tool", "Paint Program"): "GFX", ("Tool", None): "TOOLS",
    ("Manual", None): "DEV",
    ("Other", "Config"): "TOOLS", ("Other", "Driver"): "DEV", ("Other", "Library"): "DEV",
    ("Other", None): "MISC",
    ("Firmware", None): "TOOLS",
}
TOPMAP = {"TOOLS": "UTILS"}      # the card root's TOOLS belongs to the intro collection


def topdir(cat, typ):
    return TOPDIR.get((cat, typ)) or TOPDIR.get((cat, None)) or "MISC"


def oslist(s):
    return [p.strip() for p in html.unescape(s or "").split(",") if p.strip()]


def decide(e):
    """(decision, reason, topdir) of a detail record; the 3 Dec rules unchanged"""
    t = html.unescape(e["title"])
    key = next((k for k in OVERRIDE if t.startswith(k)), None)
    if key:
        d, r, top = OVERRIDE[key]
        return d, r, top or (topdir(e["category"], e["type"]) if d == "include" else None)
    cat, typ = e["category"], e["type"]
    oss = oslist(e["os"])
    ext = e["location"].rsplit(".", 1)[-1].lower() if "." in e["location"].rsplit("/", 1)[-1] else ""
    if e.get("owner") == "Y":
        return "exclude", "owner-only", None
    if not e.get("location"):
        return "exclude", "no-download", None
    if cat == "Firmware":
        if typ in ("Alternate Core", "Arcade Core", "Commodore Core", "Bitstream"):
            return "exclude", "alternate-core", None
        if typ == "ROM":
            return "exclude", "rom", None
        if typ == "Release Package":
            return "exclude", "core-release-package", None
        if typ == "SD Card Files" and ext == "d81":
            return "include", "sd-card-files-d81 (borderline)", "TOOLS"
        return "exclude", "firmware", None
    if ext in ("cor", "bit", "mcs"):
        return "exclude", "alternate-core", None
    if "MEGA65" not in oss and "C65" not in oss:
        if "Vixen-32" in oss:
            return "exclude", "alternate-core (Vixen-32)", None
        if "C64 for MEGA65" in oss:
            return "exclude", "alternate-core (C64 core)", None
        if set(oss) <= PC_OS:
            if cat == "Manual":
                return "exclude", "documentation", None
            return "exclude", "pc-tool", None
        return "exclude", "other-platform", None
    if cat == "Manual" and typ == "Manual":
        return "exclude", "documentation", None
    if ext in ("pdf", "exe", "dmg"):
        return "exclude", "documentation" if ext == "pdf" else "pc-tool", None
    if cat == "Other" and typ in ("Hardware", "Template"):
        return "exclude", "hardware", None
    return "include", "mega65-software", topdir(cat, typ)


def record_from_detail(det, vers):
    """a catalogue record (the 3 Dec field set) from readfiledetail + readversionlistpublic"""
    fid = det["fileid"]
    if det.get("state") != "OK":
        return {"publicid": fid, "title": html.unescape(det.get("title", "")), "decision": "exclude",
                "reason": "detail-not-public (%s)" % det.get("state"), "versionid": det.get("versionid", "")}
    r = {"publicid": fid, "title": html.unescape(det["title"]),
         "description": html.unescape(det.get("description", "")),
         "category": det["category"], "type": det["type"], "os": html.unescape(det["os"]),
         "filename": html.unescape(det["filename"]), "size": int(det["size"] or 0),
         "version": det.get("version", ""), "published": det.get("published", ""),
         "author": html.unescape(det.get("author", "")), "owner": det.get("owner", ""),
         "location": det["location"], "versionid": det["versionid"], "url": url_of(det["location"]),
         "nversions": len(vers) if isinstance(vers, list) else None}
    r["decision"], r["reason"], r["topdir"] = decide(dict(det, title=det["title"]))
    return r


# ====================================================================== planning (pure functions)
def compare_listing(entries, listing):
    """entries: publicid -> record (the state); listing: readfilespublic rows.
    -> {"new": [row], "updated": [(old record, row)], "removed": [record], "unchanged": [publicid]}"""
    seen, out = set(), {"new": [], "updated": [], "removed": [], "unchanged": []}
    for e in listing:
        fid = e["fileid"]
        seen.add(fid)
        old = entries.get(fid)
        if old is None or old.get("gone"):
            out["new"].append(e)
        elif old.get("versionid") != e.get("versionid") or (
                old.get("location") and e.get("location") and old["location"] != e["location"]):
            out["updated"].append((old, e))
        else:
            out["unchanged"].append(fid)
    for fid, r in entries.items():
        if fid not in seen and not r.get("gone"):
            out["removed"].append(r)
    return out


PROTECTED_RE = re.compile(r"^(MEGA65\.ROM|MEGA65\.D81|HICKUP[^/]*|[^/]*\.M65|[^/]*\.ROM)$|\.(COR|BIT|MCS)$", re.I)
GENERATED = ("CATALOG.TXT", "INDEX.TXT")
IMAGE_EXT = (".D81", ".D64", ".D71", ".D65")


def protected(path):
    """the MEGA65's system files (card root) and core files anywhere: never written or deleted"""
    return bool(PROTECTED_RE.search(path))


def card_ops(layout, manifest, card, licensed=(), delete=False, readd=False):
    """What apply does on one card.
    layout:   desired files, path -> {"sha256", "size", ...}
    manifest: files this tool put / adopted, path -> {"sha256", ...}
    card:     the card now, PATH (upper) -> {"path", "size", "sha256"?}
    licensed: paths of an interrupted apply (their content may be half written: replace anyway)
    -> dict of lists: add, replace, same, blocked (user-changed / not ours), missing (ours, gone from
       the card: left unless readd), remove (ours, not wanted, unchanged), left (removal candidates left
       on the card), skipped_protected, drop (manifest entries whose file is gone)"""
    lic = {p.upper() for p in licensed}
    man = {p.upper(): (p, v) for p, v in manifest.items()}
    res = {k: [] for k in ("add", "replace", "same", "blocked", "missing", "remove", "left",
                           "skipped_protected", "drop")}
    want = set()
    for path in sorted(layout):
        meta = layout[path]
        u = path.upper()
        want.add(u)
        if protected(path):
            res["skipped_protected"].append(path)
            continue
        c = card.get(u)
        m = man.get(u)
        if c is None:
            if m is not None and u not in lic and not readd:
                res["missing"].append(path)
            else:
                res["add"].append(path)
            continue
        if c.get("sha256") == meta["sha256"]:
            res["same"].append(path)
            continue
        if u in lic or (m is not None and c.get("sha256") == m[1]["sha256"]):
            res["replace"].append(path)
        else:
            res["blocked"].append(path)
    for u, (p, v) in sorted(man.items()):
        if u in want or p.upper() in {g.upper() for g in GENERATED}:
            continue
        c = card.get(u)
        if c is None:
            res["drop"].append(p)
        elif protected(p):
            res["skipped_protected"].append(p)
        elif c.get("sha256") == v["sha256"]:
            res["remove" if delete else "left"].append(p)
        else:
            res["left"].append(p)
    return res


# ====================================================================== unpacking (3 Dec rules)
UNPACK_LIMIT = 500_000_000
ARCH = (".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".lha", ".lzh", ".bz2", ".xz")


def is_archive(p):
    if p.lower().endswith(ARCH):
        return True
    with open(p, "rb") as f:
        m = f.read(8)
    return m.startswith(b"PK\x03\x04") or m.startswith(b"7z\xbc\xaf\x27\x1c") or m.startswith(b"Rar!")


def safe_rel(name):
    n = name.replace("\\", "/")
    if n.startswith("/") or (len(n) > 1 and n[1] == ":"):
        return False
    return ".." not in n.split("/")


def extract(arc, dst):
    os.makedirs(dst, exist_ok=False)
    if zipfile.is_zipfile(arc):
        with zipfile.ZipFile(arc) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > UNPACK_LIMIT:
                raise RuntimeError("listed uncompressed size > 500 MB")
            for i in infos:
                if not safe_rel(i.filename):
                    raise RuntimeError("unsafe member path %r" % i.filename)
            for i in infos:
                try:
                    z.extract(i, dst)
                except NotImplementedError:
                    raise RuntimeError("zip method not supported by zipfile: %r" % i.filename)
    else:
        if not shutil.which("7z"):
            raise RuntimeError("7z is needed for %s" % os.path.basename(arc))
        r = subprocess.run(["7z", "l", "-slt", "-ba", arc], capture_output=True, text=True, errors="replace")
        if r.returncode != 0:
            raise RuntimeError("7z l failed: " + r.stderr[-300:])
        tot = 0
        for line in r.stdout.splitlines():
            if line.startswith("Path = "):
                if not safe_rel(line[7:]):
                    raise RuntimeError("unsafe member path %r" % line[7:])
            elif line.startswith("Size = ") and line[7:].strip().isdigit():
                tot += int(line[7:])
        if tot > UNPACK_LIMIT:
            raise RuntimeError("listed uncompressed size > 500 MB")
        r = subprocess.run(["7z", "x", "-y", "-o" + dst, arc], capture_output=True, text=True, errors="replace")
        if r.returncode not in (0, 1):
            raise RuntimeError("7z x failed: " + (r.stdout + r.stderr)[-300:])
    real = os.path.realpath(dst)
    for root, dirs, files in os.walk(dst):
        for f in files + dirs:
            p = os.path.join(root, f)
            if os.path.islink(p):
                os.unlink(p)
                continue
            if not os.path.realpath(p).startswith(real + os.sep):
                raise RuntimeError("path escaped the target: %r" % p)


def unpack_tree(top, depth=0):
    if depth >= 3:
        return
    for root, dirs, files in list(os.walk(top)):
        for f in files:
            p = os.path.join(root, f)
            if f.lower().endswith(ARCH) and is_archive(p):
                d = p + ".d"
                extract(p, d)
                os.unlink(p)
                unpack_tree(d, depth + 1)


# ---------------------------------------------------------------- CBM disk images
CBM_TYPES = {0: "DEL", 1: "SEQ", 2: "PRG", 3: "USR", 4: "REL", 5: "CBM", 6: "DIR"}


def image_kind(path):
    n = os.path.getsize(path)
    return {819200: "d81", 822400: "d81", 174848: "d64", 175531: "d64", 349696: "d71", 351062: "d71",
            5570560: "d65", 196608: "d64-40track", 197376: "d64-40track"}.get(n)


def hyppo_mountable(path):
    """HYPPO's dos_checkimage counts 4 KB clusters: D81 200, D64 43, D71 86, D65 1360"""
    return (os.path.getsize(path) + 4095) // 4096 in (200, 43, 86, 1360)


def _d64_offset(track, sector):
    spt = lambda t: 21 if t <= 17 else 19 if t <= 24 else 18 if t <= 30 else 17
    off = 0
    for t in range(1, track):
        off += spt(t if t <= 35 else t - 35)
    return (off + sector) * 256


def read_cbm_files(path):
    """[(name bytes, type, data)] of the PRG / SEQ / USR files of a D81 / D64 / D71"""
    kind = image_kind(path)
    with open(path, "rb") as f:
        data = f.read()
    if kind == "d81":
        sec = lambda t, s: ((t - 1) * 40 + s) * 256
        t, s = data[sec(40, 0)], data[sec(40, 0) + 1]
    elif kind in ("d64", "d71", "d64-40track"):
        sec = _d64_offset
        t, s = data[sec(18, 0)], data[sec(18, 0) + 1]
    else:
        return []
    out, seen = [], set()
    while t and (t, s) not in seen and len(seen) < 400:
        seen.add((t, s))
        blk = data[sec(t, s):sec(t, s) + 256]
        if len(blk) < 256:
            break
        for i in range(8):
            e = blk[i * 32:(i + 1) * 32]
            ft = e[2]
            if not (ft & 0x80) or (ft & 7) not in (1, 2, 3):
                continue
            ft_, fs = e[3], e[4]
            buf, chain = bytearray(), set()
            try:
                while ft_ and (ft_, fs) not in chain and len(chain) < 3200:
                    chain.add((ft_, fs))
                    b = data[sec(ft_, fs):sec(ft_, fs) + 256]
                    if len(b) < 256:
                        break
                    if b[0] == 0:
                        buf += b[2:b[1] + 1]
                        break
                    buf += b[2:]
                    ft_, fs = b[0], b[1]
            except Exception:
                pass
            out.append((e[5:21].rstrip(b"\xa0"), CBM_TYPES.get(ft & 7), bytes(buf)))
        t, s = blk[0], blk[1]
    return out


def petscii_name(s, n=16):
    s = re.sub(r"[^A-Z0-9 \-\.!+&]", "", s.upper().replace("_", " "))
    return s[:n].strip() or "DISK"


def make_d81(out, files, diskname, disk_id=b"98"):
    """a 1581 image with the given files as PRGs (files: [(local path, cbm name)]); allocation from
    track 41 upwards, then 39 downwards (track 40 = header, BAM, directory), as cbmconvert did"""
    img = bytearray(819200)
    sec = lambda t, s: ((t - 1) * 40 + s) * 256
    free = {t: set(range(40)) for t in range(1, 81)}
    free[40] = set()
    order = [(t, s) for t in list(range(41, 81)) + list(range(39, 0, -1)) for s in range(40)]
    pos = 0
    entries, used = [], set()
    for p, cbm in files:
        with open(p, "rb") as f:
            data = f.read()
        nm = petscii_name(cbm)
        base, k = nm, 2
        while nm.lower() in used:
            suf = str(k)
            nm = base[:16 - len(suf)] + suf
            k += 1
        used.add(nm.lower())
        chunks = [data[i:i + 254] for i in range(0, len(data), 254)] or [b""]
        if pos + len(chunks) > len(order):
            raise RuntimeError("D81 full")
        blocks = order[pos:pos + len(chunks)]
        pos += len(chunks)
        for i, (t, s) in enumerate(blocks):
            o = sec(t, s)
            ch = chunks[i]
            if i + 1 < len(blocks):
                img[o], img[o + 1] = blocks[i + 1]
            else:
                img[o], img[o + 1] = 0, len(ch) + 1
            img[o + 2:o + 2 + len(ch)] = ch
            free[t].discard(s)
        entries.append((nm.encode("ascii"), blocks[0], len(blocks)))
    if len(entries) > 37 * 8:
        raise RuntimeError("too many files for one D81 directory")
    ndir = max(1, (len(entries) + 7) // 8)
    free[40] = set(range(3 + ndir, 40))      # header, two BAM sectors, the directory sectors in use
    # header 40/0
    h = sec(40, 0)
    img[h:h + 2] = bytes([40, 3])
    img[h + 2] = 0x44
    img[h + 4:h + 20] = petscii_name(diskname).encode("ascii").ljust(16, b"\xa0")
    img[h + 20:h + 22] = b"\xa0\xa0"
    img[h + 22:h + 24] = disk_id
    img[h + 24] = 0xA0
    img[h + 25:h + 27] = b"3D"
    img[h + 27:h + 31] = b"\xa0\xa0\xa0\xa0"
    # directory 40/3 ..
    for d in range(ndir):
        o = sec(40, 3 + d)
        if d + 1 < ndir:
            img[o], img[o + 1] = 40, 4 + d
        else:
            img[o], img[o + 1] = 0, 0xFF
        for i, (nm, (t, s), n) in enumerate(entries[d * 8:(d + 1) * 8]):
            e = o + 32 * i
            img[e + 2] = 0x82
            img[e + 3], img[e + 4] = t, s
            img[e + 5:e + 21] = nm.ljust(16, b"\xa0")
            img[e + 30], img[e + 31] = n & 0xFF, n >> 8
    # BAM 40/1 (tracks 1-40), 40/2 (41-80); track 40 sectors all used
    for bs, (lo, hi) in ((1, (1, 40)), (2, (41, 80))):
        o = sec(40, bs)
        img[o], img[o + 1] = (40, 2) if bs == 1 else (0, 0xFF)
        img[o + 2], img[o + 3] = 0x44, 0xBB
        img[o + 4:o + 6] = disk_id
        img[o + 6], img[o + 7] = 0xC0, 0
        for t in range(lo, hi + 1):
            e = o + 16 + 6 * (t - lo)
            fs = free[t]
            img[e] = len(fs)
            bits = 0
            for s in fs:
                bits |= 1 << s
            img[e + 1:e + 6] = bits.to_bytes(5, "little")
    tmp = out + ".part"
    with open(tmp, "wb") as f:
        f.write(img)
    os.replace(tmp, out)


# ---------------------------------------------------------------- inventory and candidates
def kind_of(p):
    l = p.lower()
    ext = l.rsplit(".", 1)[-1] if "." in os.path.basename(l) else ""
    k = image_kind(p) if ext in ("d81", "d64", "d71", "d65", "d82", "") else None
    if ext in ("d81", "d64", "d71", "d65") and k:
        return "image-" + k
    if ext == "d82":
        return "image-d82"
    if ext == "prg":
        return "prg"
    if ext in ("seq", "usr", "rel"):
        return "cbmfile"
    if ext in ("txt", "md", "pdf", "html", "htm", "doc", "docx", "rtf", "nfo", "diz", "odt", "me", "1st", "readme"):
        return "doc"
    if ext in ("png", "jpg", "jpeg", "gif", "bmp", "webp", "svg", "ico", "psd", "xcf", "ase", "aseprite", "kra"):
        return "picture"
    if ext in ("exe", "dll", "app", "dmg", "msi", "so", "dylib", "jar", "bat", "cmd", "sh", "py", "ps1", "command"):
        return "pc"
    if ext in ("asm", "s", "a65", "c", "h", "inc", "bas", "kick", "a", "src", "tasm", "acme", "cfg", "ini", "json",
               "xml", "yml", "yaml", "makefile", "mk", "cmake", "lst", "sym", "map", "lbl", "vs", "ld", "o", "trse",
               "tru", "lua", "rs", "toml", "csv", "bak", "log", "list", "ca65", "s65", "dbg", "gitignore", "vscode",
               "code-workspace", "sln", "proj", "el", "pas", "pyc", "bas65", "b65", "spec", "m65proj"):
        return "source"
    if ext in ("mod", "sid", "wav", "mp3", "ogg", "flac", "xm", "s3m", "it", "raw", "pcm", "8svx", "aiff", "aif"):
        return "audio"
    if ext in ("crt", "tap", "t64", "p00", "lnx", "g64", "nib"):
        return "c64-other"
    if ext in ("m65", "bin", "dat", "fpk", "iff", "rom", "chr", "spr", "pal", "fnt", "z3", "z4", "z5", "z8", "dta",
               "ovl", "lfl", "col", "scr", "map65"):
        return "data"
    if ext == "":
        return "noext"
    return "other:" + ext


def inventory(top):
    inv = []
    for root, dirs, files in os.walk(top):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            rel = os.path.relpath(p, top)
            if "__MACOSX" in rel.split(os.sep) or f == ".DS_Store" or f.startswith("._"):
                os.unlink(p)
                continue
            inv.append({"path": rel, "size": os.path.getsize(p), "crc": "%08x" % crc_file(p), "kind": kind_of(p)})
    return inv


SKIP_DIRS = {"src", "source", "sources", ".git", "midi", "soundtrack", "docs", "doc", "documentation",
             "examples", "example", "extern", "tools", "assets", "screenshots", "screenshot", "images",
             "__macosx", ".vscode", ".github", "include", "lib", "obj", "res", "gfx-src", "art", "build-tools",
             "paradroid65_soundtrack_flac", "paradroid65_soundtrack_mp3", "manual", "cover", "covers"}
AUDIO_OK = (".mod", ".sid", ".wav", ".raw", ".pcm", ".8svx", ".xm", ".s3m")
OTHER_OK = ("other:jgl", "other:mus", "other:scp", "other:img", "other:vhd", "other:cms", "other:pst")


def candidates(content):
    out = []
    for it in content:
        parts = it["path"].lower().split("/")
        if any(p in SKIP_DIRS or p.endswith("-sources.zip.d") or p.endswith("_src") or p.endswith("-src")
               for p in parts[:-1]):
            continue
        k = it["kind"]
        l = parts[-1]
        if k.startswith("image-") or k in ("prg", "cbmfile", "data") or k in OTHER_OK:
            out.append(it)
        elif k == "audio" and l.endswith(AUDIO_OK):
            out.append(it)
        elif k == "noext" and it["size"] <= 65538:
            out.append(it)
    sd = [it for it in out if "sd" in it["path"].lower().split("/")[:-1]
          or "sdcard" in it["path"].lower().split("/")[:-1]]
    return sd or out


# ---------------------------------------------------------------- names (3 Dec rules)
MAXN = 31
DIRMAX = 24
GENERIC = {"MEGA65", "BASIC", "DISK", "DISK1", "GAME", "DEMO", "MUSIC", "TEST", "MAIN", "TESTGAME", "11", "PROGRAM"}
TOPS = ("GAMES", "DEMOS", "APPS", "GFX", "MUSIC", "DEV", "UTILS", "MISC")
# entries whose own instructions put files at the card root (layout of 3 Dec; their paths name the
# package version, so a new version of one of them needs a review: fetch refuses it)
SPECIAL = {"69b079c7", "9782229a", "f8e12d93", "721e10bb"}


def ascii_fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if ord(c) < 128)


def strict(s, maxlen):
    s = ascii_fold(s).upper()
    s = re.sub(r"[^A-Z0-9]+", "-", s).strip("-")
    if len(s) > maxlen:
        cut = s[:maxlen + 1].rfind("-")
        s = s[:cut] if cut >= maxlen // 2 else s[:maxlen]
    return s.strip("-") or "X"


def file_name(orig, maxlen=MAXN, keep=False):
    base, ext = os.path.splitext(os.path.basename(orig))
    ext = re.sub(r"[^A-Z0-9]", "", ascii_fold(ext).upper())[:4]
    if keep:
        b = ascii_fold(base).upper()
        b = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", b).strip(" .")
    else:
        b = strict(base, maxlen)
    room = maxlen - (len(ext) + 1 if ext else 0)
    b = b[:room].rstrip(" .-") or "X"
    return b + ("." + ext if ext else "")


def uniq(name, used):
    if name.upper() not in used:
        used.add(name.upper())
        return name
    base, ext = os.path.splitext(name)
    k = 2
    while True:
        suf = "-%d" % k
        n = base[:MAXN - len(ext) - len(suf)] + suf + ext
        if n.upper() not in used:
            used.add(n.upper())
            return n
        k += 1


def looks_prg(p):
    n = os.path.getsize(p)
    if n < 3 or n > 65538:
        return False
    with open(p, "rb") as f:
        lo, hi = f.read(2)
    return lo in (0x00, 0x01) and hi in (0x04, 0x08, 0x10, 0x12, 0x1c, 0x20, 0x30, 0x40, 0x60, 0x80, 0xc0)


def used_names(layout_paths):
    used = collections.defaultdict(set)
    for p in layout_paths:
        parts = p.split("/")
        for i in range(len(parts)):
            used["/".join(parts[:i]).upper()].add(parts[i].upper())
    for t in TOPS + GENERATED:
        used[""].add(t)
    return used


def plan_placement(r, src_root, packdir, layout, used, byhash):
    """Lay out one entry (the 3 Dec rules, incrementally: names already in `used` stay taken).
    -> (placements [(src file, card path, original)], dropped, dup_of, note).  Packs loose program
    files into D81s in packdir."""
    top = TOPMAP.get(r["topdir"], r["topdir"])
    dropped, dup_of = [], []
    cands = candidates(r["content"])
    keep, loose, images = [], [], []
    for it in cands:
        p = os.path.join(src_root, it["path"])
        k = it["kind"]
        if k == "noext":
            if looks_prg(p):
                k = "prg"
            else:
                dropped.append([it["path"], "not a program"])
                continue
        if k.startswith("image-"):
            if k[6:] in ("d81", "d64", "d71", "d65") and hyppo_mountable(p):
                images.append(it)
                keep.append(it)
            else:
                dropped.append([it["path"], "image type/size HYPPO cannot mount (%s)" % k])
        elif k in ("prg", "cbmfile"):
            loose.append(it)
        else:
            keep.append(it)
    for it in r["content"]:
        if it not in cands:
            dropped.append([it["path"], it["kind"]])
    inside = set()
    for it in images:
        try:
            for n, t, d in read_cbm_files(os.path.join(src_root, it["path"])):
                inside.add(d)
        except Exception:
            pass
    rest = []
    for it in loose:
        with open(os.path.join(src_root, it["path"]), "rb") as f:
            if f.read() in inside:
                dropped.append([it["path"], "same bytes inside an image of this entry"])
            else:
                rest.append(it)
    produced = []
    for it in keep:
        produced.append((os.path.join(src_root, it["path"]), it["path"], True, it["path"],
                         (it["size"], int(it["crc"], 16))))
    if rest:
        disks, cur, blocks = [], [], 0
        for it in rest:
            b = (it["size"] + 253) // 254
            if cur and (blocks + b > 3160 or len(cur) >= 290):
                disks.append(cur)
                cur, blocks = [], 0
            cur.append(it)
            blocks += b
        disks.append(cur)
        base = strict(r["title"], 26 if len(disks) == 1 else 25)
        if images:
            base = strict(r["title"], 21) + "-PRGS"
        os.makedirs(packdir, exist_ok=True)
        for i, d in enumerate(disks):
            nm = base + ("" if len(disks) == 1 else str(i + 1)) + ".D81"
            out = os.path.join(packdir, "%d.D81" % i)
            make_d81(out, [(os.path.join(src_root, x["path"]), os.path.splitext(os.path.basename(x["path"]))[0])
                           for x in d], r["title"])
            produced.append((out, nm, False, "packed into D81: " + ", ".join(x["path"] for x in d), None))
    # 2026-12-16 addition: the same bytes twice inside one entry (e.g. a release D81 also inside the
    # bundled source tree) are placed once (the 3 Dec rules removed only duplicates across entries)
    first_of, dedup = {}, []
    for x in produced:
        if x[4] and x[4] in first_of:
            dup_of.append([x[3], "same entry: " + first_of[x[4]]])
            continue
        if x[4]:
            first_of[x[4]] = x[3]
        dedup.append(x)
    produced = dedup
    final = []
    is_img = lambda x: x[1].upper().endswith(IMAGE_EXT)
    new_image = any(is_img(x) and not (x[4] and x[4] in byhash) for x in produced)
    for x in produced:
        if new_image and not is_img(x) and not x[1].upper().endswith(".PRG"):
            final.append(x)
        elif x[4] and x[4] in byhash:
            dup_of.append([x[3], byhash[x[4]]])
        else:
            final.append(x)
    if not final:
        return [], dropped, dup_of, ("nothing placed (%s)" % ("all files already on the card" if dup_of
                                                             else "no MEGA65 payload"))
    out = []
    if len(final) == 1:
        src, want, keepname, orig, key = final[0]
        nm = file_name(want, keep=False)
        if os.path.splitext(nm)[0] in GENERIC:
            nm = strict(r["title"], 26) + os.path.splitext(nm)[1]
        nm = uniq(nm, used[top.upper()])
        out.append((src, top + "/" + nm, orig))
    else:
        dn = uniq(strict(r["title"], DIRMAX), used[top.upper()])
        d = top + "/" + dn
        for src, want, keepname, orig, key in final:
            nm = uniq(file_name(os.path.basename(want), keep=keepname), used[d.upper()])
            out.append((src, d + "/" + nm, orig))
    for src, rel, orig in out:
        parts = rel.split("/")
        for i in range(len(parts)):
            used["/".join(parts[:i]).upper()].add(parts[i].upper())
    return out, dropped, dup_of, "placed %d file(s)" % len(out)


# ====================================================================== the state folder
def link_or_copy(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.lexists(dst):
        os.unlink(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def link_tree(src, dst):
    for root, dirs, files in os.walk(src):
        for f in files:
            p = os.path.join(root, f)
            if os.path.islink(p):
                continue
            link_or_copy(p, os.path.join(dst, os.path.relpath(p, src)))


class State:
    def __init__(self, d):
        if not d:
            raise Fail("no state folder: --state DIR or $M65_FILEHOST_STATE", EXIT_USAGE)
        self.d = os.path.abspath(d)
        self.s = read_json(self.p("state.json"))
        self._layout = None

    def p(self, *rel):
        return os.path.join(self.d, *rel)

    def need(self):
        if self.s is None:
            raise Fail("state folder %s holds no state.json: run `import` first" % self.d, EXIT_USAGE)
        return self

    @property
    def entries(self):
        return self.s["entries"]

    def save(self):
        self.s["saved"] = now_iso()
        write_json(self.p("state.json"), self.s)

    @property
    def layout(self):
        if self._layout is None:
            self._layout = read_json(self.p("layout.json"), {})
        return self._layout

    def save_layout(self):
        write_json(self.p("layout.json"), self._layout)

    def manifest(self, vol):
        return read_json(self.p("cards", vol + ".json"), {"card": vol, "files": {}, "foreign": {}, "runs": []})

    def save_manifest(self, vol, m):
        write_json(self.p("cards", vol + ".json"), m)

    def journal(self, vol):
        return read_json(self.p("cards", vol + ".journal.json"))

    def save_journal(self, vol, j):
        path = self.p("cards", vol + ".journal.json")
        if j is None:
            if os.path.exists(path):
                os.unlink(path)
        else:
            write_json(path, j)


def remember(st, path, meta):
    """every file content ever laid out at a path (adopt accepts any of them as ours)"""
    k = st.s.setdefault("known", {}).setdefault(path, [])
    if not any(x["sha256"] == meta["sha256"] for x in k):
        k.append({f: meta.get(f) for f in ("sha256", "size", "publicid", "versionid", "title", "author",
                                           "version", "original")})


def layout_meta(r, path, src_abs, orig, state):
    return {"publicid": r["publicid"], "versionid": r.get("versionid", ""), "title": r["title"],
            "author": r.get("author", ""), "version": r.get("version", ""), "original": orig,
            "size": os.path.getsize(src_abs), "sha256": sha256_file(src_abs),
            "crc": "%08x" % crc_file(src_abs), "src": "tree/" + path}


# ====================================================================== import (the 3 Dec folder)
def cmd_import(a, st):
    src = os.path.abspath(a.from_dir)
    for need in ("catalog.json", "layout.json", "card", "site/readfilespublic.json"):
        if not os.path.exists(os.path.join(src, need)):
            raise Fail("%s: no %s (not a catalogue folder of the 3 Dec tools)" % (src, need), EXIT_USAGE)
    if st.s is not None and not a.force:
        raise Fail("state folder %s already holds a state (--force to import again)" % st.d, EXIT_USAGE)
    cat = read_json(os.path.join(src, "catalog.json"))
    lay = read_json(os.path.join(src, "layout.json"))
    LOG("import from %s: %d catalogue entries, %d laid-out files" % (src, len(cat), len(lay)))
    if a.dry_run:
        LOG("dry run: nothing written")
        return EXIT_OK
    entries = {}
    for r in cat:
        rec = dict(r)
        pid, vid = r["publicid"], r.get("versionid", "unknown")
        fn = os.path.basename(r.get("filename", "")) or "file"
        dl = os.path.join(src, "dl", pid, fn)
        if r.get("dl_ok") and os.path.exists(dl):
            rel = os.path.join("dl", pid, vid, fn)
            link_or_copy(dl, st.p(rel))
            rec["dl_path"] = rel
        x = os.path.join(src, "work", "x", pid)
        if os.path.isdir(x):
            rel = os.path.join("x", pid, vid)
            link_tree(x, st.p(rel))
            rec["x_path"] = rel
        for i in range(10):
            pk = os.path.join(src, "work", "packed", "%s_%d.D81" % (pid, i))
            if os.path.exists(pk):
                link_or_copy(pk, st.p("packed", pid, vid, "%d.D81" % i))
        entries[pid] = rec
    lst = os.path.join(src, "site", "readfilespublic.json")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(os.path.getmtime(lst)))
    link_or_copy(lst, st.p("listings", stamp + ".json"))
    for kind in ("details", "versions"):
        d = os.path.join(src, "site", kind)
        if os.path.isdir(d):
            for f in os.listdir(d):
                pid = f[:-5]
                vid = entries.get(pid, {}).get("versionid", "unknown")
                link_or_copy(os.path.join(d, f), st.p(kind, pid, (vid if kind == "details" else stamp) + ".json"))
    layout = {}
    for path, meta in sorted(lay.items()):
        tf = os.path.join(src, "card", path)
        if not os.path.exists(tf):
            raise Fail("layout.json names %s, missing in card/" % path)
        link_or_copy(tf, st.p("tree", path))
        r = entries.get(meta.get("publicid"), {"publicid": meta.get("publicid"), "title": meta["title"]})
        m = layout_meta(dict(r, title=meta["title"], author=meta.get("author", ""),
                             version=meta.get("version", "")), path, tf, meta.get("original", ""), st)
        layout[path] = m
    known = {}
    idx = os.path.join(src, "card", "INDEX.TXT")
    if os.path.exists(idx):
        link_or_copy(idx, st.p("generated", "INDEX.TXT." + stamp))
        known["INDEX.TXT"] = [sha256_file(idx)]
    st.s = {"version": STATE_VERSION, "created": now_iso(), "imported_from": src, "entries": entries,
            "listing": os.path.join("listings", stamp + ".json"), "listing_date": stamp,
            "generated_known": known}
    st._layout = layout
    for p, m in layout.items():
        remember(st, p, m)
    st.save_layout()
    st.save()
    LOG("state written: %d entries (%d included), %d laid-out files (%s)" % (
        len(entries), sum(1 for r in entries.values() if r.get("decision") == "include"), len(layout),
        fmt_mb(sum(m["size"] for m in layout.values()))))
    return EXIT_OK


# ====================================================================== plan
def entry_files(layout, pid):
    return sorted(p for p, m in layout.items() if m.get("publicid") == pid)


def cmd_plan(a, st):
    st.need()
    fh = Filehost()
    LOG("refreshing the public listing (%s)" % FILEHOST)
    listing = fh.post("readfilespublic.php")
    if not isinstance(listing, list) or not listing or "fileid" not in listing[0]:
        raise Fail("unexpected listing answer", EXIT_HOST)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    write_json(st.p("listings", stamp + ".json"), listing)
    cmp_ = compare_listing(st.entries, listing)
    LOG("listing: %d entries; state: %d; new %d, newer version %d, removed %d, unchanged %d" % (
        len(listing), len(st.entries), len(cmp_["new"]), len(cmp_["updated"]), len(cmp_["removed"]),
        len(cmp_["unchanged"])))
    recs, errors = [], 0
    for row, old in [(e, None) for e in cmp_["new"]] + [(e, o) for o, e in cmp_["updated"]]:
        fid = row["fileid"]
        try:
            det = fh.post("readfiledetail.php", {"fileid": fid})
            vers = fh.post("readversionlistpublic.php", {"fileid": fid})
            errors = 0
        except Fail:
            raise
        except Exception as ex:
            LOG("detail of %s (%s): %s" % (fid, html.unescape(row.get("title", "")), ex))
            errors += 1
            if errors >= 5:
                raise Fail("5 consecutive errors from the Filehost: stopping", EXIT_HOST)
            continue
        det = det[0] if isinstance(det, list) and det else det
        write_json(st.p("details", fid, "%s.json" % det.get("versionid", "unknown")), det)
        write_json(st.p("versions", fid, stamp + ".json"), vers)
        rec = record_from_detail(det, vers)
        rec["list_location_matches_detail"] = row.get("location") == det.get("location")
        recs.append({"kind": "updated" if old else "new", "rec": rec,
                     "old": None if old is None else {k: old.get(k) for k in (
                         "versionid", "version", "published", "decision", "size", "intro")}})
    plan = {"made": now_iso(), "listing": os.path.join("listings", stamp + ".json"), "listing_date": stamp,
            "items": recs, "removed": [r["publicid"] for r in cmp_["removed"]],
            "unchanged": len(cmp_["unchanged"]), "requests": fh.requests}
    write_json(st.p("plan.json"), plan)
    print_plan(plan, st)
    if a.host:
        LOG("")
        card_report(a, st, dry=True)
    return EXIT_OK


def print_plan(plan, st):
    lay = st.layout
    inc_new = [i for i in plan["items"] if i["kind"] == "new" and i["rec"]["decision"] == "include"]
    inc_upd = [i for i in plan["items"] if i["kind"] == "updated" and i["rec"]["decision"] == "include"]
    exc = [i for i in plan["items"] if i["rec"]["decision"] != "include"]
    dl = sum(i["rec"].get("size", 0) for i in inc_new + inc_upd)
    LOG("")
    LOG("PLAN (%s; %d Filehost requests)" % (plan["made"], plan["requests"]))
    LOG("downloads: %d entries, %s (%d bytes)" % (len(inc_new) + len(inc_upd), fmt_mb(dl), dl))
    LOG("")
    LOG("NEW entries, included (%d):" % len(inc_new))
    for i in sorted(inc_new, key=lambda i: i["rec"]["title"].lower()):
        r = i["rec"]
        LOG("  + %-44s v%-8s %10d B  %s/%s -> %s" % (r["title"][:44], r.get("version", ""), r["size"],
                                                     r["category"], r["type"], TOPMAP.get(r["topdir"], r["topdir"])))
    LOG("")
    LOG("NEWER VERSION, included (%d):" % len(inc_upd))
    old_bytes = 0
    for i in sorted(inc_upd, key=lambda i: i["rec"]["title"].lower()):
        r, o = i["rec"], i["old"]
        files = entry_files(lay, r["publicid"])
        ob = sum(lay[p]["size"] for p in files)
        old_bytes += ob
        LOG("  * %-44s v%s (%s) -> v%s (%s), download %d B" % (r["title"][:44], o.get("version"), o.get("published"),
                                                             r.get("version"), r.get("published"), r["size"]))
        if o.get("decision") != "include":
            LOG("      was not included before (%s)" % o.get("decision"))
        for p in files:
            LOG("      card now: %s (%d B)" % (p, lay[p]["size"]))
        if not files:
            LOG("      card now: nothing placed for it")
        if r["publicid"][:8] in SPECIAL or o.get("intro") == "is-intro-collection":
            LOG("      NOTE: its 3 Dec layout is package-specific (card root): fetch leaves it for a review")
    LOG("")
    LOG("REMOVED from the Filehost (%d): their card files stay unless apply --delete" % len(plan["removed"]))
    rb = 0
    for pid in plan["removed"]:
        r = st.entries.get(pid, {})
        files = entry_files(lay, pid)
        rb += sum(lay[p]["size"] for p in files)
        LOG("  - %s (%s): %s" % (r.get("title", pid), r.get("decision"), ", ".join(files) or "nothing on the card"))
    LOG("")
    LOG("new or updated entries NOT included (%d):" % len(exc))
    for i in sorted(exc, key=lambda i: i["rec"]["title"].lower()):
        r = i["rec"]
        LOG("  . %-44s %s (%s/%s, %s)" % (r["title"][:44], r["reason"], r.get("category"), r.get("type"),
                                         r.get("os")))
    LOG("")
    LOG("card (before fetch, estimated): adds ~%s (new entries' downloads), replacements of %d entries "
        "(old files %s), removals listed %s; exact file lists after fetch: plan --host or apply --dry-run" % (
            fmt_mb(sum(i["rec"]["size"] for i in inc_new)), len(inc_upd), fmt_mb(old_bytes), fmt_mb(rb)))
    LOG("unchanged entries: %d" % plan["unchanged"])


# ====================================================================== fetch
def zip_listing_remote(fh, url, size):
    """the central directory of a remote zip through HTTP Range -> [(name, csize, usize, crc)] or None"""
    tail = min(size, 70000)
    data = fh.open(url, "bytes=%d-%d" % (size - tail, size - 1)).read()
    i = data.rfind(b"PK\x05\x06")
    if i < 0:
        return None
    n = struct.unpack("<H", data[i + 10:i + 12])[0]
    cdsize, cdoff = struct.unpack("<II", data[i + 12:i + 20])
    if cdoff == 0xffffffff or n == 0xffff:
        j = data.rfind(b"PK\x06\x06")
        if j < 0:
            return None
        n, cdsize, cdoff = struct.unpack("<QQQ", data[j + 32:j + 56])
    if cdoff >= size - tail:
        cd = data[cdoff - (size - tail): cdoff - (size - tail) + cdsize]
    else:
        cd = fh.open(url, "bytes=%d-%d" % (cdoff, cdoff + cdsize - 1)).read()
    out, p = [], 0
    while p + 46 <= len(cd) and cd[p:p + 4] == b"PK\x01\x02":
        crc, cs, us = struct.unpack("<III", cd[p + 16:p + 28])
        nl, el, cl = struct.unpack("<HHH", cd[p + 28:p + 34])
        name = cd[p + 46:p + 46 + nl].decode("cp437", "replace")
        extra = cd[p + 46 + nl:p + 46 + nl + el]
        if us == 0xffffffff or cs == 0xffffffff:
            q = 0
            while q + 4 <= len(extra):
                hid, hl = struct.unpack("<HH", extra[q:q + 4])
                if hid == 1:
                    vals = struct.unpack("<%dQ" % (hl // 8), extra[q + 4:q + 4 + (hl // 8) * 8])
                    k = 0
                    if us == 0xffffffff:
                        us = vals[k]
                        k += 1
                    if cs == 0xffffffff:
                        cs = vals[k]
                q += 4 + hl
        out.append((name, cs, us, crc))
        p += 46 + nl + el + cl
    return out


def intro_pid(st):
    return next((k for k, r in st.entries.items() if r.get("intro") == "is-intro-collection"), None)


def drop_entry(st, pid):
    lay = st.layout
    gone = entry_files(lay, pid)
    for p in gone:
        del lay[p]
        t = st.p("tree", p)
        if os.path.lexists(t):
            os.unlink(t)
    return gone


def needs_review(st, rec):
    old = st.entries.get(rec["publicid"], {})
    if rec["publicid"][:8] in SPECIAL:
        return "its 3 Dec layout follows the package's own card-root instructions (paths name the version)"
    if old.get("intro") == "is-intro-collection" or rec["title"].startswith("ALL INTRO DISKS"):
        return "the intro collection is the card root (the MEGA65's own menu disks)"
    return None


def cmd_fetch(a, st):
    st.need()
    plan = read_json(st.p("plan.json"))
    if not plan:
        raise Fail("no plan: run `plan` first", EXIT_USAGE)
    lay = st.layout
    before = {p: m["sha256"] for p, m in lay.items()}
    items = sorted(plan["items"], key=lambda i: i["rec"].get("size", 0))
    want = [i for i in items if i["rec"]["decision"] == "include" and not needs_review(st, i["rec"])]
    total = sum(i["rec"]["size"] for i in want)
    free = shutil.disk_usage(st.d).free
    LOG("fetch: %d entries to download, %s; free on the state's disk %s" % (len(want), fmt_mb(total), fmt_mb(free)))
    if total > a.budget_mb * 1e6:
        raise Fail("downloads %s exceed --budget-mb %d" % (fmt_mb(total), a.budget_mb), EXIT_USAGE)
    if free - 3 * total < a.min_free_mb * 1e6:
        raise Fail("not enough free disk (need 3x the downloads + --min-free-mb %d)" % a.min_free_mb)
    if a.dry_run:
        for i in want:
            LOG("  would download %s v%s (%d B)" % (i["rec"]["title"], i["rec"].get("version"), i["rec"]["size"]))
        for i in items:
            why = needs_review(st, i["rec"]) if i["rec"]["decision"] == "include" else None
            if why:
                LOG("  left for a review: %s (%s)" % (i["rec"]["title"], why))
        LOG("dry run: nothing downloaded or changed")
        return EXIT_OK
    fh = Filehost()
    ipid = intro_pid(st)
    intro_keys = {(m["size"], int(m["crc"], 16)): p for p, m in lay.items() if m.get("publicid") == ipid}
    errors, review, failed = 0, [], []
    for it in items:
        rec = dict(it["rec"])
        pid, vid = rec["publicid"], rec.get("versionid", "unknown")
        old = st.entries.get(pid)
        if old and old.get("versionid") != vid:
            rec["previous"] = {"versionid": old.get("versionid"), "version": old.get("version"),
                               "card_files": entry_files(lay, pid)}
        elif old and old.get("previous"):
            rec["previous"] = old["previous"]          # fetch run again for the same version
        if rec["decision"] != "include":
            if old and old.get("decision") == "include":
                LOG("%s: no longer included (%s): its files leave the layout" % (rec["title"], rec["reason"]))
                drop_entry(st, pid)
            st.entries[pid] = rec
            st.save_layout()
            st.save()
            continue
        why = needs_review(st, rec)
        if why:
            LOG("REVIEW %s v%s: not laid out automatically: %s" % (rec["title"], rec.get("version"), why))
            review.append(rec["title"])
            continue
        fn = os.path.basename(rec.get("filename", "")) or "file"
        dl_rel = os.path.join("dl", pid, vid, fn)
        path = st.p(dl_rel)
        try:
            if not (os.path.exists(path) and os.path.getsize(path) == rec["size"]):
                if fn.lower().endswith(".zip") and rec["size"] > 5_000_000:
                    lst = zip_listing_remote(fh, rec["url"], rec["size"])
                    if lst is not None:
                        usum = sum(x[2] for x in lst)
                        rec["zip_members"] = [[x[0], x[2], "%08x" % x[3]] for x in lst]
                        if usum > UNPACK_LIMIT:
                            rec["dl_ok"] = False
                            rec["note"] = "skip: listed uncompressed %d bytes > 500 MB" % usum
                            LOG("SKIP %s: %s" % (rec["title"], rec["note"]))
                            drop_entry(st, pid)
                            st.entries[pid] = rec
                            st.save_layout()
                            st.save()
                            continue
                        files = [x for x in lst if not x[0].endswith("/")]
                        hits = [intro_keys.get((x[2], x[3])) for x in files]
                        if files and all(hits):
                            rec["intro"] = "duplicate-all"
                            rec["note"] = "all %d members are in the intro collection" % len(files)
                            LOG("INTRO-DUP %s: %s" % (rec["title"], rec["note"]))
                            drop_entry(st, pid)
                            st.entries[pid] = rec
                            st.save_layout()
                            st.save()
                            continue
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = path + ".part"
                t0 = time.time()
                with fh.open(rec["url"]) as resp, open(tmp, "wb") as f:
                    shutil.copyfileobj(resp, f, 1 << 20)
                got = os.path.getsize(tmp)
                if got != rec["size"]:
                    os.replace(tmp, path + ".badsize")
                    raise RuntimeError("size mismatch: API %d, got %d" % (rec["size"], got))
                os.replace(tmp, path)
                LOG("OK %s v%s: %d B in %.1f s" % (rec["title"], rec.get("version"), got, time.time() - t0))
            errors = 0
        except Fail:
            raise
        except Exception as ex:
            LOG("DOWNLOAD FAILED %s: %s" % (rec["title"], ex))
            failed.append(rec["title"])
            errors += 1
            if errors >= 3:
                raise Fail("3 consecutive download errors: stopping", EXIT_HOST)
            continue
        rec.update(sha256=sha256_file(path), dl_size=rec["size"], dl_ok=True, dl_path=dl_rel)
        same = next((r for k, r in st.entries.items() if k != pid and r.get("sha256") == rec["sha256"]
                     and r.get("decision") == "include" and not r.get("gone")), None)
        if same:
            rec["same_download_as"] = same["title"]
            rec["placement"] = "nothing placed (same download file as %s)" % same["title"]
            drop_entry(st, pid)
            st.entries[pid] = rec
            st.save_layout()
            st.save()
            continue
        x_rel = os.path.join("x", pid, vid)
        xdir = st.p(x_rel)
        if os.path.exists(xdir):
            shutil.rmtree(xdir)
        try:
            if is_archive(path):
                extract(path, xdir)
                unpack_tree(xdir, 1)
            else:
                os.makedirs(xdir)
                link_or_copy(path, os.path.join(xdir, os.path.basename(path)))
            rec["content"] = inventory(xdir)
        except Exception as ex:
            shutil.rmtree(xdir, ignore_errors=True)
            LOG("UNPACK FAILED %s: %s (the card keeps what it has)" % (rec["title"], ex))
            failed.append(rec["title"])
            continue
        rec["x_path"] = x_rel
        old_paths = entry_files(lay, pid)
        rest = [p for p in lay if p not in set(old_paths)]
        used = used_names(rest)
        byhash = {(lay[p]["size"], int(lay[p]["crc"], 16)): p for p in rest}
        packdir = st.p("packed", pid, vid)
        if os.path.exists(packdir):
            shutil.rmtree(packdir)
        placements, dropped, dup_of, note = plan_placement(rec, xdir, packdir, lay, used, byhash)
        drop_entry(st, pid)
        base = os.path.basename(rec["filename"])
        for src, rel, orig in placements:
            link_or_copy(src, st.p("tree", rel))
            lay[rel] = layout_meta(rec, rel, st.p("tree", rel), base + ("" if orig == base else " :: " + orig), st)
            remember(st, rel, lay[rel])
        rec.update(card_files=[rel for _, rel, _ in placements], dropped=dropped, dup_of=dup_of, placement=note)
        st.entries[pid] = rec
        st.save_layout()
        st.save()
        LOG("   %s: %s %s" % (rec["title"], note, ", ".join(rec["card_files"])))
    for pid in plan["removed"]:
        r = st.entries.get(pid)
        if r and not r.get("gone"):
            gone = drop_entry(st, pid)
            r["gone"] = now_iso()
            LOG("removed from the Filehost: %s; leaves the layout: %s" % (r.get("title"), ", ".join(gone) or "-"))
    st.s["listing"], st.s["listing_date"] = plan["listing"], plan["listing_date"]
    st.save_layout()
    st.save()
    plan["fetched"] = now_iso()
    write_json(st.p("plan.json"), plan)
    after = {p: m["sha256"] for p, m in lay.items()}
    add = sorted(p for p in after if p not in before)
    rep = sorted(p for p in after if p in before and after[p] != before[p])
    rem = sorted(p for p in before if p not in after)
    LOG("")
    LOG("layout now %d files, %s: new paths %d (%s), new content at an old path %d (%s), paths gone %d" % (
        len(lay), fmt_mb(sum(m["size"] for m in lay.values())), len(add), fmt_mb(sum(lay[p]["size"] for p in add)),
        len(rep), fmt_mb(sum(lay[p]["size"] for p in rep)), len(rem)))
    for p in add:
        LOG("  + %s (%d B)" % (p, lay[p]["size"]))
    for p in rep:
        LOG("  * %s (%d B)" % (p, lay[p]["size"]))
    for p in rem:
        LOG("  - %s" % p)
    if review:
        LOG("left for a review (not laid out): %s" % "; ".join(review))
    if failed:
        LOG("FAILED: %s" % "; ".join(failed))
        return EXIT_HOST
    return EXIT_OK


# ====================================================================== the card: report, adopt, apply, verify
def oneline(s, n=150):
    s = re.sub(r"<[^>]+>", " ", html.unescape(s or ""))
    s = ascii_fold(re.sub(r"\s+", " ", s)).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", s)
    if m and len(m.group(1)) >= 20:
        s = m.group(1)
    return s if len(s) <= n else s[:n - 3].rstrip() + "..."


def catalogue_text(st, files, when):
    """CATALOG.TXT: the collection files on this card (manifest), grouped by folder and entry"""
    by = collections.defaultdict(list)
    for p, v in files.items():
        if v.get("kind") == "generated":
            continue
        by[v.get("publicid")].append(p)
    sections = collections.defaultdict(list)
    for pid, paths in by.items():
        top = sorted(paths)[0].split("/")[0] if "/" in sorted(paths)[0] else "(card root)"
        sections[top].append(pid)
    n_files = sum(len(v) for v in by.values())
    L = ["MEGA65 FILEHOST COLLECTION ON THIS CARD - CATALOGUE",
         "Source: %s (public entries; no ROMs, cores or firmware). Updated %s by m65filehost.py." % (FILEHOST, when),
         "%d entries, %d files.  Per entry: title, version, date, author; category, one line of the" % (
             len(by), n_files),
         "description; the files on the card.",
         "BASIC 65: CHDIR \"GAMES\",U12 (CHDIR \"..\",U12 back), MOUNT \"NAME.D81\", DIR, then RUN \"...\" or BOOT.",
         "Long file names are on: MOUNT the name exactly as listed.  Freezer (hold RESTORE): the disk chooser",
         "of drive 8 browses the folders.  Entries with data files sit in their own folder beside their D81:",
         "CHDIR into it before MOUNT.",
         ""]
    order = ["(card root)"] + [t for t in TOPS] + sorted(k for k in sections if k not in TOPS and k != "(card root)")
    for top in order:
        if top not in sections:
            continue
        L.append("=" * 78)
        L.append(top if top != "(card root)" else "CARD ROOT")
        L.append("=" * 78)
        for pid in sorted(sections[top], key=lambda k: (st.entries.get(k, {}).get("title") or "").lower()):
            r = st.entries.get(pid, {})
            fv = files[by[pid][0]]
            title = r.get("title") or fv.get("title") or pid
            ver = r.get("version") or fv.get("version", "")
            L.append("%s%s%s%s" % (title, ("  v" + ver) if ver else "",
                                   ("  (" + r["published"] + ")") if r.get("published") else "",
                                   ("  - " + r["author"]) if r.get("author") else ""))
            notes = []
            if r.get("gone"):
                notes.append("no longer on the Filehost")
            old = lambda v: bool(r.get("versionid") and v.get("versionid") and v["versionid"] != r["versionid"])
            cat = html.unescape("%s/%s" % (r.get("category", ""), r.get("type", ""))) if r.get("category") else ""
            d = oneline(r.get("description", ""))
            if cat or d:
                L.append("    " + "  ".join(x for x in (cat + "." if cat else "", d) if x))
            if notes:
                L.append("    (" + "; ".join(notes) + ")")
            for p in sorted(by[pid], key=str.upper):
                v = files[p]
                L.append("    %-50s %9d%s" % (p, v["size"], ("  (older version%s, left on the card)" % (
                    " v" + v["version"] if v.get("version") else "")) if old(v) else ""))
        L.append("")
    return "\r\n".join(ascii_fold(l) for l in L) + "\r\n"


def index_text(st, files, when):
    """INDEX.TXT in the 3 Dec format, from what is on the card"""
    lines = ["MEGA65 FILEHOST COLLECTION - CARD INDEX",
             "Source: %s (public entries), staged 2026-12-03, updated %s." % (FILEHOST, when[:10]),
             "Root: the ALL INTRO DISKS collection (MOUNT \"MEGA65.D81\" + BOOT for its menu), unchanged,",
             "plus CMOS/, MOS65 (GOMOS65.PRG ...), SIMON65/ whose packages require the root.",
             "Directories: GAMES DEMOS APPS GFX MUSIC DEV UTILS MISC.  Full catalogue: CATALOG.TXT.",
             "BASIC 65: CHDIR \"GAMES\",U12 ... CHDIR \"..\",U12, MOUNT \"NAME.D81\", DIR, then DLOAD/RUN or BOOT.",
             "Freezer (hold RESTORE): drive 8 disk chooser browses directories (shown as /NAME).",
             "Entries with data files (BIN, JGL, MUS ...) sit in their own directory beside their D81:",
             "change into that directory before mounting.", ""]
    ipid = intro_pid(st)
    for p in sorted(files, key=str.upper):
        v = files[p]
        if v.get("kind") == "generated" or v.get("publicid") == ipid:
            continue
        lines.append("%-44s %s%s - %s" % (p, v.get("title", ""), (" v" + v["version"]) if v.get("version") else "",
                                          v.get("author", "")))
    return "\r\n".join(ascii_fold(l) for l in lines) + "\r\n"


def all_manifest_paths(st):
    out = set()
    d = st.p("cards")
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.endswith(".json") and not f.endswith(".journal.json"):
                out |= set(read_json(os.path.join(d, f), {}).get("files", {}))
    return out


def man_rec(meta, path, card_file, how):
    return {"path": path, "size": card_file["size"], "sha256": card_file["sha256"],
            "publicid": meta.get("publicid"), "versionid": meta.get("versionid"), "title": meta.get("title", ""),
            "author": meta.get("author", ""), "version": meta.get("version", ""),
            "kind": meta.get("kind", "file"), "how": how, "date": now_iso(), "card_date": card_file.get("date")}


def cmd_scan(a, st):
    rig = Rig(a.host, device=a.device)
    s = rig.scan("*" if a.hash else None)
    json.dump(s, sys.stdout, indent=1)
    print()
    return EXIT_OK


def cmd_adopt(a, st):
    st.need()
    rig = Rig(a.host, device=a.device)
    lay = st.layout
    kn = st.s.get("known", {})
    s = rig.scan(sorted(set(lay) | set(kn) | set(GENERATED)))
    vol, card = card_id(s), card_index(s)
    m = st.manifest(vol)
    known = st.s.get("generated_known", {})
    adopted, foreign, prot, absent = [], [], [], []
    for p in sorted(set(lay) | set(kn)):
        c = card.get(p.upper())
        cands = ([lay[p]] if p in lay else []) + kn.get(p, [])
        meta = next((x for x in cands if c is not None and c.get("sha256") == x["sha256"]), None)
        if c is None:
            if p in lay:
                absent.append(p)
        elif protected(p):
            prot.append(p)
        elif meta is not None:
            if c["path"] not in m["files"]:
                m["files"][c["path"]] = man_rec(meta, c["path"], c, "adopted")
                adopted.append(c["path"])
        else:
            foreign.append(p)
            m["foreign"][p] = {"card_sha256": c.get("sha256"), "date": now_iso()}
    for g in GENERATED:
        c = card.get(g)
        if c and c.get("sha256") in known.get(g, []) and c["path"] not in m["files"]:
            m["files"][c["path"]] = man_rec({"kind": "generated", "title": g}, c["path"], c, "adopted")
            adopted.append(c["path"])
    LOG("card %s (%s) on %s: adopted %d files (%s), already in the manifest %d" % (
        vol, s["label"], a.host, len(adopted), fmt_mb(sum(card[p.upper()]["size"] for p in adopted)),
        len(m["files"]) - len(adopted)))
    LOG("left out: protected system files %d (%s); different from the layout (user-changed / not ours) %d (%s); "
        "not on the card %d" % (len(prot), ", ".join(prot), len(foreign), ", ".join(foreign), len(absent)))
    if a.dry_run:
        LOG("dry run: manifest not written")
        return EXIT_OK
    m["runs"].append({"cmd": "adopt", "date": now_iso(), "host": a.host, "adopted": len(adopted)})
    st.save_manifest(vol, m)
    return EXIT_OK


def card_report(a, st, dry):
    """scan (hashes of everything the layout / manifests name), the operations, printed -> context"""
    rig = Rig(a.host, device=a.device)
    lay = st.layout
    s = rig.scan(sorted(set(lay) | all_manifest_paths(st) | set(GENERATED)))
    vol, card = card_id(s), card_index(s)
    m = st.manifest(vol)
    j = st.journal(vol)
    licensed = [o["path"] for o in (j or {}).get("ops", []) if o.get("status") != "done"]
    res = card_ops(lay, {p: v for p, v in m["files"].items() if v.get("kind") != "generated"}, card, licensed,
                   delete=getattr(a, "delete", False), readd=getattr(a, "readd", False))
    sz = lambda ps: sum(lay[p]["size"] if p in lay else m["files"][p]["size"] for p in ps)
    LOG("card %s (%s) on %s: %d files, %s free; manifest %d files%s" % (
        vol, s["label"], a.host, sum(1 for f in s["files"] if not f["dir"]), fmt_mb(s["free_bytes"]),
        len(m["files"]), "; an interrupted apply is resumed (%d paths)" % len(licensed) if licensed else ""))
    if not m["files"]:
        LOG("NO MANIFEST for this card: run `adopt --host %s` first" % a.host)
    for k, label in (("add", "ADD"), ("replace", "REPLACE"), ("remove", "DELETE (--delete)"),
                     ("left", "LEFT on the card (not wanted any more; apply --delete removes unchanged ones)"),
                     ("blocked", "BLOCKED (differs from the layout and not ours unchanged: left alone)"),
                     ("missing", "MISSING (ours, gone from the card: not re-added without --readd)"),
                     ("skipped_protected", "PROTECTED (system files: never touched)"),
                     ("drop", "manifest entries whose file is gone")):
        ps = res[k]
        LOG("%-10s %4d files %10s%s" % (k, len(ps), fmt_mb(sz(ps)) if k != "drop" else "",
                                        "  " + label if ps else ""))
        if k in ("add", "replace", "remove", "left", "blocked", "missing") and ps and (a.verbose or len(ps) <= 40):
            for p in ps:
                LOG("    %s (%d B)" % (p, lay[p]["size"] if p in lay else m["files"][p]["size"]))
    LOG("same       %4d files (already as laid out)" % len(res["same"]))
    return {"rig": rig, "scan": s, "vol": vol, "card": card, "manifest": m, "journal": j, "res": res,
            "licensed": licensed}


def batches_of(ops, max_files=40, max_bytes=24_000_000):
    out, cur, b = [], [], 0
    for o in ops:
        if cur and (len(cur) >= max_files or b + o.get("size", 0) > max_bytes):
            out.append(cur)
            cur, b = [], 0
        cur.append(o)
        b += o.get("size", 0)
    if cur:
        out.append(cur)
    return out


def ftp_commands(batch, dirs, stage_names):
    """mega65_ftp commands for one batch; dirs = set of the card's directories (upper case), updated"""
    cmds, cur = [], None
    for o in batch:
        parts = o["path"].split("/")
        for i in range(1, len(parts) if o["op"] == "put" else 1):
            d = "/".join(parts[:i])
            if d.upper() not in dirs:
                parent = "/".join(parts[:i - 1])
                cmds += ['cd "/%s"' % parent, 'mkdir "%s"' % parts[i - 1]]
                cur = parent
                dirs.add(d.upper())
        d = "/".join(parts[:-1])
        if d != cur:
            cmds.append('cd "/%s"' % d)
            cur = d
        if o["op"] == "put":
            cmds.append('put %s "%s"' % (stage_names[o["path"]], parts[-1]))
        else:
            cmds.append('del "%s"' % parts[-1])
    return cmds


def run_batches(a, st, ctx, ops, m65):
    """execute put / del ops with mega65_ftp, confirm each by a read-back scan; manifest + journal
    are written after every batch -> (done, failed)"""
    vol, m = ctx["vol"], ctx["manifest"]
    rig = ctx["rig"]
    dirs = {f["path"].upper() for f in ctx["scan"]["files"] if f["dir"]}
    stage = st.p("stage", vol)
    if os.path.exists(stage):
        shutil.rmtree(stage)
    os.makedirs(stage)
    names = {}
    for i, o in enumerate(ops):
        if o["op"] == "put":
            names[o["path"]] = "f%05d" % i
            link_or_copy(o["src"], os.path.join(stage, names[o["path"]]))
    j = ctx["journal"] or {"card": vol, "started": now_iso(), "ops": []}
    known = {o["path"]: o for o in j["ops"]}
    for o in ops:
        known[o["path"]] = dict(o, status="todo")
    j["ops"] = list(known.values())
    st.save_journal(vol, j)
    done, failed = [], []
    bl = batches_of(ops)
    for bi, batch in enumerate(bl):
        nbytes = sum(o.get("size", 0) for o in batch)
        LOG("batch %d/%d: %d operations, %s" % (bi + 1, len(bl), len(batch), fmt_mb(nbytes)))
        cmds = ftp_commands(batch, dirs, names)
        rig.served()                       # the MEGA65 core still runs (core=1)
        j12_guard(rig)                     # re-checked before every write phase
        m65.to_basic()
        t0 = time.time()
        try:
            rc, out = m65.run(cmds, stage, timeout=120 + nbytes / 30000)
        except subprocess.TimeoutExpired:
            rc, out = -1, "TIMEOUT"
        finally:
            rig.ctl("reset")
        dt = time.time() - t0
        with open(os.path.join(st.d, "logs", "ftp_%s_b%03d.txt" % (time.strftime("%Y%m%d-%H%M%S"), bi)), "w") as f:
            f.write("\n".join(cmds) + "\n----\n" + out)
        LOG("  mega65_ftp rc %s, %.0f s (%.0f KB/s)" % (rc, dt, nbytes / 1024 / max(dt, 1)))
        if Mega65.REFUSED in out:
            raise Fail("mega65_ftp refused: a program is in the MEGA65's memory", EXIT_RIG)
        errs = [l.strip() for l in out.splitlines() if re.search(r"\bERROR\b", l)]
        for e in errs[:5]:
            LOG("  ftp: " + e)
        s = rig.scan(sorted(o["path"] for o in batch))
        if card_id(s) != vol:
            raise Fail("the served card changed during the apply (%s, was %s)" % (card_id(s), vol), EXIT_RIG)
        card = card_index(s)
        for o in batch:
            c = card.get(o["path"].upper())
            ok = False
            if o["op"] == "put":
                ok = c is not None and c.get("sha256") == o["sha256"]
                if ok and o["path"].upper().endswith(IMAGE_EXT) and not c.get("contiguous"):
                    ok = False
                    LOG("  NOT CONTIGUOUS: %s (%d runs)" % (o["path"], c.get("runs", 0)))
                if ok:
                    m["files"][c["path"]] = man_rec(o["meta"], c["path"], c, "put")
            else:
                ok = c is None
                if ok:
                    m["files"].pop(o["path"], None)
            known[o["path"]]["status"] = "done" if ok else "failed"
            (done if ok else failed).append(o)
            if not ok:
                LOG("  FAILED %s %s" % (o["op"], o["path"]))
        st.save_manifest(vol, m)
        st.save_journal(vol, j)
        ctx["scan_dirs"] = dirs
    return done, failed


def cmd_apply(a, st):
    st.need()
    if not a.ftp or not os.access(a.ftp, os.X_OK):
        raise Fail("mega65_ftp not found: --ftp PATH or $M65_FTP", EXIT_USAGE)
    t_start = time.time()
    ctx = card_report(a, st, dry=a.dry_run)
    rig, vol, m, res, lay = ctx["rig"], ctx["vol"], ctx["manifest"], ctx["res"], st.layout
    if not os.path.exists(st.p("cards", vol + ".json")):
        raise Fail("no manifest for card %s: run `adopt --host %s` first (it records the collection files "
                   "already there; on a card without them it records none)" % (vol, a.host), EXIT_RIG)
    ops = []
    for p in res["replace"] + res["add"]:
        ops.append({"op": "put", "path": p, "src": st.p(lay[p]["src"]), "size": lay[p]["size"],
                    "sha256": lay[p]["sha256"], "meta": lay[p], "why": "replace" if p in res["replace"] else "add"})
    for p in res["remove"]:
        ops.append({"op": "del", "path": p, "size": 0, "why": "remove"})
    for o in ops:
        if protected(o["path"]):
            raise Fail("internal: an operation on a protected file %s" % o["path"])
        if o["op"] == "put" and sha256_file(o["src"]) != o["sha256"]:
            raise Fail("state file %s does not match its layout hash" % o["src"])
    LOG("operations: %d puts (%s), %d deletes" % (sum(1 for o in ops if o["op"] == "put"),
                                                  fmt_mb(sum(o["size"] for o in ops)),
                                                  sum(1 for o in ops if o["op"] == "del")))
    if a.dry_run:
        LOG("dry run: the card is not changed (CATALOG.TXT would be rewritten after the operations)")
        return EXIT_OK
    m65 = Mega65(rig, a.ftp)
    scan0 = rig.scan("*")
    ans = j12_guard(rig)
    LOG("J12 guard: %s" % ans)
    rc = EXIT_OK
    try:
        done, failed = run_batches(a, st, ctx, ops, m65) if ops else ([], [])
        # generated files: CATALOG.TXT always, INDEX.TXT when it is ours and unchanged
        when = now_iso()
        files = {p: v for p, v in m["files"].items()}
        gen_ops = []
        s1 = rig.scan(list(GENERATED))
        card = card_index(s1)
        gdir = st.p("generated", vol)
        os.makedirs(gdir, exist_ok=True)
        for g, text in (("CATALOG.TXT", catalogue_text(st, files, when)), ("INDEX.TXT", index_text(st, files, when))):
            c, mine = card.get(g), m["files"].get(g)
            if g == "INDEX.TXT" and mine is None:
                continue
            if c is not None and (mine is None or c.get("sha256") != mine["sha256"]):
                LOG("%s on the card is not ours or was changed: left alone" % g)
                continue
            path = os.path.join(gdir, g)
            with open(path, "w", encoding="ascii", newline="") as f:
                f.write(text)
            sh = sha256_file(path)
            if c is not None and c.get("sha256") == sh:
                continue
            gen_ops.append({"op": "put", "path": g, "src": path, "size": os.path.getsize(path), "sha256": sh,
                            "meta": {"kind": "generated", "title": g}, "why": "generated"})
        if gen_ops:
            ctx["journal"] = st.journal(vol)
            d2, f2 = run_batches(a, st, ctx, gen_ops, m65)
            done += d2
            failed += f2
        rig.ctl("reset")
        # after: every file the operations did not touch must be as before (name, size, date, content)
        s2 = rig.scan("*")
        touched = {o["path"].upper() for o in ops + gen_ops}
        b = {f["path"].upper(): f for f in scan0["files"] if not f["dir"]}
        c2 = {f["path"].upper(): f for f in s2["files"] if not f["dir"]}
        changed = [p for p in b if p not in touched and (p not in c2 or any(
            b[p].get(k) != c2[p].get(k) for k in ("size", "date", "sha256")))]
        appeared = [p for p in c2 if p not in b and p not in touched]
        frag = [f["path"] for f in s2["files"] if not f["dir"] and f["path"].upper().endswith(IMAGE_EXT)
                and not f.get("contiguous")]
        m["runs"].append({"cmd": "apply", "date": now_iso(), "host": a.host, "puts": sum(
            1 for o in done if o["op"] == "put"), "dels": sum(1 for o in done if o["op"] == "del"),
            "failed": len(failed), "seconds": round(time.time() - t_start)})
        st.save_manifest(vol, m)
        LOG("")
        LOG("APPLY %s: %d done (%s), %d failed; untouched files changed %d, appeared %d; non-contiguous "
            "images on the card %d; %.0f s" % (vol, len(done), fmt_mb(sum(o.get("size", 0) for o in done)),
                                                len(failed), len(changed), len(appeared), len(frag),
                                                time.time() - t_start))
        for p in changed + appeared:
            LOG("  CHANGED OUTSIDE THE OPERATIONS: %s" % p)
        for p in frag:
            LOG("  NOT CONTIGUOUS: %s" % p)
        LOG("left on the card (not wanted any more): %d files; blocked: %d; missing: %d" % (
            len(res["left"]), len(res["blocked"]), len(res["missing"])))
        if not failed:
            st.save_journal(vol, None)
        if failed or changed or appeared or frag:
            rc = EXIT_VERIFY
    finally:
        if a.sd_after != "keep":
            LOG("sd %s: %s" % (a.sd_after, rig.ctl("sd %s" % a.sd_after)))
    return rc


def cmd_verify(a, st):
    st.need()
    rig = Rig(a.host, device=a.device)
    q = rig.scan(None)
    vol = card_id(q)
    m = st.manifest(vol)
    if not m["files"]:
        raise Fail("no manifest for card %s" % vol, EXIT_RIG)
    paths = sorted(m["files"])
    if a.sample:
        import random
        paths = sorted(random.sample(paths, min(a.sample, len(paths))))
    s = rig.scan(paths)
    card = card_index(s)
    bad = []
    for p in paths:
        c, v = card.get(p.upper()), m["files"][p]
        if c is None:
            bad.append("MISSING  %s" % p)
        elif c.get("sha256") != v["sha256"] or c["size"] != v["size"]:
            bad.append("CHANGED  %s (card %d B, manifest %d B)" % (p, c["size"], v["size"]))
        elif p.upper().endswith(IMAGE_EXT) and not c.get("contiguous"):
            bad.append("FRAGMENTED %s (%d runs)" % (p, c.get("runs", 0)))
    LOG("verify %s on %s: %d of %d manifest files read back (%s), %d differences" % (
        vol, a.host, len(paths), len(m["files"]), "sample" if a.sample else "full", len(bad)))
    for b in bad:
        LOG("  " + b)
    return EXIT_VERIFY if bad else EXIT_OK


def cmd_status(a, st):
    st.need()
    e = st.entries
    lay = st.layout
    inc = [r for r in e.values() if r.get("decision") == "include" and not r.get("gone")]
    LOG("state %s: %d entries (%d included, %d gone from the Filehost); listing of %s" % (
        st.d, len(e), len(inc), sum(1 for r in e.values() if r.get("gone")), st.s.get("listing_date")))
    LOG("layout: %d files, %s" % (len(lay), fmt_mb(sum(m["size"] for m in lay.values()))))
    plan = read_json(st.p("plan.json"))
    if plan:
        LOG("last plan %s: %d new / updated, %d removed; fetched: %s" % (
            plan["made"], len(plan["items"]), len(plan["removed"]), plan.get("fetched", "no")))
    d = st.p("cards")
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".json") and not f.endswith(".journal.json"):
                mm = read_json(os.path.join(d, f))
                last = mm["runs"][-1] if mm.get("runs") else {}
                LOG("card %s: manifest %d files; last %s %s%s" % (
                    f[:-5], len(mm["files"]), last.get("cmd"), last.get("date"),
                    "; INTERRUPTED apply pending" if os.path.exists(os.path.join(d, f[:-5] + ".journal.json"))
                    else ""))
    if a.host:
        card_report(a, st, dry=True)
    return EXIT_OK


# ====================================================================== main
def main(argv=None):
    global LOG
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--state", default=os.environ.get("M65_FILEHOST_STATE"),
                    help="state folder (default $M65_FILEHOST_STATE)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def host_args(p, required):
        p.add_argument("--host", default=os.environ.get("M65_HOST") if required else None,
                       help="the rig's module" + (" (default $M65_HOST)" if required else ""))
        p.add_argument("--device", help="file to read on the module instead of the one m65io serves")

    p = sub.add_parser("import", help="import the 3 Dec catalogue folder")
    p.add_argument("--from", dest="from_dir", required=True)
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("status")
    host_args(p, False)
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("plan")
    host_args(p, False)
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("fetch")
    p.add_argument("--budget-mb", type=int, default=1000)
    p.add_argument("--min-free-mb", type=int, default=3000)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("adopt")
    host_args(p, True)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("apply")
    host_args(p, True)
    p.add_argument("--ftp", default=os.environ.get("M65_FTP"), help="mega65_ftp (default $M65_FTP)")
    p.add_argument("--delete", action="store_true", help="delete our unchanged files that are not wanted any more")
    p.add_argument("--readd", action="store_true", help="put back our files that were deleted from the card")
    p.add_argument("--sd-after", choices=("auto", "image", "keep"), default="auto",
                   help="m65d sd mode after the writes (default auto)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("verify")
    host_args(p, True)
    p.add_argument("--sample", type=int, default=0, help="read back N random manifest files (default: all)")
    p = sub.add_parser("scan")
    host_args(p, True)
    p.add_argument("--hash", action="store_true")
    a = ap.parse_args(argv)
    if getattr(a, "host", "x") is None and a.cmd in ("adopt", "apply", "verify", "scan"):
        ap.error("--host or $M65_HOST is needed")
    try:
        st = State(a.state) if a.cmd != "scan" else None
        LOG = Log(st.d if st else None, a.cmd)
        LOG("m65filehost %s (%s)" % (" ".join(sys.argv[1:] if argv is None else argv), now_iso()))
        return {"import": cmd_import, "status": cmd_status, "plan": cmd_plan, "fetch": cmd_fetch,
                "adopt": cmd_adopt, "apply": cmd_apply, "verify": cmd_verify, "scan": cmd_scan}[a.cmd](a, st)
    except Fail as ex:
        LOG("ERROR: %s" % ex)
        return ex.code
    except KeyboardInterrupt:
        LOG("interrupted: state and manifest are consistent up to the last finished step; run the command again")
        return 130


if __name__ == "__main__":
    sys.exit(main())
