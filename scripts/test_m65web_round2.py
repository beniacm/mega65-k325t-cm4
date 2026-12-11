#!/usr/bin/env python3
"""test_m65web_round2.py -- the viewer's second clean-up round, on the PC: the Next's card in the Files
panel (zxncard), the MEGA65 button group only where it means something, titles from the registry.

  python3 scripts/test_m65web_round2.py [m65web.py to test]

A fake m65d (registry with a JTAG core of id 6 titled "Next test title", caps zxncard) and the viewer
(--no-capture).  Checks: on the Next, jobs zxn_ls / zxn_mkdir / zxn_rm send `zxncard ls|mkdir|rm` and
return the listing; the same jobs are refused on the MEGA65 (nothing sent); the page hides Freezer /
Utilities except on core id 1 and RESTORE / Reset except on ids 1 and 2 (CSS on data-cid), takes titles
from the registry (coreName under node: "Next test title" for the running JTAG core, the registry title for
a flash core, the built-in name only without a registry), and offers the Next card with its reset note.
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
       {"name": "next", "id": 6, "source": "jtag", "title": "Next test title", "file": "n.bit",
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
            return "ok caps cores=1,2,3,4,5,6 hdmi=own corelist=1 jtag=cable zxncard=ls,df,get,put,rm,mkdir"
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
        if a[0] == "zxncard" and a[1] == "ls":
            return "ok " + json.dumps({"dir": a[2] if len(a) > 2 else "/", "entries": [
                {"name": "GAMS", "dir": True, "size": 0}, {"name": "QXL.WIN", "dir": False, "size": 31457280}]})
        if a[0] == "zxncard":
            return "ok " + " ".join(a[1:])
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
    def jobrun(body):
        try:
            r = json.loads(urllib.request.urlopen(urllib.request.Request(base + "/job", data=json.dumps(body).encode(),
                                                                         method="POST"), timeout=10).read())
        except urllib.error.HTTPError as e:
            r = json.loads(e.read() or b"{}")
        if not r.get("ok"):
            return r
        for _ in range(50):
            j = json.loads(urllib.request.urlopen(base + "/job", timeout=5).read())
            if j.get("state") != "running":
                return j
            time.sleep(0.1)
        return j
    fake.core, fake.jtag = "next", "next"
    time.sleep(2.6)
    n = len(fake.lines)
    j1 = jobrun({"op": "zxn_ls", "path": "/"})
    j2 = jobrun({"op": "zxn_mkdir", "path": "/NEWDIR"})
    j3 = jobrun({"op": "zxn_rm", "path": "/OLD.TXT"})
    sent = [l for l in fake.lines[n:] if l.startswith("zxncard")]
    check(j1.get("state") == "done" and [e["name"] for e in (j1.get("result") or {}).get("entries", [])] == ["GAMS", "QXL.WIN"]
          and j2.get("state") == "done" and j3.get("state") == "done"
          and sent == ["zxncard ls /", "zxncard mkdir /NEWDIR", "zxncard rm /OLD.TXT"],
          "on the Next: zxn_ls / zxn_mkdir / zxn_rm through zxncard (%s; %s)" % (sent, [j1.get("state"), j2.get("state"), j3.get("state")]))
    fake.core, fake.jtag = "mega65", None
    time.sleep(2.6)
    n = len(fake.lines)
    j4 = jobrun({"op": "zxn_ls", "path": "/"})
    check(j4.get("ok") is False and not [l for l in fake.lines[n:] if l.startswith("zxncard")],
          "on the MEGA65: the Next card jobs refused, nothing sent (%s)" % j4.get("msg"))
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    check('body:not([data-cid="1"]):not([data-cid="2"]) .m65c64,body:not([data-cid="1"]) .m65core{display:none}' in page
          and 'id="bfrz" class="m65core"' in page and 'id="bres" class="m65c64"' in page
          and 'id="brst" class="m65c64"' in page and 'id="butl" class="m65core"' in page,
          "the MEGA65 group: Freezer / Utilities on id 1 only, RESTORE / Reset on ids 1 and 2")
    check("'List the Next card'" in page and "holds the Next in reset" in page and "zxn_put" in page,
          "the Files panel offers the Next card with the reset note")
    m = re.search(r"(function coreName\(c\)\{.*?\n\})", page, re.S)
    node = shutil.which("node") or shutil.which("nodejs")
    if m and node:
        js = "const CORENAME = {mega65: 'MEGA65', x16: 'X16'};\nlet S = %s;\n%s\n" % (json.dumps({"cores": {"cores": REG}}), m.group(1))
        js += "const a = [coreName('next'), coreName('x16')]; S = {}; a.push(coreName('x16'), coreName('next'));\n"
        js += "console.log(JSON.stringify(a));"
        f = os.path.join(work, "names.js")
        open(f, "w").write(js)
        r = json.loads(subprocess.run([node, f], capture_output=True, text=True).stdout or "null")
        check(r == ["Next test title", "X16", "X16", ""], "titles from the registry, the built-in table only without it (%s)" % r)
    else:
        check(False, "coreName in the page (and node to run it)")
finally:
    p.terminate()
    p.wait()
shutil.rmtree(work, ignore_errors=True)
print("all PASS" if not fails else "%d FAIL" % len(fails))
sys.exit(1 if fails else 0)
