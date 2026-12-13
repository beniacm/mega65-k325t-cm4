#!/usr/bin/env python3
"""test_m65web_zxnserver.py -- the viewer's link to a server the Next's program runs (modem server mode).

  python3 scripts/test_m65web_zxnserver.py [m65web.py to test]

A fake m65d on 127.0.0.1 and the viewer (--no-capture) against it.  Checks: while the Next-compatible core
runs and m65d's `zxn status` carries esp_server=ADDR:PORT, /state has zxn_server "ADDR:PORT"; without it
(server off) zxn_server is ""; on the MEGA65 it is "" even if an old status said otherwise; the page has
the link element (new tab, rel noopener, hidden until there is a server) and the script that fills it
with "Served by the Next: http://ADDR:PORT/" (":80" left out), and the script parses (node --check).  The viewer only
shows the address: nothing is proxied.
Control: run it with the viewer of next-webmouse (d1d615a): it must FAIL.  Exit 0 = all PASS."""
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
        self.core, self.server = "zx", ""
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def reply(self, line):
        a = line.split()
        if not a:
            return "err"
        if a[0] == "caps":
            return "ok caps cores=1,2,3,4,5,6 hdmi=own corelist=1 jtag=cable zxn=nmi,drive zxncard=ls"
        if a[0] == "inputs":
            return "ok port1=----- port2=----- ports=normal"
        if a[0] == "cores":
            return "ok " + json.dumps({
                "cores": [{"name": "mega65", "id": 1, "source": "flash", "title": "MEGA65", "slot": 0},
                          {"name": "zx", "id": 6, "source": "jtag", "title": "Next-compatible core",
                           "file": "next.bit", "present": True, "estimate": 3.0}],
                "slot1": "x16", "cable": True, "problems": [], "jtag_loaded": None, "last": None,
                "running": self.core, "loading": None})
        if a[0] == "core" and len(a) == 1:
            return "ok core=%s slot1=x16" % self.core
        if a[0] == "zxn" and a[1:] == ["status"]:
            if self.core != "zx":
                return "err zxn: not running"
            return "ok zxn hz=50 lost=0 esp=on(pid 4242)" + (
                " esp_server=%s esp_accepted=2 esp_open=1" % self.server if self.server else "")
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


def state():
    return json.loads(urllib.request.urlopen(base + "/state", timeout=5).read())


work = tempfile.mkdtemp(prefix="m65webzsrv")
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
    st = state()
    check(st.get("fam") == "zxn" and st.get("zxn_server") == "", "Next, server off: zxn_server '' (%r)" % st.get("zxn_server"))
    fake.server = "192.168.1.215:80"
    time.sleep(2.6)
    st = state()
    check(st.get("zxn_server") == "192.168.1.215:80", "server on: zxn_server 192.168.1.215:80 (%r)" % st.get("zxn_server"))
    fake.server = ""
    time.sleep(2.6)
    check(state().get("zxn_server") == "", "server off again: zxn_server ''")
    fake.server = "192.168.1.215:8080"
    time.sleep(2.6)
    check(state().get("zxn_server") == "192.168.1.215:8080", "another port: 192.168.1.215:8080")
    fake.core = "mega65"
    time.sleep(2.6)
    st = state()
    check(st.get("fam") == "m65" and st.get("zxn_server") == "", "MEGA65: zxn_server '' (%r)" % st.get("zxn_server"))
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    m = re.search(r'<a id="zsrv"([^>]*)>', page)
    attrs = m.group(1) if m else ""
    check(m is not None and 'target="_blank"' in attrs and 'rel="noopener"' in attrs and " hidden" in attrs,
          "the page has the link (new tab, noopener, hidden at first)")
    check("'Served by the Next: ' + zu" in page and "'http://' + zs + '/'" in page
          and "s.zxn_server || '').replace(/:80$/, '')" in page,
          "the script writes 'Served by the Next: http://ADDR[:PORT]/' (no :80)")
    node = shutil.which("node") or shutil.which("nodejs")
    if node:
        js = os.path.join(work, "page.js")
        open(js, "w").write("\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)))
        r = subprocess.run([node, "--check", js], capture_output=True, text=True)
        check(r.returncode == 0, "the page's script parses (node --check)%s" % (": " + r.stderr[:300] if r.returncode else ""))
finally:
    p.terminate()
    p.wait()
    shutil.rmtree(work, ignore_errors=True)
print("all PASS" if not fails else "FAILED: %d" % len(fails))
sys.exit(1 if fails else 0)
