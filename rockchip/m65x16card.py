#!/usr/bin/env python3
"""m65x16card.py -- file operations on the X16's card (partition 3 of the SD card) for m65d's control
port, safe while the X16 core runs (x16-k325t, 2026-12-04).  m65d command `x16card <op> ...`:

  ls [dir]                 one-line JSON: {"dir", "entries": [{"name", "size", "dir"[, "short"]}], "free"}
                           name = as the X16 shows it (the long name, case kept); short = the FAT 8.3
                           name, only where it differs
  df                       one-line JSON: {"total", "free", "cluster"} (bytes)
  get <path>               copies the file to /run/m65/upload/out/<alias>: "ok <local path> <size> <md5>
                           <name>"; alias = NNN_ + the name with every character outside [A-Za-z0-9._~-]
                           as "_" (a plain name: safe in a shell); name = the card's name, rest of line
  put <name> [dir]         /run/m65/upload/<name> -> the card (overwrites), then deletes the upload
  rm <path>                a file, or an empty directory ("ok rm X (empty directory)")
  mkdir <path>
Paths (package 4): <path> / <dir> are the REST OF THE LINE after the operation word (blanks kept
inside, e.g. "MY GAME.PRG"; leading / trailing blanks dropped); for put, <name> is the next word
(letters, digits, . _ - only) and <dir> the rest.  A component may also be given by its 8.3 name.

Safety (why the X16's DOS never sees a card changed under its feet):
  * Writes (put / rm / mkdir) while the X16 core runs: the machine is HELD IN RESET (INPUT ctrl b0)
    for the change, then released into a cold start -- CMDR-DOS keeps its FAT / directory / FSInfo
    state in RAM and would overwrite the change otherwise.  The user sees the X16 restart (banner,
    READY) after every write; a program running at that moment is ended.  While another core runs
    (the MEGA65), writes need no hold: the X16 partition is invisible there.
  * After every write m65io gets SIGUSR1: it drops the FPGA's sector cache (SD_INVAL) and its
    read-ahead, and re-reads the partition table.  mtools and m65io share the kernel's page cache of
    the card (neither uses O_DIRECT), and mtools opens the card without O_EXCL, so m65io keeps it.
  * Reads (ls / df / get) at any time, without a hold: a consistent snapshot is taken by checking
    m65io's write counter (stats "wr=") before and after; if the X16 wrote meanwhile the read is
    repeated (up to 3 times), else reported as "busy".
  * One operation at a time (a lock), uploads only from /run/m65/upload (RAM), at most UPLOAD_MAX
    bytes in all; nothing outside the card partition is written persistently."""
import hashlib, json, os, re, shutil, subprocess, sys, time

UPLOAD = "/run/m65/upload"
UPLOAD_OUT = UPLOAD + "/out"
UPLOAD_MAX = 64 * 1024 * 1024
OUT_KEEP = 16                                # get copies kept in UPLOAD_OUT
PUT_NAME = re.compile(r"[A-Za-z0-9._-]{1,255}")
STATS = "/run/m65io.stats"
HERE = os.path.dirname(os.path.abspath(__file__))
for d in (os.path.join(HERE, "x16"), HERE):
    if d not in sys.path:
        sys.path.insert(0, d)
import x16part                               # /root/m65/x16/x16part.py


def setup_dirs():
    os.makedirs(UPLOAD_OUT, exist_ok=True)
    os.chmod(UPLOAD, 0o700)


def _stats():
    try:
        return dict(kv.split("=", 1) for kv in open(STATS).read().split() if "=" in kv)
    except OSError:
        return {}


def _alias(name, outdir):
    """NNN_<name with unsafe characters as _>: NNN one more than the highest in outdir (wraps at 1000);
    only the newest OUT_KEEP copies are kept (RAM)"""
    safe = re.sub(r"[^A-Za-z0-9._~-]", "_", name)[:120] or "_"
    try:
        olds = sorted((f for f in os.listdir(outdir) if re.fullmatch(r"\d{3}_.*", f)),
                      key=lambda f: os.path.getmtime(os.path.join(outdir, f)))
    except OSError:
        olds = []
    n = (int(olds[-1][:3]) + 1) % 1000 if olds else 1
    for f in olds[:max(0, len(olds) - (OUT_KEEP - 1))]:
        try:
            os.unlink(os.path.join(outdir, f))
        except OSError:
            pass
    return "%03d_%s" % (n, safe)


def _name_ok(p):
    """an X16 path: 8.3-ish components, no '..', no control characters"""
    parts = [x for x in p.strip("/").split("/") if x]
    return all(x not in (".", "..") and re.fullmatch(r"[^\x00-\x1f/\\:*?\"<>|]{1,255}", x) for x in parts)


def _match(f, path, want_dir=None):
    """(path, size, first, isdir) of the entry at path (each component matched case-insensitively by its
    long or its 8.3 name), else None"""
    comps = [c.upper() for c in path.strip("/").split("/") if c]
    cl, cur, prefix = None, None, ""
    for i, want in enumerate(comps):
        found = None
        for p, size, first, isdir in f.walk(cl, ""):
            if p.count("/") != 1:
                continue
            if p[1:].upper() == want or f.shorts.get(p, "").upper() == want:
                found = (prefix + p, size, first, isdir)     # the full path, names as on the card
                break
        if found is None:
            return None
        if i < len(comps) - 1:
            if not found[3]:
                return None
            cl = found[2]
            prefix = found[0]
        cur = found
    if cur is not None and want_dir is not None and cur[3] != want_dir:
        return None
    return cur


class X16Card:
    def __init__(self, card, hold, x16_running, log=print):
        """card: the SD card device / image; hold(on): the X16 machine reset (INPUT ctrl b0);
        x16_running(): the X16 core is configured and served its partition"""
        self.card, self.hold, self.x16_running, self.log = card, hold, x16_running, log

    def _fs(self):
        dev = x16part.Dev(self.card)
        off, length = x16part.x16_fs_offset(dev)
        return dev, off, length

    def _consistent(self, fn):
        for _ in range(3):
            w0 = _stats().get("wr")
            r = fn()
            if _stats().get("wr") == w0:
                return r
            time.sleep(0.3)
        raise RuntimeError("busy: the X16 is writing to its card")

    # ---- reads
    def ls(self, path="/"):
        if not _name_ok(path):
            raise ValueError("bad path")

        def go():
            dev, off, _ = self._fs()
            try:
                f = x16part.Fat(dev, off)
                cl = None
                if path.strip("/"):
                    m = _match(f, path, want_dir=True)
                    if m is None:
                        raise ValueError("no such directory")
                    cl = m[2]
                out = []
                for p, size, first, isdir in f.walk(cl, ""):
                    if p.count("/") == 1:
                        e = {"name": p[1:], "size": size, "dir": isdir}
                        sh = f.shorts.get(p)
                        if sh and sh != p[1:]:
                            e["short"] = sh
                        out.append(e)
                free = self._free(f)
                return {"dir": path or "/", "entries": out, "free": free}
            finally:
                os.close(dev.fd)
        return self._consistent(go)

    def _free(self, f):
        fat = f.entries()
        n = sum(1 for i in range(2, f.b["clusters"] + 2) if fat[i] == 0)
        return n * f.b["spc"] * 512

    def df(self):
        def go():
            dev, off, _ = self._fs()
            try:
                f = x16part.Fat(dev, off)
                return {"total": f.b["clusters"] * f.b["spc"] * 512, "free": self._free(f),
                        "cluster": f.b["spc"] * 512}
            finally:
                os.close(dev.fd)
        return self._consistent(go)

    def get(self, path):
        if not _name_ok(path):
            raise ValueError("bad path")
        def go():
            dev, off, _ = self._fs()
            try:
                f = x16part.Fat(dev, off)
                m = _match(f, path, want_dir=False)
                if m is None:
                    raise ValueError("no such file")
                p, size, first, isdir = m
                data = bytearray()
                fat, c, left = f.entries(), first, size
                while left > 0:
                    if not 2 <= c < 0x0FFFFFF8:
                        raise ValueError("cluster chain ends early")
                    n = min(left, f.b["spc"] * 512)
                    data += dev.read(off + f.b["data"] + (c - 2) * f.b["spc"], f.b["spc"])[:n]
                    left -= n
                    c = fat[c] & 0x0FFFFFFF
                return p.split("/")[-1], bytes(data)
            finally:
                os.close(dev.fd)
        name, data = self._consistent(go)
        dst = os.path.join(UPLOAD_OUT, _alias(name, UPLOAD_OUT))
        with open(dst + ".tmp", "wb") as fo:
            fo.write(data)
        os.replace(dst + ".tmp", dst)
        return dst, len(data), hashlib.md5(data).hexdigest(), name

    # ---- writes
    def _write(self, cmds):
        """mtools commands on the X16 FAT, with the machine held while the X16 core runs"""
        dev, off, _ = self._fs()
        os.close(dev.fd)
        tgt = "%s@@%d" % (self.card, off * 512)
        env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
        running = self.x16_running()
        if running:
            self.hold(True)
            time.sleep(0.1)                  # the CPU stops; CMDR-DOS is gone (cold start follows)
        try:
            for c in cmds:
                r = subprocess.run([c[0], "-i", tgt] + c[1:], env=env, capture_output=True, text=True)
                if r.returncode:
                    raise RuntimeError("%s: %s" % (c[0], (r.stderr or r.stdout).strip()[:200]))
            os.sync()
        finally:
            subprocess.run(["pkill", "-USR1", "-x", "m65io"])   # drop the FPGA cache, re-read the table
            if running:
                time.sleep(0.2)
                self.hold(False)
        return running

    def put(self, name, to="/"):
        if not PUT_NAME.fullmatch(name) or name in (".", "..") or not _name_ok(to):
            raise ValueError("bad name")
        src = os.path.join(UPLOAD, name)
        if not os.path.isfile(src):
            raise ValueError("no upload %s" % src)
        if os.path.getsize(src) > UPLOAD_MAX:
            raise ValueError("upload larger than %d bytes" % UPLOAD_MAX)
        if to.strip("/"):
            m = self._consistent(lambda: self._with_fat(lambda f: _match(f, to, want_dir=True)))
            if m is None:
                raise ValueError("no such directory %s" % to)
            to = m[0]                           # the directory's name as on the card
        dest = "::/" + (to.strip("/") + "/" if to.strip("/") else "") + name
        restarted = self._write([["mcopy", "-o", "-D", "o", src, dest]])
        size = os.path.getsize(src)
        os.unlink(src)
        return size, restarted

    def _with_fat(self, fn):
        dev, off, _ = self._fs()
        try:
            return fn(x16part.Fat(dev, off))
        finally:
            os.close(dev.fd)

    def _kind(self, path):
        """('file' | 'dir' | None, entry count of a dir, the path as on the card)"""
        def go(f):
            m = _match(f, path)
            if m is None:
                return (None, 0, None)
            p, size, first, isdir = m
            if not isdir:
                return ("file", 0, p)
            n = sum(1 for q in f.walk(first, "") if q[0].count("/") == 1)
            return ("dir", n, p)
        return self._consistent(lambda: self._with_fat(go))

    def rm(self, path):
        """a file, or an EMPTY directory (a directory with entries is refused, never deleted)"""
        if not _name_ok(path) or not path.strip("/"):
            raise ValueError("bad path")
        kind, n, p = self._kind(path)
        if kind is None:
            raise ValueError("no such file or directory")
        if kind == "dir":
            if n:
                raise ValueError("directory not empty (%d entries): remove its files first" % n)
            return self._write([["mrd", "::" + p]]), "directory"
        return self._write([["mdel", "::" + p]]), "file"

    def mkdir(self, path):
        if not _name_ok(path) or not path.strip("/"):
            raise ValueError("bad path")
        return self._write([["mmd", "::/" + path.strip("/")]])


def uploads_total():
    n = 0
    for root, _, files in os.walk(UPLOAD):
        for f in files:
            try:
                n += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return n


def command(card, rest, hold, x16_running):
    """m65d's `x16card` command -> one reply line.  rest: the command line after "x16card" (a str; a
    list of words is joined with blanks, as before package 4)"""
    if not isinstance(rest, str):
        rest = " ".join(rest)
    xc = X16Card(card, hold, x16_running)
    p = rest.strip().split(None, 1)
    op = p[0] if p else ""
    arg = p[1].strip() if len(p) > 1 else ""
    try:
        if op == "ls":
            return "ok " + json.dumps(xc.ls(arg or "/"), separators=(",", ":"))
        if op == "df":
            return "ok " + json.dumps(xc.df(), separators=(",", ":"))
        if op == "get" and arg:
            lp, n, md5, name = xc.get(arg)
            return "ok %s %d %s %s" % (lp, n, md5, name)
        if op == "put" and arg:
            q = arg.split(None, 1)
            n, restarted = xc.put(q[0], q[1].strip() if len(q) > 1 else "/")
            return "ok put %s %d bytes%s" % (q[0], n, "; X16 restarted" if restarted else "")
        if op == "rm" and arg:
            restarted, kind = xc.rm(arg)
            return "ok rm %s%s%s" % (arg, " (empty directory)" if kind == "directory" else "",
                                     "; X16 restarted" if restarted else "")
        if op == "mkdir" and arg:
            return "ok mkdir %s%s" % (arg, "; X16 restarted" if xc.mkdir(arg) else "")
        return "err x16card ls [dir] | df | get <path> | put <upload name> [dir] | rm <path> | mkdir <path>"
    except (ValueError, RuntimeError, OSError) as e:
        return "err x16card %s: %s" % (op, e)
