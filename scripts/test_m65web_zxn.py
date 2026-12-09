#!/usr/bin/env python3
"""test_m65web_zxn.py -- the browser viewer with the Next-compatible core (core id 6), on the PC.

  python3 scripts/test_m65web_zxn.py [m65web.py to test]

A fake m65d on 127.0.0.1 (core / cores / caps / inputs / zxn status / pckeys / zxn / keys) and the
viewer (--no-capture) against it.  Checks: with the registry's core of id 6 running, /state says
fam=zxn and the capture profile 720x576@50, and 720x480@60 once the core reports 60 Hz; held page keys
go out as `pckeys` (A = 30, Caps Lock = 58 as a key, not `capslock`); the Next's buttons send `zxn
nmi` / `zxn hard_reset`, an unknown action is refused (400); on the MEGA65 fam=m65, keys go out as
`keys`, `zxn` is refused; the page has the Next's keyboard views and its script parses (node --check).
Control: run it with the viewer of a branch without the Next part (it must FAIL).  Exit 0 = all PASS."""
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "m65web.py")
fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


class FakeM65d:
    def __init__(self):
        self.core, self.hz, self.lines = "next", 50, []
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def reply(self, line):
        self.lines.append(line)
        a = line.split()
        if a[0] == "caps":
            return "ok caps cores=1,2,3,4,5,6 hdmi=own corelist=1 jtag=cable zxn=nmi,drive zxncard=ls"
        if a[0] == "inputs":
            return "ok port1=----- port2=----- ports=normal"
        if a[0] == "cores":
            return "ok " + json.dumps({
                "cores": [{"name": "mega65", "id": 1, "source": "flash", "title": "MEGA65", "slot": 0},
                          {"name": "x16", "id": 5, "source": "flash", "title": "X16", "slot": 1},
                          {"name": "zx", "id": 6, "source": "jtag", "title": "Next-compatible core",
                           "file": "next.bit", "present": True, "estimate": 3.0}],
                "slot1": "x16", "cable": True, "problems": [], "jtag_loaded": None, "last": None,
                "running": self.core, "loading": None})
        if a[0] == "core" and len(a) == 1:
            return "ok core=%s slot1=x16%s" % (self.core, " jtag=zx" if self.core == "zx" else "")
        if a[0] == "zxn" and a[1:] == ["status"]:
            return ("ok zxn caps=128 sd_init=1 hz=%d" % self.hz) if self.core == "zx" else "err zxn: not running"
        if a[0] in ("pckeys", "keys", "zxn", "restore", "capslock"):
            return "ok"
        return "err unknown command"

    def run(self):
        while True:
            c, _ = self.srv.accept()
            threading.Thread(target=self.client, args=(c,), daemon=True).start()

    def client(self, c):
        buf = b""
        with c:
            while True:
                d = c.recv(4096)
                if not d:
                    return
                buf += d
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    c.sendall((self.reply(line.decode().strip()) + "\n").encode())


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def get(base, path):
    return json.loads(urllib.request.urlopen(base + path, timeout=5).read())


def post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=10)
        return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def sent_since(n, pred):
    return [l for l in fake.lines[n:] if pred(l)]


work = tempfile.mkdtemp(prefix="m65webzxn")
fake = FakeM65d()
fake.core = "zx"
port = free_port()
p = subprocess.Popen([sys.executable, WEB, "--bind", "127.0.0.1:%d" % port, "--m65", "127.0.0.1",
                      "--ctl-port", str(fake.port), "--no-capture", "--spool", work, "--mon-port", str(free_port())],
                     stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
base = "http://127.0.0.1:%d" % port
try:
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/state", timeout=1).read()
            break
        except OSError:
            time.sleep(0.2)
    time.sleep(2.5)
    st = get(base, "/state")
    check(st.get("core") == "zx" and st.get("fam") == "zxn", "core zx (registry id 6): fam=%s" % st.get("fam"))
    check(st.get("profile") == "720x576@50", "capture profile at 50 Hz: %s" % st.get("profile"))
    fake.hz = 60
    time.sleep(2.6)
    st = get(base, "/state")
    check(st.get("profile") == "720x480@60" and st.get("hz") == 60, "capture profile at 60 Hz: %s" % st.get("profile"))
    n = len(fake.lines)
    post(base, "/keys", {"sid": "t", "seq": 1, "down": ["KeyA"]})
    post(base, "/keys", {"sid": "t", "seq": 2, "down": ["KeyA", "CapsLock"]})
    post(base, "/keys", {"sid": "t", "seq": 3, "down": []})
    time.sleep(0.5)
    pk = sent_since(n, lambda l: l.startswith(("pckeys", "keys", "capslock")))
    check(pk[:3] == ["pckeys 30", "pckeys 30,58", "pckeys"], "page keys -> pckeys (A 30, Caps Lock 58): %s" % pk)
    n = len(fake.lines)
    c1, _ = post(base, "/cmd", {"cmd": "zxn", "what": "nmi"})
    c2, _ = post(base, "/cmd", {"cmd": "zxn", "what": "hard_reset"})
    c3, _ = post(base, "/cmd", {"cmd": "zxn", "what": "format_card"})
    time.sleep(0.5)
    z = sent_since(n, lambda l: l.startswith("zxn ") and l != "zxn status")
    check(c1 == 200 and c2 == 200 and c3 == 400 and z == ["zxn nmi", "zxn hard_reset"],
          "buttons -> zxn nmi / zxn hard_reset, unknown refused: %s %s" % ((c1, c2, c3), z))
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    km = json.loads(re.search(r"const KM = (\{.*?\}), kbd = ", page, re.S).group(1)) if "const KM = " in page else {}
    zv = km.get("zxn") or {}
    keys = {k["id"]: k for row in zv.get("pc", []) for k in row if k.get("id")}
    check(keys.get("ShiftLeft", {}).get("legend") == "CAPS SHIFT" and keys.get("KeyA", {}).get("sh") == "STOP"
          and keys.get("Escape", {}).get("legend") == "BREAK" and keys.get("BracketLeft", {}).get("dead"),
          "the Next PC view: Shift = CAPS SHIFT, A / STOP, Esc = BREAK, [ does nothing")
    sp = [k["id"] for row in zv.get("zxn", []) for k in row if k.get("special")]
    check(sp == ["ZXN:nmi", "ZXN:drive", "ZXN:soft_reset", "ZXN:hard_reset"], "the Next keyboard's action keys: %s" % sp)
    check('id="znmi"' in page and "function zxnBuild()" in page, "the page has the Next's buttons and view")
    node = shutil.which("node") or shutil.which("nodejs")
    if node:
        js = os.path.join(work, "page.js")
        open(js, "w").write("\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)))
        r = subprocess.run([node, "--check", js], capture_output=True, text=True)
        check(r.returncode == 0, "the page's script parses (node --check)%s" % (": " + r.stderr[:300] if r.returncode else ""))
    # the MEGA65 again: matrix keys, no zxn
    fake.core = "mega65"
    time.sleep(2.6)
    st = get(base, "/state")
    n = len(fake.lines)
    post(base, "/keys", {"sid": "t", "seq": 4, "down": ["KeyA"]})
    post(base, "/keys", {"sid": "t", "seq": 5, "down": []})
    c4, _ = post(base, "/cmd", {"cmd": "zxn", "what": "nmi"})
    time.sleep(0.5)
    k = sent_since(n, lambda l: l.startswith(("pckeys", "keys")))
    check(st.get("fam") == "m65" and st.get("profile") == "720x576@50" and k and all(l.startswith("keys ") for l in k)
          and c4 == 400, "MEGA65: fam m65, keys as `keys`, zxn refused (%s, %s, %s)" % (st.get("fam"), k[:2], c4))
finally:
    p.terminate()
    p.wait()

# ---- the picture 1:1: ffmpeg's test source at the capture profile; /frame.png without size= is the
# native size on the Next (720x480 at 60 Hz), 720x576 on the MEGA65 as before; the page fits it by
# integer multiples
if shutil.which("ffmpeg"):
    fake.core, fake.hz = "zx", 60
    port = free_port()
    p = subprocess.Popen([sys.executable, WEB, "--bind", "127.0.0.1:%d" % port, "--m65", "127.0.0.1",
                          "--ctl-port", str(fake.port), "--video", "testsrc", "--spool", work,
                          "--mon-port", str(free_port())], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port

    def png_size(b):
        return struct.unpack(">II", b[16:24]) if b[:8] == b"\x89PNG\r\n\x1a\n" else None
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/state", timeout=1).read()
                break
            except OSError:
                time.sleep(0.2)
        time.sleep(3)
        b = urllib.request.urlopen(base + "/frame.png", timeout=15).read()
        check(png_size(b) == (720, 480), "Next at 60 Hz: /frame.png without size= is 720x480 (got %s)" % (png_size(b),))
        fake.core = "mega65"
        time.sleep(3)
        b = urllib.request.urlopen(base + "/frame.png", timeout=15).read()
        n = urllib.request.urlopen(base + "/frame.png?size=native", timeout=15).read()
        check(png_size(b) == (720, 576), "MEGA65: /frame.png default still 720x576 (got %s)" % (png_size(b),))
        page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
        check("function fitNative()" in page and "#scr.native{" in page and "function nativeSize(" in page,
              "the page sizes the Next's picture by its own rule (fitNative, nativeSize, .native)")
    finally:
        p.terminate()
        p.wait()
shutil.rmtree(work, ignore_errors=True)
print("%d FAIL" % len(fails) if fails else "all PASS")
sys.exit(1 if fails else 0)
