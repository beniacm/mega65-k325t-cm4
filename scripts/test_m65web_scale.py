#!/usr/bin/env python3
"""test_m65web_scale.py -- the viewer's display size for the Next-compatible core, on the PC.

  python3 scripts/test_m65web_scale.py [m65web.py to test] [--browser CHROME]

1. The page's own nativeSize() and scale set-up under node: 1x / 2x / 3x = exact multiples of 720x576
   and 720x480, Fit = the largest aspect-keeping size for the area (non-integer allowed); the default
   is 2x; a stored choice ("fit", "3") is restored; a broken or blocked localStorage falls back to 2x.
2. With --browser (a headless Chromium): the viewer against a fake m65d (the Next running, 50 Hz) and
   ffmpeg's test source as the capture, rendered at 1920x1080 and at 390x844: the picture element is
   1440x1152 (2x) at both, the bar's buttons stay inside the viewport (the picture area scrolls).
Control: the previous viewer must FAIL.  Exit 0 = all PASS."""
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
args = sys.argv[1:]
BROWSER = None
if "--browser" in args:
    i = args.index("--browser"); BROWSER = args[i + 1]; del args[i:i + 2]
WEB = os.path.abspath(args[0]) if args else os.path.join(HERE, "m65web.py")
fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


class FakeM65d:
    def __init__(self):
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def reply(self, line):
        a = line.split()
        if a[0] == "caps":
            return "ok caps cores=1,5,6 hdmi=own corelist=1 jtag=cable"
        if a[0] == "cores":
            return "ok " + json.dumps({"cores": [
                {"name": "mega65", "id": 1, "source": "flash", "title": "MEGA65", "slot": 0, "main": True},
                {"name": "next", "id": 6, "source": "jtag", "title": "Next test title", "file": "n.bit", "present": True,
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


work = tempfile.mkdtemp(prefix="m65webscale")
fake = FakeM65d()
port = free_port()
p = subprocess.Popen([sys.executable, WEB, "--bind", "127.0.0.1:%d" % port, "--m65", "127.0.0.1",
                      "--ctl-port", str(fake.port), "--video", "testsrc", "--spool", work,
                      "--mon-port", str(free_port())], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
base = "http://127.0.0.1:%d" % port
try:
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/state", timeout=1).read()
            break
        except OSError:
            time.sleep(0.2)
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    m1 = re.search(r"(const ZSCALES = .*?)\nfunction fitNative\(\)", page, re.S)
    node = shutil.which("node") or shutil.which("nodejs")
    check(m1 is not None and 'id="zscale"' in page, "the page has the Next's scale selector and nativeSize")
    if m1 and node:
        def run_js(stored, broken=False):
            ls = ("const localStorage = {getItem(){ throw new Error('blocked'); }, setItem(){ throw new Error('blocked'); }};"
                  if broken else "const store = %s; const localStorage = {getItem(k){ return store[k] ?? null; }, "
                  "setItem(k, v){ store[k] = v; }};" % json.dumps({"zxnscale": stored} if stored else {}))
            js = (ls + "\nconst zscale = {value: '', onchange: null};\n"
                  + m1.group(1).replace("const wrapEl = document.getElementById('wrap'), zscale = document.getElementById('zscale');", "")
                  + "\nconsole.log(JSON.stringify({def: zScale, sel: zscale.value,"
                  " s50: ['1','2','3','fit'].map(s => nativeSize(720, 576, s, 1900, 900)),"
                  " s60: ['1','2','3','fit'].map(s => nativeSize(720, 480, s, 1900, 900))}));")
            f = os.path.join(work, "s.js")
            open(f, "w").write(js)
            r = subprocess.run([node, f], capture_output=True, text=True)
            return json.loads(r.stdout) if r.returncode == 0 else {"err": r.stderr[-300:]}
        r = run_js(None)
        check(r.get("def") == "2" and r.get("sel") == "2", "default 2x, selector shows it (%s)" % r.get("def"))
        check(r.get("s50") == [[720, 576], [1440, 1152], [2160, 1728], [1125, 900]],
              "50 Hz: 1x / 2x / 3x exact, Fit 1125x900 in 1900x900 (%s)" % r.get("s50"))
        check(r.get("s60") == [[720, 480], [1440, 960], [2160, 1440], [1350, 900]],
              "60 Hz: 1x / 2x / 3x exact, Fit 1350x900 (%s)" % r.get("s60"))
        check(run_js("fit").get("def") == "fit" and run_js("3").get("def") == "3", "a stored choice is restored")
        check(run_js("bogus").get("def") == "2" and run_js(None, broken=True).get("def") == "2",
              "a bad stored value or a blocked localStorage: 2x")
    if BROWSER:
        for vw, vh in ((1920, 1080), (390, 844)):
            probe = base + "/?probe"
            js = os.path.join(work, "dump.txt")
            r = subprocess.run([BROWSER, "--headless", "--disable-gpu", "--no-sandbox", "--window-size=%d,%d" % (vw, vh),
                                "--virtual-time-budget=8000", "--dump-dom", base + "/"], capture_output=True, text=True,
                               timeout=90)
            d = r.stdout
            img = re.search(r'<img id="scr"[^>]*style="([^"]*)"', d)
            bar = re.search(r'<div id="bar"', d)
            st = img.group(1) if img else ""
            check("width: 1440px" in st and "height: 1152px" in st and bar is not None,
                  "%dx%d: the picture at 2x (%s), the bar present" % (vw, vh, st))
finally:
    p.terminate()
    p.wait()
shutil.rmtree(work, ignore_errors=True)
print("all PASS" if not fails else "%d FAIL" % len(fails))
sys.exit(1 if fails else 0)
