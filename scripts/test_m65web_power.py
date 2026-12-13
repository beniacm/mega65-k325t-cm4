#!/usr/bin/env python3
"""test_m65web_power.py -- the browser viewer's power control (--power-*-cmd), on the PC.

  python3 scripts/test_m65web_power.py          (about 2.5 minutes: the 120 s refusal runs in parallel)

A fake rig per scenario: a fake plug (this file with --fake-plug DIR on|off|status), a fake ping
(--fake-ping DIR) and a fake m65d on 127.0.0.1, all sharing one state directory.  The fake module
records a VIOLATION whenever its plug is switched off while it still answers ping.  Each scenario
also runs against a broken variant of the viewer (or a broken probe) that its checks must catch:
a scenario whose control passes is a FAIL.  Exit 0 = all PASS."""
import json
import os
import re
import shlex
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
ME = os.path.abspath(__file__)
VIEWER = os.path.join(HERE, "m65web.py")


# ---- the fake plug and ping (run by the viewer as commands) ----------------------------------------------
def fake_cmd(argv):
    if argv[0] == "--fake-plug":
        if len(argv) != 3 or argv[2] not in ("on", "off", "status"):
            print("usage: --fake-plug DIR on|off|status", file=sys.stderr)
            return 2
        d, op = argv[1], argv[2]
        if op == "status":
            print(open(os.path.join(d, "plug")).read().strip())
            return 0
        with open(os.path.join(d, "plug"), "w") as f:
            f.write(op.upper())
        with open(os.path.join(d, "plug.log"), "a") as f:
            f.write("%.3f %s\n" % (time.time(), op))
        print("%s -> fake plug" % op)
        return 0
    if argv[0] == "--fake-ping" and len(argv) == 2:
        alive = open(os.path.join(argv[1], "alive")).read().strip() == "1"
        with open(os.path.join(argv[1], "pings"), "a") as f:
            f.write("%.3f %d\n" % (time.time(), alive))
        if not alive:
            time.sleep(0.3)             # shorter than ping -W 1: the viewer must keep the 1 s spacing itself
        return 0 if alive else 1
    return 2


if len(sys.argv) > 1 and sys.argv[1].startswith("--fake-"):
    sys.exit(fake_cmd(sys.argv[1:]))

results = []                            # (ok, text)
rlock = threading.Lock()


class World:
    """the fake module behind a fake plug.  mode: what happens after m65d poweroff:
    normal (m65d gone at 1 s, ping silent at 4 s), late (silent at 30 s), hang (m65d gone, ping answers
    for ever), flap (silent 15 s, answers again 19 s, silent for good 23 s); m65d=False: m65d not
    running (the module answers ping)."""
    SCHED = {"normal": [(1, "m65d", 0), (4, "alive", 0)], "late": [(1, "m65d", 0), (30, "alive", 0)],
             "hang": [(1, "m65d", 0)],
             "flap": [(1, "m65d", 0), (15, "alive", 0), (19, "alive", 1), (23, "alive", 0)]}
    BOOT = [(3, "alive", 1), (6, "m65d", 1)]

    def __init__(self, base, plug="ON", mode="normal", m65d=True, blackhole=False):
        self.dir = tempfile.mkdtemp(prefix="world", dir=base)
        self.blackhole, self.held = blackhole, []     # blackhole: m65d's port takes connections, never answers
        self.mode = mode
        self.put("plug", plug)
        self.put("alive", "1" if plug == "ON" else "0")
        self.m65d = plug == "ON" and m65d
        self.lines, self.down_conns, self.violations = [], 0, []
        self.t_poweroff = None
        self.lock = threading.Lock()
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(16)
        self.port = self.srv.getsockname()[1]
        self.stop = False
        threading.Thread(target=self.serve, daemon=True).start()
        threading.Thread(target=self.plugwatch, daemon=True).start()

    def put(self, name, v):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(v)

    def get(self, name):
        try:
            return open(os.path.join(self.dir, name)).read().strip()
        except OSError:
            return ""

    def cmd(self, *a):
        return [sys.executable, ME] + list(a[:1]) + [self.dir] + list(a[1:])

    def later(self, sched):
        def go():
            t0 = time.time()
            for t, what, v in sched:
                time.sleep(max(0.0, t0 + t - time.time()))
                if self.get("plug") != "ON" or self.stop:
                    return
                if what == "m65d":
                    self.m65d = bool(v)
                else:
                    self.put("alive", str(v))
        threading.Thread(target=go, daemon=True).start()

    def plugwatch(self):
        last = self.get("plug")
        while not self.stop:
            time.sleep(0.05)
            now = self.get("plug")
            if now == last:
                continue
            if now == "OFF":
                if self.get("alive") == "1":
                    self.violations.append("plug switched off at %.3f while the module answered ping" % time.time())
                self.put("alive", "0")
                self.m65d = False
            elif now == "ON":
                self.later(self.BOOT)
            last = now

    def reply(self, line):
        a = line.split()
        if not a:
            return "err empty"
        self.lines.append((time.time(), line))
        if a[0] == "core" and len(a) == 1:
            return "ok core=mega65 slot1=x16"
        if a[0] == "caps":
            return "ok caps cores=1,5"
        if a[0] == "inputs":
            return "ok port1=----- port2=----- ports=normal"
        if a[0] == "poweroff":
            self.t_poweroff = time.time()
            self.later(self.SCHED[self.mode])
            return "ok shutting down"
        if a[0] in ("keys", "restore", "reset", "mouse", "pckeys", "capslock"):
            return "ok"
        return "err unknown command"

    def serve(self):
        while True:
            c, _ = self.srv.accept()
            if not self.m65d:
                with self.lock:
                    self.down_conns += 1
                if self.blackhole:
                    self.held.append(c)     # a module going down / booting: the viewer's read times out
                else:
                    c.close()               # nobody home: the viewer reads an empty reply
                continue
            threading.Thread(target=self.client, args=(c,), daemon=True).start()

    def client(self, c):
        buf = b""
        with c:
            c.settimeout(5)
            try:
                while True:
                    d = c.recv(4096)
                    if not d:
                        return
                    buf += d
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        c.sendall((self.reply(line.decode().strip()) + "\n").encode())
            except OSError:
                return

    def plug_log(self):
        out = []
        for l in self.get("plug.log").splitlines():
            t, op = l.split()
            out.append((float(t), op))
        return out

    def pings(self):
        return [(float(t), v == "1") for t, v in (l.split() for l in self.get("pings").splitlines())]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Viewer:
    def __init__(self, src, world, power=True, extra=(), on_cmd=None, video=None):
        self.port = free_port()
        self.logf = os.path.join(world.dir, "viewer.log")
        argv = [sys.executable, "-u", src, "--bind", "127.0.0.1:%d" % self.port, "--m65", "127.0.0.1",
                "--ctl-port", str(world.port), "--spool", os.path.join(world.dir, "spool"),
                "--mon-port", str(free_port())]
        argv += ["--video", video] if video else ["--no-capture"]
        if power:
            argv += ["--power-on-cmd", on_cmd or shlex.join(world.cmd("--fake-plug", "on")),
                     "--power-off-cmd", shlex.join(world.cmd("--fake-plug", "off")),
                     "--power-status-cmd", shlex.join(world.cmd("--fake-plug", "status")),
                     "--power-ping-cmd", shlex.join(world.cmd("--fake-ping"))]
        self.p = subprocess.Popen(list(argv) + list(extra), stdout=open(self.logf, "w"), stderr=subprocess.STDOUT)
        self.base = "http://127.0.0.1:%d" % self.port
        for _ in range(50):
            try:
                urllib.request.urlopen(self.base + "/state", timeout=2).read()
                break
            except OSError:
                time.sleep(0.2)
        self.states = []                # (t, power state) as a page polling every second saw them
        self.dts = []                   # (t, /state answer time, power state)
        self.polling = True
        threading.Thread(target=self.poll, daemon=True).start()

    def poll(self):
        while self.polling:
            try:
                t0 = time.time()
                s = self.get("/state")
                self.states.append((time.time(), s.get("power", {}).get("state")))
                self.dts.append((t0, time.time() - t0, s.get("power", {}).get("state")))
            except (OSError, ValueError):
                pass
            time.sleep(1.0)

    def get(self, path, timeout=10):
        return json.loads(urllib.request.urlopen(self.base + path, timeout=timeout).read())

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST")
        try:
            r = urllib.request.urlopen(req, timeout=15)
            return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    def power(self):
        return self.get("/state").get("power", {})

    def wait(self, cond, limit):
        t0 = time.time()
        while time.time() - t0 < limit:
            p = self.power()
            if cond(p):
                return p
            time.sleep(0.5)
        return self.power()

    def log(self):
        return open(self.logf).read()

    def close(self):
        self.polling = False
        self.p.terminate()
        try:
            self.p.wait(10)
        except subprocess.TimeoutExpired:
            self.p.kill()


# ---- the checks ------------------------------------------------------------------------------------------
def off_checks(w, v, t_req, label):
    """a clean power off: plug cut once, only after >= 5 failed pings in a row (>= 0.9 s apart) and >= 20 s"""
    out = []
    cuts = [t for t, op in w.plug_log() if op == "off"]
    out.append((len(cuts) == 1, "%s: the plug was switched off once (%d)" % (label, len(cuts))))
    out.append((not w.violations, "%s: never cut while the module answered%s" % (label, ": " + w.violations[0] if w.violations else "")))
    if cuts:
        t_cut = cuts[0]
        before = [(t, a) for t, a in w.pings() if t_req <= t < t_cut]
        tail = before[-5:]
        ok = len(tail) == 5 and not any(a for _, a in tail)
        out.append((ok, "%s: the 5 pings before the cut all failed (%s)" % (label, "".join("01"[a] for _, a in before[-8:]))))
        gaps = [b[0] - a[0] for a, b in zip(tail, tail[1:])]
        out.append((len(gaps) == 4 and min(gaps) >= 0.9, "%s: those pings >= 0.9 s apart (%s)" % (
            label, ", ".join("%.2f" % g for g in gaps))))
        out.append((t_cut - t_req >= 20.0, "%s: cut %.1f s after the request (>= 20)" % (label, t_cut - t_req)))
    p = v.wait(lambda p: not p.get("busy"), 20)
    out.append((p.get("state") == "off" and p.get("plug") == "OFF" and w.get("plug") == "OFF",
                "%s: page state %s, plug %s" % (label, p.get("state"), w.get("plug"))))
    lg = v.log()
    out.append(("first failed ping" in lg and "switching the plug off" in lg, "%s: the viewer log has the first failed ping "
                "and the moment of the cut" % label))
    out.append(("Traceback" not in lg, "%s: no exception in the viewer log" % label))
    return out


def sc_off(src, base, mode, label):
    w = World(base, mode=mode)
    v = Viewer(src, w)
    try:
        time.sleep(3)
        out = []
        p = v.power()
        out.append((p.get("enabled") and p.get("state") == "on", "%s: state on at the start (%s)" % (label, p.get("state"))))
        code, r = v.post("/power", {"op": "off"})
        out.append((code == 409 and w.t_poweroff is None, "%s: off without the confirmation refused (%d)" % (label, code)))
        t_req = time.time()
        code, r = v.post("/power", {"op": "off", "confirm": True})
        out.append((code == 200, "%s: off accepted: %s" % (label, r.get("msg"))))
        v.wait(lambda p: not p.get("busy"), 75)
        out += off_checks(w, v, t_req, label)
        return out
    finally:
        v.close()


def sc_hang(src, base):
    """the module keeps answering: no cut at 120 s, the page says why"""
    label = "refusal (module keeps answering)"
    w = World(base, mode="hang")
    v = Viewer(src, w)
    try:
        time.sleep(3)
        code, r = v.post("/power", {"op": "off", "confirm": True})
        out = [(code == 200, "%s: off accepted" % label)]
        p = v.wait(lambda p: not p.get("busy"), 140)
        time.sleep(3)
        out.append((w.get("plug") == "ON" and not w.plug_log(), "%s: plug stays ON, no off command (%s)" % (label, w.plug_log())))
        out.append((not w.violations, "%s: no violation" % label))
        out.append((p.get("ok") is False and "still answers" in p.get("result", ""), "%s: the page says why: %s" % (label, p.get("result"))))
        lim = (p.get("timings") or {}).get("limit", 0)
        out.append((119.0 <= lim <= 125.0, "%s: given up at %.1f s (120)" % (label, lim)))
        out.append((v.power().get("state") == "on", "%s: page state afterwards %s" % (label, v.power().get("state"))))
        out.append(("Traceback" not in v.log(), "%s: no exception" % label))
        return out
    finally:
        v.close()


def sc_nom65d(src, base):
    """m65d not running, the module up: refused at once; cut anyway only confirmed"""
    label = "m65d unreachable"
    w = World(base, m65d=False)
    v = Viewer(src, w)
    try:
        time.sleep(4)
        t0 = time.time()
        code, r = v.post("/power", {"op": "off", "confirm": True})
        p = v.wait(lambda p: not p.get("busy"), 10)
        out = [(not p.get("busy") and time.time() - t0 < 12, "%s: off answered within 10 s" % label)]
        out.append((p.get("ok") is False and "m65d unreachable" in p.get("result", ""), "%s: the page says why: %s" % (label, p.get("result"))))
        time.sleep(2)
        out.append((w.get("plug") == "ON" and not w.plug_log(), "%s: plug stays ON" % label))
        time.sleep(3)
        p = v.power()
        out.append((p.get("can_cut") is True, "%s: 'Cut power anyway' offered (can_cut)" % label))
        code, r = v.post("/power", {"op": "cut"})
        time.sleep(2)
        out.append((code == 409 and w.get("plug") == "ON", "%s: cut without its confirmation refused (%d)" % (label, code)))
        code, r = v.post("/power", {"op": "cut", "confirm": True})
        time.sleep(2)
        out.append((code == 409 and w.get("plug") == "ON", "%s: cut with confirm=true (not the text) refused (%d)" % (label, code)))
        code, r = v.post("/power", {"op": "cut", "confirm": "cut power anyway"})
        p = v.wait(lambda p: not p.get("busy"), 20)
        out.append((code == 200 and w.get("plug") == "OFF" and p.get("state") == "off",
                    "%s: confirmed cut: plug %s, state %s" % (label, w.get("plug"), p.get("state"))))
        out.append(("Traceback" not in v.log(), "%s: no exception" % label))
        return out
    finally:
        v.close()


def sc_cut_running(src, base):
    """cut anyway while m65d answers: refused"""
    label = "cut while m65d answers"
    w = World(base)
    v = Viewer(src, w)
    try:
        time.sleep(3)
        code, r = v.post("/power", {"op": "cut", "confirm": "cut power anyway"})
        time.sleep(3)
        return [(code == 409 and w.get("plug") == "ON" and not w.violations,
                 "%s: refused (%d: %s), plug %s" % (label, code, r.get("msg"), w.get("plug")))]
    finally:
        v.close()


def sc_one(src, base):
    """one action at a time; a second page sees the same state"""
    label = "one action at a time"
    w = World(base)
    v = Viewer(src, w)
    try:
        time.sleep(3)
        code1, _ = v.post("/power", {"op": "off", "confirm": True})
        code2, r2 = v.post("/power", {"op": "on"})
        code3, _ = v.post("/power", {"op": "off", "confirm": True})
        out = [(code1 == 200 and code2 == 409 and code3 == 409, "%s: off 200, then on %d (%s), off %d" % (
            label, code2, r2.get("msg"), code3))]
        a, b = v.power(), v.get("/power")
        out.append((a.get("state") == b.get("state") == "shutting down" and a.get("busy") and b.get("busy"),
                    "%s: a second page sees the same state (%s / %s)" % (label, a.get("state"), b.get("state"))))
        v.wait(lambda p: not p.get("busy"), 60)
        ons = [op for _, op in w.plug_log() if op == "on"]
        out.append((not ons and not w.violations, "%s: no plug on during the off" % label))
        return out
    finally:
        v.close()


def sc_on(src, base):
    """the rig off at the start: the page while off (P4), then Power on, everything works again"""
    label = "power on / while off"
    w = World(base, plug="OFF")
    v = Viewer(src, w)
    try:
        p = v.wait(lambda p: p.get("state") == "off", 10)
        out = [(p.get("state") == "off", "%s: state off at the start (%s)" % (label, p.get("state")))]
        time.sleep(3)
        c0 = w.down_conns
        t0 = time.time()
        st = v.get("/state")
        out.append((time.time() - t0 < 1.0 and st.get("m65err") == "", "%s: /state fast (%.2f s), no m65d error shown" % (
            label, time.time() - t0)))
        codes = [v.post("/keys", {"sid": "a", "seq": i, "down": ["KeyA"] if i % 2 else []})[0] for i in range(10)]
        codes += [v.post("/cmd", {"cmd": "reset"})[0], v.post("/mouse", {"sid": "a", "seq": 1, "dx": 5, "dy": 0, "b": 1})[0],
                  v.post("/job", {"op": "type", "text": "x"})[0]]
        time.sleep(4)
        out.append((set(codes) == {409}, "%s: keys / cmd / mouse / job answered 409 while off (%s)" % (label, sorted(set(codes)))))
        out.append((w.down_conns == c0, "%s: nothing reached the module's port while off (%d connections)" % (label, w.down_conns - c0)))
        lg = v.log()
        out.append(("m65d" not in lg and "Traceback" not in lg, "%s: no m65d errors, no exception in the viewer log while off" % label))
        t_on = time.time()
        code, r = v.post("/power", {"op": "on"})
        out.append((code == 200, "%s: on accepted: %s" % (label, r.get("msg"))))
        time.sleep(1.5)
        out.append((v.power().get("state") == "starting", "%s: state starting while the module boots" % label))
        p = v.wait(lambda p: not p.get("busy"), 30)
        tm = p.get("timings") or {}
        out.append((p.get("state") == "on" and p.get("ok") is True and "(id 1)" in p.get("result", "") and tm.get("m65d", 0) >= 5.5,
                    "%s: on after m65d answered (%.1f s; %s)" % (label, tm.get("m65d", 0), p.get("result"))))
        out.append(("m65d reachable" in v.log(), "%s: the log has the moment m65d answered" % label))
        time.sleep(3)
        n = len(w.lines)
        v.post("/keys", {"sid": "b", "seq": 1, "down": ["KeyA"]})
        v.post("/keys", {"sid": "b", "seq": 2, "down": []})
        time.sleep(1.5)
        out.append((any(l.startswith("keys") for _, l in w.lines[n:]), "%s: keys reach m65d again without a viewer restart" % label))
        out.append(("Traceback" not in v.log(), "%s: no exception" % label))
        seen = [s for t, s in v.states if t >= t_on]
        out.append(("starting" in seen and seen[-1] == "on", "%s: the page saw %s" % (label, " > ".join(dict.fromkeys(seen)))))
        return out
    finally:
        v.close()


def sc_latency(src, base):
    """m65d's port takes connections but never answers (booting / going down): /state stays fast"""
    label = "/state while m65d hangs"
    w = World(base, plug="OFF", blackhole=True)
    v = Viewer(src, w)
    try:
        v.wait(lambda p: p.get("state") == "off", 10)
        v.post("/power", {"op": "on"})
        v.wait(lambda p: not p.get("busy"), 30)
        time.sleep(3)
        v.post("/power", {"op": "off", "confirm": True})
        v.wait(lambda p: not p.get("busy"), 60)
        out = []
        for phase in ("starting", "shutting down"):
            d = [dt for t, dt, st in v.dts if st == phase]
            out.append((len(d) >= 3 and max(d) < 1.0, "%s: %s: %d answers, slowest %.2f s (< 1 s)" % (
                label, phase, len(d), max(d) if d else -1)))
        out.append((w.get("plug") == "OFF" and not w.violations, "%s: off done, no violation" % label))
        out.append(("Traceback" not in v.log(), "%s: no exception" % label))
        return out
    finally:
        v.close()


def sc_capture(src, base):
    """with a picture source: the dongle stays closed while off, opens again after Power on"""
    label = "capture while off"
    w = World(base, plug="OFF")
    v = Viewer(src, w, video="testsrc")
    stream = []

    def reader():
        try:
            r = urllib.request.urlopen(v.base + "/stream", timeout=60)
            while v.polling:
                if not r.read(4096):
                    break
        except OSError:
            pass
    try:
        v.wait(lambda p: p.get("state") == "off", 10)
        threading.Thread(target=reader, daemon=True).start()
        time.sleep(4)
        st = v.get("/state")
        out = [(st.get("running") is False and st.get("viewers") == 1, "%s: a viewer connected, capture not running (%s)" % (
            label, st.get("running")))]
        v.post("/power", {"op": "on"})
        v.wait(lambda p: not p.get("busy"), 30)
        time.sleep(3)
        st = v.get("/state")
        out.append((st.get("running") is True, "%s: capture running after Power on (%s)" % (label, st.get("running"))))
        return out
    finally:
        v.close()


def sc_noopts(src, base):
    label = "without --power-*"
    w = World(base)
    v = Viewer(src, w, power=False)
    try:
        st = v.get("/state")
        code, _ = v.post("/power", {"op": "on"})
        page = urllib.request.urlopen(v.base + "/", timeout=5).read().decode()
        return [(st.get("power", {}).get("enabled") is False and code == 404 and '<span id="pwr" hidden>' in page,
                 "%s: no power control (enabled %s, POST /power %d)" % (label, st.get("power", {}).get("enabled"), code))]
    finally:
        v.close()


def sc_inject(src, base, shell=False):
    """the commands are split, never given to a shell"""
    label = "no shell"
    w = World(base, plug="OFF")
    mark = os.path.join(w.dir, "pwned")
    on = shlex.join(w.cmd("--fake-plug", "on")) + "; touch " + shlex.quote(mark)
    if shell:                           # the control: the same line through a shell does create the file
        subprocess.run(["sh", "-c", on], capture_output=True)
        return [(not os.path.exists(mark), "%s: '; touch' in --power-on-cmd runs nothing (shell control)" % label)]
    v = Viewer(src, w, on_cmd=on)
    try:
        v.wait(lambda p: p.get("state") == "off", 10)
        v.post("/power", {"op": "on"})
        p = v.wait(lambda p: not p.get("busy"), 20)
        return [(not os.path.exists(mark) and p.get("ok") is False, "%s: '; touch' in --power-on-cmd runs nothing (%s)" % (
            label, p.get("result")))]
    finally:
        v.close()


def sc_page(src, base, broken=False):
    label = "page script"
    w = World(base)
    v = Viewer(src, w)
    try:
        page = urllib.request.urlopen(v.base + "/", timeout=5).read().decode()
        js = os.path.join(w.dir, "page.js")
        code = "\n".join(re.findall(r"<script>(.*?)</script>", page, re.S))
        open(js, "w").write(code + ("\n}" if broken else ""))
        node = shutil.which("node") or shutil.which("nodejs")
        if not node:
            return [(True, "%s: node not found, parse check skipped" % label)]
        r = subprocess.run([node, "--check", js], capture_output=True, text=True)
        return [(r.returncode == 0 and "function powerApply(" in code and "id=\"pwoff\"" in page,
                 "%s: parses (node --check) and has the power control" % label)]
    finally:
        v.close()


# ---- broken variants (failing controls) ------------------------------------------------------------------
MUTANTS = {
    "no-wait": [("            if fails >= self.MIN_FAILS and el >= self.MIN_WAIT:\n",
                 "            if True:\n                first = first or el\n")],
    "cut-at-limit": [("            if el >= self.LIMIT and not fails:\n",
                      "            if el >= self.LIMIT and not fails:\n                first = el\n                break\n            if False:\n")],
    "no-reset": [("                fails, first = 0, None\n", "                pass\n")],
    "ignore-m65d": [("        if not r.startswith(\"ok\"):\n            why =", "        if False:\n            why =")],
    "cut-unconfirmed": [("                if confirm != self.CUT_CONFIRM:", "                if False:")],
    "cut-running": [("        if op == \"cut\" and ask(", "        if op == \"cut\" and False and ask("),
                    ("        if ask(self.host, self.port, \"core\", timeout=3.0):", "        if False:")],
    "no-lock": [("            if self.busy():\n                return False, \"busy", "            if False:\n                return False, \"busy")],
    "no-gate": [("        if self.power.blocked() and u.path in", "        if False and u.path in"),
                ("        if self.paused():\n            return \"\"\n", "")],
    "on-no-wait": [("        while time.time() - t0 < self.UP_LIMIT:\n            time.sleep(1.0)", "        while False:\n            time.sleep(1.0)")],
    "state-blocks": [("            if not pw.blocked():                # going down", "            if True:                # going down"),
                     ('(pw.state == "shutting down" or pw.off()', '(pw.off()')],
    "capture-open": [("and time.time() >= self.pause_until and not self.off()", "and time.time() >= self.pause_until")],
    "always-enabled": [('        self.enabled = bool(on_cmd and off_cmd)', '        self.enabled = True')],
}


def mutant(base, name):
    src = open(VIEWER).read()
    for old, new in MUTANTS[name]:
        if src.count(old) != 1:
            raise RuntimeError("mutant %s: %r found %d times" % (name, old[:50], src.count(old)))
        src = src.replace(old, new)
    p = os.path.join(base, "m65web_%s.py" % name)
    open(p, "w").write(src)
    return p


def main():
    base = tempfile.mkdtemp(prefix="m65webpower")
    plan = [   # (name, real run, [(control name, mutant or None, control run)])
        ("off normal", lambda s: sc_off(s, base, "normal", "off (normal)"), ["no-wait"]),
        ("off late", lambda s: sc_off(s, base, "late", "off (silent at 30 s)"), ["no-wait"]),
        ("off flap", lambda s: sc_off(s, base, "flap", "off (answers again)"), ["no-reset"]),
        ("refusal", lambda s: sc_hang(s, base), ["cut-at-limit"]),
        ("m65d unreachable", lambda s: sc_nom65d(s, base), ["ignore-m65d", "cut-unconfirmed"]),
        ("cut while running", lambda s: sc_cut_running(s, base), ["cut-running"]),
        ("one at a time", lambda s: sc_one(s, base), ["no-lock"]),
        ("on / while off", lambda s: sc_on(s, base), ["no-gate", "on-no-wait"]),
        ("capture", lambda s: sc_capture(s, base), ["capture-open"]),
        ("state latency", lambda s: sc_latency(s, base), ["state-blocks"]),
        ("no options", lambda s: sc_noopts(s, base), ["always-enabled"]),
        ("no shell", lambda s: sc_inject(s, base), [None]),
        ("page", lambda s: sc_page(s, base), [None]),
    ]
    special = {("no shell", None): lambda: sc_inject(VIEWER, base, shell=True),
               ("page", None): lambda: sc_page(VIEWER, base, broken=True)}
    res = {}

    def run(key, f):
        try:
            res[key] = f()
        except Exception as e:
            res[key] = [(False, "%s: test error %r" % (key[0], e))]
    threads = []
    for name, f, controls in plan:
        threads.append(threading.Thread(target=run, args=((name, "real"), lambda f=f: f(VIEWER))))
        for c in controls:
            if (name, c) in special:
                g = special[(name, c)]
            else:
                g = (lambda f=f, c=c: f(mutant(base, c)))
            threads.append(threading.Thread(target=run, args=((name, c), g)))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    fails = 0
    for name, f, controls in plan:
        for ok, what in res[(name, "real")]:
            print("%s  %s" % ("PASS" if ok else "FAIL", what))
            fails += not ok
        for c in controls:
            bad = [what for ok, what in res[(name, c)] if not ok]
            cname = c or ("shell" if name == "no shell" else "broken script")
            print("%s  control %-16s %s" % ("PASS" if bad else "FAIL", cname + ":", "caught: " + bad[0] if bad
                                           else "NOT caught (the checks would pass a broken variant)"))
            fails += not bad
    shutil.rmtree(base, ignore_errors=True)
    print("%d FAIL" % fails if fails else "all PASS")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
