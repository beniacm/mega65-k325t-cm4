#!/usr/bin/env python3
"""test_m65web_corelist.py -- the viewer's core row: buttons for the registry's main cores, one "Other
cores" list for the rest (cores.conf @main / @list), on the PC.

  python3 scripts/test_m65web_corelist.py [m65web.py to test]

A fake m65d with a registry of five cores (two flash, one main JTAG core, two list entries) and the
viewer (--no-capture) against it.  Checks: /state carries the cores with their `main` flag; the page's
own split function (coreSplit, run under node) gives three buttons and a list of two; a running core
from the list is the list's selection, a main core is not; an old registry without `main` gives flash
cores as buttons and JTAG cores as the list; a load of a list entry through /cmd core is sent to m65d,
an unknown name is refused (400) and not sent.  Control: the viewer of a branch without the list must
FAIL.  Exit 0 = all PASS."""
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
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "m65web.py")
fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


REG = [{"name": "mega65", "id": 1, "source": "flash", "title": "MEGA65", "slot": 0, "main": True},
       {"name": "x16", "id": 5, "source": "flash", "title": "X16", "slot": 1, "main": True},
       {"name": "next", "id": 6, "source": "jtag", "title": "Next-compatible core", "file": "n.bit",
        "present": True, "estimate": 9.0, "main": True},
       {"name": "x16old", "id": 5, "source": "jtag", "title": "X16 (older build)", "file": "o.bit",
        "present": True, "estimate": 10.0, "main": False},
       {"name": "nextbars", "id": 6, "source": "jtag", "title": "Next bars", "file": "b.bit",
        "present": True, "estimate": 9.0, "main": False}]


class FakeM65d:
    def __init__(self):
        self.core, self.jtag, self.lines = "mega65", None, []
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
            return "ok caps cores=1,2,3,4,5,6 hdmi=own corelist=1 jtag=cable"
        if a[0] == "inputs":
            return "ok port1=----- port2=----- ports=normal"
        if a[0] == "cores":
            return "ok " + json.dumps({"cores": REG, "slot1": "x16", "cable": True, "problems": [],
                                       "jtag_loaded": self.jtag, "last": None, "running": self.core, "loading": None})
        if a[0] == "core" and len(a) == 1:
            return "ok core=%s slot1=x16%s" % (self.core, (" jtag=" + self.jtag) if self.jtag else "")
        if a[0] == "core":
            return "ok loading %s over JTAG (about 9 s)" % a[1]
        if a[0] == "zxn":
            return "ok zxn hz=50"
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


def post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=10)
        return r.status
    except urllib.error.HTTPError as e:
        return e.code


work = tempfile.mkdtemp(prefix="m65webcl")
fake = FakeM65d()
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
    st = json.loads(urllib.request.urlopen(base + "/state", timeout=5).read())
    got = [(k["name"], k.get("main")) for k in (st.get("cores") or {}).get("cores", [])]
    check(got == [(k["name"], k["main"]) for k in REG], "/state carries the registry with `main`: %s" % got)
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    m = re.search(r"(function coreSplit\(list, run\)\{.*?\n\})", page, re.S)
    check(m is not None and 'id = \'bcoresel\'' in page.replace('"', "'") and "Other cores" in page,
          "the page has coreSplit and the Other cores list")
    node = shutil.which("node") or shutil.which("nodejs")
    if m and node:
        old = [{k: v for k, v in c.items() if k != "main"} for c in REG]
        js = m.group(1) + """
const REG = %s, OLD = %s;
console.log(JSON.stringify([coreSplit(REG, 'mega65'), coreSplit(REG, 'nextbars'), coreSplit(REG, 'next'),
                            coreSplit(OLD, 'x16old')]));""" % (json.dumps(REG), json.dumps(old))
        f = os.path.join(work, "split.js")
        open(f, "w").write(js)
        r = json.loads(subprocess.run([node, f], capture_output=True, text=True).stdout)
        check(r[0]["buttons"] == ["mega65", "x16", "next"] and r[0]["others"] == ["x16old", "nextbars"]
              and r[0]["selected"] == "", "five cores: three buttons, a list of two, nothing selected on the MEGA65")
        check(r[1]["selected"] == "nextbars", "a running list core is the list's selection (%s)" % r[1]["selected"])
        check(r[2]["selected"] == "", "a running main core: no list selection")
        check(r[3]["buttons"] == ["mega65", "x16"] and r[3]["others"] == ["next", "x16old", "nextbars"]
              and r[3]["selected"] == "x16old", "old registry without `main`: flash = buttons, JTAG = list (%s)" % r[3])
        js2 = os.path.join(work, "page.js")
        open(js2, "w").write("\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)))
        check(subprocess.run([node, "--check", js2], capture_output=True).returncode == 0, "the page's script parses")
    n = len(fake.lines)
    c1 = post(base, "/cmd", {"cmd": "core", "to": "nextbars"})
    c2 = post(base, "/cmd", {"cmd": "core", "to": "bogus"})
    time.sleep(0.3)
    sent = [l for l in fake.lines[n:] if l.startswith("core ")]
    check(c1 == 200 and c2 == 400 and sent == ["core nextbars"],
          "a list entry loads through /cmd core, an unknown name is refused (%s %s %s)" % (c1, c2, sent))
finally:
    p.terminate()
    p.wait()
shutil.rmtree(work, ignore_errors=True)
print("all PASS" if not fails else "%d FAIL" % len(fails))
sys.exit(1 if fails else 0)
