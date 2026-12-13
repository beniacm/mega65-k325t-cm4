#!/usr/bin/env python3
"""test_m65zxn_esp.py -- m65d's ESP modem life cycle (m65zxn.EspModem), on the PC, with a fake Popen.

  python3 rockchip/test_m65zxn_esp.py [--control nocap|norestart|nolib|noserverenv|nostatus]

Checks: core 6 with STATUS 51 = 0x82 starts m65esp.py with the monitor port and the stats file; the
same core again does not start a second one; core 6 with 0x80 (no ESP UART), core 1 with 0x82 and an
invalid byte (0x02) stop / do not start it; a modem that exits while wanted is restarted, not sooner
than RESTART_S; M65_ZXN_ESP=0 never starts it; stop() terminates by the process object (its pid).
Library: an existing M65_ZXN_LIBRARY folder adds --library DIR (M65_ZXN_LIBRARY_ONLINE=0: also
--library-only; M65_ZXN_LIBRARY_SOURCES: --sources, M65_ZXN_LIBRARY_MAX_SIZE: --max-size); a missing
folder, M65_ZXN_LIBRARY=0 or empty add nothing.  Server mode: M65_ZXN_ESP_SERVER=0 adds --no-server;
`zxn status` shows esp_server / esp_accepted / esp_open from the state file of the running modem only.
Controls (each must FAIL): nocap = the STATUS 51 bit is ignored (core 6 alone starts it); norestart =
poll() never restarts; nolib = the library folder is never passed; noserverenv = M65_ZXN_ESP_SERVER is
ignored; nostatus = zxn status does not show the server.  Exit 0 = all PASS.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m65zxn

fails = []


def check(ok, what):
    print("%s  %s" % ("PASS" if ok else "FAIL", what))
    if not ok:
        fails.append(what)


class FakeProc:
    n = 0

    def __init__(self, args, **kw):
        FakeProc.n += 1
        self.pid = 1000 + FakeProc.n
        self.args, self.kw = args, kw
        self.rc = None
        self.terminated = False

    def poll(self):
        return self.rc

    def terminate(self):
        self.terminated = True
        self.rc = -15

    def kill(self):
        self.rc = -9

    def wait(self, t=None):
        return self.rc


if "--control" in sys.argv:
    c = sys.argv[sys.argv.index("--control") + 1]
    if c == "nocap":
        def update(self, core, cap):                # STATUS 51 ignored: core 6 alone starts it
            self.want = self.enabled and core == m65zxn.ZXN_CORE_ID
            if self.want and not self.running():
                self.start()
            elif not self.want and self.proc is not None:
                self.stop()
        m65zxn.EspModem.update = update
    elif c == "norestart":
        m65zxn.EspModem.poll = lambda self: None
    elif c == "noserverenv":
        _init2 = m65zxn.EspModem.__init__

        def init2(self, *a, **kw):
            _init2(self, *a, **kw)
            self.server = True
        m65zxn.EspModem.__init__ = init2
    elif c == "nostatus":
        m65zxn.EspModem.server_state = lambda self: ""
    elif c == "nolib":
        _init = m65zxn.EspModem.__init__

        def init(self, *a, **kw):                   # the library setting is dropped
            _init(self, *a, **kw)
            self.library = None
        m65zxn.EspModem.__init__ = init
    else:
        sys.exit("unknown control " + c)

procs = []


class Missing:
    terminated = False
    args, kw, rc = [""] * 4, {}, None


def P(i):
    return procs[i] if i < len(procs) else Missing()


def popen(args, **kw):
    p = FakeProc(args, **kw)
    procs.append(p)
    return p


logs = []
os.environ["M65_ZXN_LIBRARY"] = os.path.join(tempfile.gettempdir(), "m65zxn-no-such-library-%d" % os.getpid())
e = m65zxn.EspModem(4510, "/run/m65io.stats", log=logs.append, popen=popen)
e.update(6, 0x82)
check(len(procs) == 1 and P(0).args[-4:] == ["--port", "4510", "--stats", "/run/m65io.stats"]
      and P(0).args[2].endswith("m65esp.py") and "preexec_fn" in P(0).kw, "core 6 + 0x82: m65esp.py started")
e.update(6, 0x82)
check(len(procs) == 1, "the same core again: no second modem")
e.update(6, 0x80)
check(P(0).terminated and not e.running(), "core 6 without the ESP UART (0x80): stopped")
e.update(1, 0x82)
check(len(procs) == 1, "core 1 with 0x82: not started")
e.update(6, 0x02)
check(len(procs) == 1, "an invalid STATUS 51 (0x02): not started")
e.update(6, 0x82)
check(len(procs) == 2 and e.running(), "core 6 + 0x82 again: started")
P(1).rc = 1                                # the modem ended by itself
e.poll()
check(len(procs) == 2, "ended: not restarted sooner than RESTART_S")
e.started_at -= e.RESTART_S + 0.1
e.poll()
check(len(procs) == 3 and e.running(), "ended: restarted after RESTART_S")
e.update(5, 0x80)
check(P(2).terminated and e.state() == "off", "core change (X16): stopped, state off")
class D:                                        # `zxn esp off|on` through zxn_command
    core, core_cap = 6, 0x82
    zxn = None
d = D()
d.esp = m65zxn.EspModem(4510, "/run/m65io.stats", log=logs.append, popen=popen)
d.esp.update(6, 0x82)
n0 = len(procs)
r1 = m65zxn.zxn_command(d, "zxn", "esp off")
r2 = m65zxn.zxn_command(d, "zxn", "esp on")
check(r1 == "ok zxn esp off" and P(n0 - 1).terminated and r2.startswith("ok zxn esp on(pid") and len(procs) == n0 + 1,
      "zxn esp off stops it, zxn esp on starts it again")
d.esp.update(5, 0x80)
os.environ["M65_ZXN_ESP"] = "0"
e2 = m65zxn.EspModem(4510, "/run/m65io.stats", log=logs.append, popen=popen)
e2.update(6, 0x82)
check(len(procs) == n0 + 1, "M65_ZXN_ESP=0: never started")
os.environ.pop("M65_ZXN_ESP")
with tempfile.TemporaryDirectory() as lib:
    def started(env):
        for k in ("M65_ZXN_LIBRARY", "M65_ZXN_LIBRARY_ONLINE", "M65_ZXN_LIBRARY_SOURCES", "M65_ZXN_LIBRARY_MAX_SIZE"):
            os.environ.pop(k, None)
        os.environ.update(env)
        m = m65zxn.EspModem(4510, "/run/m65io.stats", log=logs.append, popen=popen)
        m.update(6, 0x82)
        m.update(5, 0x80)
        return procs[-1].args
    a = started({"M65_ZXN_LIBRARY": lib})
    check(a[-6:] == ["--port", "4510", "--stats", "/run/m65io.stats", "--library", lib],
          "an existing library folder: --library DIR")
    check(any(("library " + lib) in x for x in logs), "the start log names the library")
    a = started({"M65_ZXN_LIBRARY": lib, "M65_ZXN_LIBRARY_ONLINE": "0"})
    check(a[-3:] == ["--library", lib, "--library-only"], "M65_ZXN_LIBRARY_ONLINE=0: --library-only")
    a = started({"M65_ZXN_LIBRARY": lib, "M65_ZXN_LIBRARY_SOURCES": "local,zxdb,pouet",
                 "M65_ZXN_LIBRARY_MAX_SIZE": "200000"})
    check(a[-6:] == ["--library", lib, "--sources", "local,zxdb,pouet", "--max-size", "200000"],
          "M65_ZXN_LIBRARY_SOURCES / _MAX_SIZE: --sources, --max-size")
    for env, what in (({"M65_ZXN_LIBRARY": lib + "/missing"}, "a missing folder"),
                      ({"M65_ZXN_LIBRARY": "0"}, "M65_ZXN_LIBRARY=0"),
                      ({"M65_ZXN_LIBRARY": ""}, "M65_ZXN_LIBRARY empty")):
        a = started(env)
        check("--library" not in a and a[-2:] == ["--stats", "/run/m65io.stats"], what + ": no --library")
    check(m65zxn.LIBRARY_DIR == "/root/m65/zxnext/library", "default folder /root/m65/zxnext/library")
# server mode: M65_ZXN_ESP_SERVER=0 -> --no-server; `zxn status` shows the listener from the state file
os.environ.pop("M65_ZXN_LIBRARY", None)
os.environ["M65_ZXN_LIBRARY"] = ""
e3 = m65zxn.EspModem(4510, "/run/m65io.stats", log=logs.append, popen=popen)
e3.update(6, 0x82)
check("--no-server" not in procs[-1].args, "default: server mode on (no --no-server)")
with tempfile.TemporaryDirectory() as tmp:
    e3.state_file = os.path.join(tmp, "server")
    check(e3.server_state() == "", "no state file: no esp_server")
    with open(e3.state_file, "w") as fh:
        fh.write("%d 192.168.1.215 80 3 1\n" % e3.proc.pid)
    check(e3.server_state() == " esp_server=192.168.1.215:80 esp_accepted=3 esp_open=1",
          "state file of this modem: esp_server=192.168.1.215:80 esp_accepted=3 esp_open=1")

    class Z:
        lost = 0

        def status(self):
            return {"hz": 50}

    class D2:
        core, core_cap, zxn, esp = 6, 0x82, Z(), e3
    r = m65zxn.zxn_command(D2(), "zxn", "status")
    check(r.endswith("esp=on(pid %d) esp_server=192.168.1.215:80 esp_accepted=3 esp_open=1" % e3.proc.pid),
          "zxn status carries esp_server (%s)" % r)
    with open(e3.state_file, "w") as fh:
        fh.write("%d 192.168.1.215 80 3 1\n" % (e3.proc.pid + 1000))
    check(e3.server_state() == "", "a state file of another process: ignored")
    with open(e3.state_file, "w") as fh:
        fh.write("%d 192.168.1.215 80 3 1\n" % e3.proc.pid)
    e3.update(5, 0x80)
    check(e3.server_state() == "", "modem stopped: no esp_server")
os.environ["M65_ZXN_ESP_SERVER"] = "0"
e4 = m65zxn.EspModem(4510, "/run/m65io.stats", log=logs.append, popen=popen)
e4.update(6, 0x82)
check(procs[-1].args[-1] == "--no-server", "M65_ZXN_ESP_SERVER=0: --no-server")
os.environ.pop("M65_ZXN_ESP_SERVER")
print("ALL PASS (0 failed)" if not fails else "FAILED: %d" % len(fails))
sys.exit(1 if fails else 0)
