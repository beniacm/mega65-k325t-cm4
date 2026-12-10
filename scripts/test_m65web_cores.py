#!/usr/bin/env python3
"""test_m65web_cores.py -- the browser viewer's core buttons with the m65d core registry, on the PC.

  python3 scripts/test_m65web_cores.py

A fake m65d on 127.0.0.1 (core / cores / caps / inputs; `core other` "loads" for 5 s with progress,
then core 9 runs) and scripts/m65web.py --no-capture against it.  Checks with failing controls:
/state carries the registry (cores) and the load's progress; /cmd core accepts a registry name and
refuses an unknown one (400) and, with an m65d without the registry (no corelist in caps), refuses
the JTAG name while mega65 / slot1 still pass; the page's script parses (node --check, when node is
there) and has the registry button code.  Exit 0 = all PASS."""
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
fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


class FakeM65d:
    def __init__(self, registry=True):
        self.registry = registry
        self.core, self.load_t0, self.load_name = "mega65", None, None
        self.last = None
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.lines = []
        threading.Thread(target=self.run, daemon=True).start()

    def loading(self):
        if self.load_t0 and time.time() - self.load_t0 > 5.0:
            self.core, self.load_t0 = self.load_name, None
            self.last = {"name": self.load_name, "kind": "load", "ok": True, "rc": 0, "seconds": 5.0, "why": "",
                         "recovered": False, "at": time.time()}
        return self.load_t0 is not None

    def reply(self, line):
        self.lines.append(line)
        a = line.split()
        if a[0] == "caps":
            return "ok caps cores=1,2,3,4,5 hdmi=own" + (" corelist=1 jtag=cable" if self.registry else "")
        if a[0] == "inputs":
            return "ok port1=----- port2=----- ports=normal"
        if a[0] == "cores" and self.registry:
            ld = self.loading()
            return "ok " + json.dumps({
                "cores": [{"name": "mega65", "id": 1, "source": "flash", "title": "MEGA65", "slot": 0},
                          {"name": "x16", "id": 5, "source": "flash", "title": "X16", "slot": 1},
                          {"name": "other", "id": 9, "source": "jtag", "title": "Other core",
                           "file": "other.bit", "present": True, "estimate": 3.0}],
                "slot1": "x16", "cable": True, "problems": [], "jtag_loaded": self.core if self.core == "other" else None,
                "last": self.last, "running": None if ld else self.core,
                "loading": {"name": self.load_name, "kind": "load", "elapsed": time.time() - self.load_t0,
                            "estimate": 3.0, "progress": int((time.time() - self.load_t0) * 20)} if ld else None})
        if a[0] == "core":
            if len(a) == 1:
                if self.loading():
                    return "ok core=None slot1=x16 loading=%s" % self.load_name
                return "ok core=%s slot1=x16%s" % (self.core, " jtag=other" if self.core == "other" else "")
            if a[1] == "other" and self.registry:
                self.load_t0, self.load_name = time.time(), "other"
                return "ok loading other over JTAG (about 5 s)"
            self.core = "mega65" if a[1] == "mega65" else "x16"
            return "ok switching to %s" % self.core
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


def start_viewer(fake, spool):
    port = free_port()
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "m65web.py"), "--bind", "127.0.0.1:%d" % port,
                          "--m65", "127.0.0.1", "--ctl-port", str(fake.port), "--no-capture", "--spool", spool,
                          "--mon-port", str(free_port())],
                         stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/state", timeout=1).read()
            break
        except OSError:
            time.sleep(0.2)
    return p, base


def get(base, path):
    return json.loads(urllib.request.urlopen(base + path, timeout=5).read())


def post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=10)
        return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


work = tempfile.mkdtemp(prefix="m65webcores")
fake = FakeM65d()
p, base = start_viewer(fake, work)
try:
    time.sleep(2.5)                                    # caps known (second query)
    st = get(base, "/state")
    names = [c["name"] for c in (st.get("cores") or {}).get("cores", [])]
    check(names == ["mega65", "x16", "other"], "/state carries the registry: %s" % names)
    code, r = post(base, "/cmd", {"cmd": "core", "to": "bogus"})
    check(code == 400 and not any(l == "core bogus" for l in fake.lines), "an unknown core name: 400, nothing sent")
    code, r = post(base, "/cmd", {"cmd": "core", "to": "other"})
    check(code == 200 and r.get("reply", "").startswith("ok loading other"), "core other: %s" % r)
    time.sleep(2.6)
    st = get(base, "/state")
    ld = (st.get("cores") or {}).get("loading") or {}
    check(st.get("switching") is True and ld.get("name") == "other" and ld.get("progress", 0) > 0,
          "/state during the load: switching, loading other %s%%" % ld.get("progress"))
    time.sleep(3.5)
    st = get(base, "/state")
    check(st.get("core") == "other" and (st.get("cores") or {}).get("last", {}).get("ok") is True,
          "after the load: core other, last ok")
    code, r = post(base, "/cmd", {"cmd": "core", "to": "mega65"})
    check(code == 200 and r.get("reply", "").startswith("ok switching to mega65"), "core mega65 from the page: %s" % r)
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    check("function coreButtons()" in page and 'id="bcores"' in page, "the page has the registry buttons")
    node = shutil.which("node") or shutil.which("nodejs")
    if node:
        js = os.path.join(work, "page.js")
        open(js, "w").write("\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)))
        r = subprocess.run([node, "--check", js], capture_output=True, text=True)
        check(r.returncode == 0, "the page's script parses (node --check)%s" % (": " + r.stderr[:300] if r.returncode else ""))
        bad = os.path.join(work, "bad.js")
        open(bad, "w").write("function x( {")
        check(subprocess.run([node, "--check", bad], capture_output=True).returncode != 0,
              "control: node --check rejects a broken script")
finally:
    p.terminate()
    p.wait()

# an m65d without the registry
fake2 = FakeM65d(registry=False)
p, base = start_viewer(fake2, work)
try:
    time.sleep(2.5)
    st = get(base, "/state")
    check(st.get("cores") is None, "old m65d: no registry in /state")
    code, r = post(base, "/cmd", {"cmd": "core", "to": "other"})
    check(code == 400 and not any(l.startswith("core other") for l in fake2.lines),
          "old m65d: a JTAG name is refused (400), nothing sent")
    code, r = post(base, "/cmd", {"cmd": "core", "to": "slot1"})
    check(code == 200 and "core slot1" in fake2.lines, "old m65d: slot1 still passes")
finally:
    p.terminate()
    p.wait()
shutil.rmtree(work, ignore_errors=True)
print("%d FAIL" % len(fails) if fails else "all PASS")
sys.exit(1 if fails else 0)
