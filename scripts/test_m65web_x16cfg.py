#!/usr/bin/env python3
"""test_m65web_x16cfg.py -- the viewer's X16 speed / CPU controls (m65d `x16 ...`), on the PC.

  python3 scripts/test_m65web_x16cfg.py [m65web.py to test]

A fake m65d on 127.0.0.1 (core / cores / caps / x16 status / x16 speed / x16 cpu) and the viewer
(--no-capture) against it.  Checks: with the X16 core of a build with both options /state carries x16cfg
(options, MHz, steps, CPU); the Turbo button's request goes out as `x16 speed next` and the state follows;
the CPU button's as `x16 cpu 816 reset`; anything else (an unknown step word, a CPU that is not 02 / 816 /
toggle) is refused with 400 and nothing is sent; on the MEGA65 the request is refused ("not on this core") and
/state has no x16cfg; the page's button logic (x16Ctl, run under node): enabled with "Turbo 16 MHz" /
"CPU 65C02" on that build, Turbo only on the 65C02-only build, both disabled with a tooltip on a build without
the options and with an m65d without the command; the page's script parses (node --check).
Control: the viewer of the base branch (`git show filehost-update:scripts/m65web.py > old.py`) must FAIL.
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
    STEPS = [8, 16, 24, 32]

    def __init__(self):
        self.core, self.build, self.step, self.cpu, self.lines = "x16", "t64", 0, "02", []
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
            return "ok caps cores=1,2,3,4,5,6 hdmi=own corelist=1 jtag=cable x16cfg=1"
        if a[0] == "cores":
            return "ok " + json.dumps({
                "cores": [{"name": "mega65", "id": 1, "source": "flash", "title": "MEGA65", "slot": 0},
                          {"name": "x16", "id": 5, "source": "flash", "title": "X16", "slot": 1}],
                "slot1": "x16", "cable": True, "problems": [], "jtag_loaded": None, "last": None,
                "running": self.core, "loading": None})
        if a[0] == "core" and len(a) == 1:
            return "ok core=%s slot1=x16" % self.core
        if a[0] == "x16":
            if self.build == "old":
                return "err unknown command"
            if self.core != "x16":
                return "err x16: the X16 core is not running (core %s)" % self.core
            if self.build == "none":
                return ("ok x16 options=none (this X16 build has no speed / CPU option)" if a[1:] == ["status"]
                        else "err x16: this X16 build has no speed / CPU option")
            if a[1:] == ["status"]:
                return "ok x16 options=%s cpu=%s next=%s step=%d mhz=%d steps=%s oc=0" % (
                    "turbo,816" if self.build == "t64" else "turbo", self.cpu, self.cpu, self.step,
                    self.STEPS[self.step], ",".join(map(str, self.STEPS)))
            if a[1:] == ["speed", "next"]:
                self.step = (self.step + 1) % len(self.STEPS)
                return "ok x16 speed step %d = %d MHz" % (self.step, self.STEPS[self.step])
            if a[1] == "cpu" and a[2] in ("02", "816") and a[3:] == ["reset"]:
                self.cpu, self.step = a[2], 0
                return "ok x16 cpu %s selected; machine reset (speed back to step 0)" % a[2]
            return "err x16 usage"
        if a[0] in ("pckeys", "keys", "restore", "capslock"):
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
        r = urllib.request.urlopen(req, timeout=15)
        return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def cmds_since(n):
    return [l for l in fake.lines[n:] if l.startswith("x16 ") and l != "x16 status"]


work = tempfile.mkdtemp(prefix="m65webx16cfg")
fake = FakeM65d()
port = free_port()
p = subprocess.Popen([sys.executable, WEB, "--bind", "127.0.0.1:%d" % port, "--m65", "127.0.0.1",
                      "--ctl-port", str(fake.port), "--no-capture", "--spool", work, "--mon-port", str(free_port())],
                     stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
base = "http://127.0.0.1:%d" % port
page = ""
try:
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/state", timeout=1).read()
            break
        except OSError:
            time.sleep(0.2)
    time.sleep(2.5)
    st = get(base, "/state")
    x = st.get("x16cfg") or {}
    check(st.get("fam") == "x16" and x.get("options") == ["turbo", "816"] and x.get("mhz") == 8
          and x.get("steps") == [8, 16, 24, 32] and x.get("cpu") == "02", "X16 (both options): /state x16cfg %s" % x)
    n = len(fake.lines)
    c1, r1 = post(base, "/cmd", {"cmd": "x16", "what": "speed", "arg": "next"})
    time.sleep(2.6)
    x = get(base, "/state").get("x16cfg") or {}
    check(c1 == 200 and cmds_since(n) == ["x16 speed next"] and "16 MHz" in r1.get("reply", "") and x.get("mhz") == 16,
          "Turbo -> x16 speed next, reply shown, state 16 MHz (%s %s %s %s)" % (c1, cmds_since(n), r1, x.get("mhz")))
    n = len(fake.lines)
    c2, r2 = post(base, "/cmd", {"cmd": "x16", "what": "cpu", "arg": "816"})
    time.sleep(2.6)
    x = get(base, "/state").get("x16cfg") or {}
    check(c2 == 200 and cmds_since(n) == ["x16 cpu 816 reset"] and x.get("cpu") == "816" and x.get("mhz") == 8,
          "CPU -> x16 cpu 816 reset, state 65C816 at 8 MHz (%s %s %s)" % (c2, cmds_since(n), x))
    n = len(fake.lines)
    bad = [post(base, "/cmd", b)[0] for b in ({"cmd": "x16", "what": "speed", "arg": "next; poweroff"},
                                               {"cmd": "x16", "what": "cpu", "arg": "68000"},
                                               {"cmd": "x16", "what": "poweroff", "arg": ""},
                                               {"cmd": "x16", "what": "speed", "arg": "123"})]
    time.sleep(0.3)
    check(bad == [400, 400, 400, 400] and cmds_since(n) == [], "unknown words refused (400), nothing sent (%s %s)"
          % (bad, cmds_since(n)))
    page = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    check('id="xturbo"' in page and 'id="xcpu"' in page, "the page has the X16 Turbo and CPU buttons")
    fake.core = "mega65"
    time.sleep(2.6)
    st = get(base, "/state")
    n = len(fake.lines)
    c3, r3 = post(base, "/cmd", {"cmd": "x16", "what": "speed", "arg": "next"})
    time.sleep(0.3)
    check(st.get("fam") == "m65" and st.get("x16cfg") is None and c3 == 400 and cmds_since(n) == []
          and "not on this core" in r3.get("reply", ""), "MEGA65: no x16cfg, the request refused (%s %s %s)"
          % (st.get("x16cfg"), c3, r3))
finally:
    p.terminate()
    p.wait()

# ---- the page's button logic under node
node = shutil.which("node") or shutil.which("nodejs")
if node and page:
    js = os.path.join(work, "page.js")
    open(js, "w").write("\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)))
    r = subprocess.run([node, "--check", js], capture_output=True, text=True)
    check(r.returncode == 0, "the page's script parses (node --check)%s" % (": " + r.stderr[:300] if r.returncode else ""))
    m = re.search(r"(const CPUN = .*?)\nconst xturbo", page, re.S)
    check(m is not None, "the page has x16Ctl()")
    if m:
        cases = {"t64": {"options": ["turbo", "816"], "cpu": "02", "next": "02", "step": 1, "mhz": 16,
                         "steps": [8, 16, 24, 32], "oc": 0},
                 "t80": {"options": ["turbo"], "cpu": "02", "next": "02", "step": 4, "mhz": 40,
                         "steps": [8, 16, 24, 32, 40], "oc": 0},
                 "c816": {"options": ["816"], "cpu": "816", "next": "816", "step": 0, "mhz": 8, "steps": [8], "oc": 0},
                 "none": {"options": []}, "old": {"na": "m65d has no x16 command (an older daemon)"}, "null": None}
        prog = os.path.join(work, "x16ctl.js")
        open(prog, "w").write(m.group(1) + "\nconst C = %s; const out = {};\n"
                              "for (const k in C) out[k] = x16Ctl(C[k]);\nconsole.log(JSON.stringify(out));\n"
                              % json.dumps(cases))
        r = subprocess.run([node, prog], capture_output=True, text=True)
        v = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
        g = lambda k, b, f: (v.get(k) or {}).get(b, {}).get(f)
        check(g("t64", "t", "dis") is False and g("t64", "t", "text") == "Turbo 16 MHz" and g("t64", "t", "on") is True
              and "8 / 16 / 24 / 32" in g("t64", "t", "title") and g("t64", "c", "dis") is False
              and g("t64", "c", "text") == "CPU 65C02" and "65C816" in g("t64", "c", "title"),
              "x16Ctl, both options: Turbo 16 MHz (on), CPU 65C02 enabled (%s)" % v.get("t64"))
        check(g("t80", "t", "dis") is False and g("t80", "t", "text") == "Turbo 40 MHz" and g("t80", "c", "dis") is True
              and "65C02 only" in g("t80", "c", "title"), "x16Ctl, 65C02-only build: Turbo enabled, CPU disabled (%s)" % v.get("t80"))
        check(g("c816", "t", "dis") is True and "no speed option" in g("c816", "t", "title") and g("c816", "c", "dis") is False
              and g("c816", "c", "text") == "CPU 65C816", "x16Ctl, 65C816 build without turbo (%s)" % v.get("c816"))
        check(all(g(k, b, "dis") is True and g(k, b, "title") for k in ("none", "old", "null") for b in ("t", "c"))
              and "no speed option" in g("none", "t", "title") and "older daemon" in g("old", "c", "title"),
              "x16Ctl: no options / old m65d / unknown: both disabled with a tooltip (%s)" % {k: v.get(k) for k in ("none", "old")})
else:
    check(False, "node not found or no page: the page's logic was not run")
shutil.rmtree(work, ignore_errors=True)
print("%d FAIL" % len(fails) if fails else "all PASS")
sys.exit(1 if fails else 0)
