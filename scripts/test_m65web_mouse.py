#!/usr/bin/env python3
"""test_m65web_mouse.py -- the viewer's mouse path (page -> server -> m65d `mouse`), on the PC.

  python3 scripts/test_m65web_mouse.py [m65web.py to test]

A fake m65d on 127.0.0.1 records the viewer's lines (the Next-compatible core running).
1. Server: /mouse {dx, dy, b} -> `mouse dx -dy b` (unchanged, no fourth field); /mouse with w (wheel
   notches, toward the user = +) -> `mouse 0 0 b -w`; a large w is split into commands of <= 32;
   a large move into commands of <= 255 per axis, summing to the total.
2. Page (its mouse section under node with a stub DOM): on the Next (pageFam zxn) the mouse line names
   the Kempston mouse; on the X16 / MEGA65 the lines are the old ones; a wheel event while the pointer is
   captured is posted as w (wheelDeltaY -120 = one notch toward the user = +1, deltaY 300 px = +3) and
   its default (scrolling the picture area) is prevented; without the capture nothing is posted.
Control: the viewer of 7d41363 (`git show 7d41363:scripts/m65web.py > old.py`) must FAIL.
Exit 0 = all PASS."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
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
        self.lines = []
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def reply(self, line):
        a = line.split()
        if a[0] == "mouse":
            self.lines.append(line)
            return "ok pots ff ff ff ff"
        if a[0] == "caps":
            return "ok caps cores=1,5,6 corelist=1 zxn=nmi"
        if a[0] == "cores":
            return "ok " + json.dumps({"cores": [
                {"name": "mega65", "id": 1, "source": "flash", "title": "MEGA65", "slot": 0, "main": True},
                {"name": "next", "id": 6, "source": "jtag", "title": "Next", "file": "n.bit", "present": True,
                 "estimate": 9, "main": True}], "slot1": "x16", "cable": True, "problems": [],
                "jtag_loaded": "next", "last": None, "running": "next", "loading": None})
        if a[0] == "core":
            return "ok core=next slot1=x16 jtag=next"
        if a[0] == "zxn":
            return "ok zxn hz=50"
        if a[0] == "inputs":
            return "ok ports=normal"
        return "ok"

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


def post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST")
    return urllib.request.urlopen(req, timeout=5).read()


def settle(fake, n0, quiet=0.3, limit=5.0):
    """wait until the viewer has sent everything (no new line for `quiet` s); the lines since n0"""
    t0, last, seen = time.time(), time.time(), len(fake.lines)
    while time.time() - t0 < limit:
        time.sleep(0.05)
        if len(fake.lines) != seen:
            seen, last = len(fake.lines), time.time()
        elif time.time() - last >= quiet:
            break
    return fake.lines[n0:]


PAGE_JS = r"""
const els = {}, docH = {}, winH = {}, posts = [];
function el(id){ return els[id] || (els[id] = {id: id, textContent: '', style: {}, classList: {toggle(){}, contains(){ return false; }},
  addEventListener(t, f){ (this.h = this.h || {})[t] = f; }, requestPointerLock(){}, blur(){}}); }
const document = {getElementById: el, addEventListener(t, f){ (docH[t] = docH[t] || []).push(f); },
  exitPointerLock(){}, pointerLockElement: null, hidden: false};
function addEventListener(t, f){ (winH[t] = winH[t] || []).push(f); }
const window = {}, localStorage = {getItem(){ return null; }, setItem(){}};
const performance = {now: () => Date.now()};
function setInterval(){} function setTimeout(){}
function fetch(path, o){ posts.push([path, JSON.parse(o.body)]); return {catch(){ return {finally(f){ f(); }}; }}; }
const sid = 'test', scr = el('scr');
let pageFam = 'm65';
%s
const out = {};
function info(core, fam){ pageFam = fam; window.m65mouse.core(core, ''); return el('mst').textContent; }
out.next = info('next', 'zxn'); out.x16 = info('x16', 'x16'); out.mega65 = info('mega65', 'm65');
info('next', 'zxn');
let prevented = 0;
const wev = (o) => Object.assign({deltaMode: 0, deltaY: 0, wheelDeltaY: 0, preventDefault(){ prevented++; }}, o);
for (const f of docH.wheel || []) f(wev({deltaY: 120, wheelDeltaY: 0}));            // not captured
out.unlocked = posts.filter(p => p[0] == '/mouse').length;
window.m65mouse.lock(true);
for (const f of docH.wheel || []) f(wev({deltaY: 100, wheelDeltaY: -120}));         // one notch toward the user
out.p1 = posts.filter(p => p[0] == '/mouse').map(p => p[1]);
for (const f of docH.wheel || []) f(wev({deltaY: 300, deltaMode: 0}));               // pixels, no wheelDeltaY
out.p2 = posts.filter(p => p[0] == '/mouse').map(p => p[1]);
out.prevented = prevented;
console.log(JSON.stringify(out));
"""

work = tempfile.mkdtemp(prefix="m65webmouse")
fake = FakeM65d()
port = free_port()
p = subprocess.Popen([sys.executable, WEB, "--bind", "127.0.0.1:%d" % port, "--m65", "127.0.0.1",
                      "--ctl-port", str(fake.port), "--no-capture", "--spool", work,
                      "--mon-port", str(free_port())], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
base = "http://127.0.0.1:%d" % port
try:
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/state", timeout=1).read()
            break
        except OSError:
            time.sleep(0.2)
    # ---- 1. server
    n = len(fake.lines)
    post(base, "/mouse", {"sid": "a", "seq": 1, "dx": 10, "dy": 5, "b": 1})
    got = settle(fake, n)
    check(got == ["mouse 10 -5 1"], "S1 /mouse dx 10 dy 5 (down) b 1 -> `mouse 10 -5 1`, no wheel field (%s)" % got)
    n = len(fake.lines)
    post(base, "/mouse", {"sid": "a", "seq": 2, "dx": 0, "dy": 0, "b": 1, "w": 2})
    got = settle(fake, n)
    check(got == ["mouse 0 0 1 -2"], "S2 /mouse w 2 (toward the user) -> `mouse 0 0 1 -2` (%s)" % got)
    n = len(fake.lines)
    post(base, "/mouse", {"sid": "a", "seq": 3, "dx": 0, "dy": 0, "b": 0, "w": -70})
    got = settle(fake, n)
    ws = [int(l.split()[4]) for l in got if len(l.split()) > 4]
    check(sum(ws) == 70 and ws and max(abs(w) for w in ws) <= 32,
          "S3 /mouse w -70 -> commands of <= 32 notches summing to +70 (%s)" % got)
    n = len(fake.lines)
    post(base, "/mouse", {"sid": "a", "seq": 4, "dx": 1000, "dy": -600, "b": 0})
    got = settle(fake, n)
    xs = [int(l.split()[1]) for l in got]
    ys = [int(l.split()[2]) for l in got]
    check(sum(xs) == 1000 and sum(ys) == 600 and max(xs) <= 255 and all(len(l.split()) == 4 for l in got),
          "S4 /mouse dx 1000 dy -600 -> commands of <= 255, total 1000 / +600 (up), no wheel field (%s)" % got)
    # ---- 2. page
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    m = re.search(r"(// ---- mouse: the Mouse button arms it.*?\nmPaint\(\);)\n", page, re.S)
    node = shutil.which("node") or shutil.which("nodejs")
    check(m is not None and node is not None, "the page's mouse section found, node present")
    if m and node:
        f = os.path.join(work, "mouse.js")
        open(f, "w").write(PAGE_JS % m.group(1))
        r = subprocess.run([node, f], capture_output=True, text=True, timeout=30)
        try:
            o = json.loads(r.stdout)
        except ValueError:
            o = {"err": r.stderr[-400:]}
        check(o.get("next", "").startswith("Mouse: the Kempston mouse"), "P1 the Next: the mouse line (%s)" % o.get("next", o))
        check(o.get("x16", "").startswith("Mouse: the X16 mouse") and o.get("mega65", "").startswith("Mouse: 1351"),
              "P2 X16 / MEGA65 lines unchanged (%s / %s)" % (o.get("x16"), o.get("mega65")))
        check(o.get("unlocked") == 0, "P3 control: a wheel without the capture posts nothing (%s)" % o.get("unlocked"))
        p1 = o.get("p1") or [{}]
        check(len(p1) == 1 and p1[0].get("w") == 1 and p1[0].get("dx") == 0,
              "P4 wheelDeltaY -120 (captured) -> /mouse w 1 (%s)" % o.get("p1"))
        p2 = o.get("p2") or []
        check(len(p2) == 2 and p2[1].get("w") == 3, "P5 deltaY 300 px -> w 3 (%s)" % p2)
        check(o.get("prevented") == 2, "P6 the captured wheel does not scroll the page (%s)" % o.get("prevented"))
finally:
    p.terminate()
    p.wait()
shutil.rmtree(work, ignore_errors=True)
print("all PASS" if not fails else "%d FAIL" % len(fails))
sys.exit(1 if fails else 0)
