#!/usr/bin/env python3
"""test_m65d_jtag.py -- m65d with the core registry and JTAG cores, on the PC.

  python3 rockchip/test_m65d_jtag.py [DIR] [--ref REFDIR] [--work WORKDIR]

DIR holds the m65d.py (+ m65input.py, m65x16.py, m65cores.py ...) under test (default: this
directory).  A fake spidev records every SPI frame and answers STATUS with the bridge magic and a
settable core id, or with nothing (an FPGA without configuration); the monitor and the RTC are
stubbed; m65jtag.py is replaced by a fake loader (a script in WORKDIR that prints "progress N" and a
"result" line and exits with the code a control file names, recording its arguments).

1. Flash cores bit for bit: one scenario of `core` commands (show, slot1, mega65, toggle both ways,
   an invalid name, a refused slot-1 core, no bridge) runs against the m65d of REFDIR (default: the
   rockchip/ files of commit 4cb7c91, the last one before JTAG cores, taken with git) and against
   DIR's, without a cores.conf and without a cable; replies, monitor lines and non-INPUT SPI frames
   must be identical.  caps must be identical apart from the two new keys.
2. JTAG cores (DIR's m65d only), each with its failing control: a registry line makes `core next`
   start the loader with exactly "load FILE --expect-core 6"; while it runs not one SPI frame goes
   out, `core` answers core=None loading=next, other commands answer "err busy", `cores` shows the
   progress, a core request (command or hotkey) is queued; afterwards `core` names the JTAG core
   (jtag=next), INPUT frames resume, the queued request leaves the core without IPROG by JPROGRAM
   ("reboot --expect-core 1"); a failed load is reported (last.ok false, recovered); a hanging
   loader is killed after the limit; a missing file, a missing cable and an unknown name are refused
   without starting anything; a JTAG core with a flash core's id (x16old, 5) reloads the flash core
   on `core x16` instead of answering "already".
Exit 0 = all PASS."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
argv = list(sys.argv[1:])


def opt(name):
    if name in argv:
        i = argv.index(name)
        v = os.path.abspath(argv[i + 1])
        del argv[i:i + 2]
        return v
    return None


WORK = opt("--work") or tempfile.mkdtemp(prefix="m65djtag")
REF = opt("--ref")
DIR = os.path.abspath(argv[0]) if argv else HERE
os.makedirs(WORK, exist_ok=True)
REF_COMMIT = "4cb7c91"
REF_FILES = ("m65d.py", "m65input.py", "m65x16.py", "m65x16card.py", "m65kbdmap.py", "x16/x16part.py")

fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


# ---------------------------------------------------------------- the scenario driver (a child process)
DRIVER = r'''
import json, os, sys, time, types
D, WORK, SCEN = sys.argv[1], sys.argv[2], sys.argv[3]
frames = []
bridge = {"core": 1, "up": True}
class FakeSpi:
    max_speed_hz = 0; mode = 0; bits_per_word = 8
    def open(self, *a): pass
    def close(self): pass
    def xfer2(self, data):
        frames.append(list(data))
        r = [0] * len(data)
        if data[0] == 0x01 and bridge["up"]:
            r[2:4] = [0x4D, 0x65]
            if len(r) > 54:
                r[54] = bridge["core"]
        return r
sys.modules["spidev"] = types.SimpleNamespace(SpiDev=FakeSpi)
sys.dont_write_bytecode = True
sys.path.insert(0, D)
import m65input
m65input.inotify_dev_input = lambda: None
m65input.InputHub.scan = lambda self: None
import m65d as m
if hasattr(m, "cable_present"):
    m.cable_present = lambda root=None: False
os.makedirs(os.path.join(WORK, "drm", "card0-HDMI-A-1"), exist_ok=True)
open(os.path.join(WORK, "drm", "card0-HDMI-A-1", "status"), "w").write("disconnected\n")
m.DRM_DIR = os.path.join(WORK, "drm")
stats = os.path.join(WORK, "fake.stats")
open(stats, "w").write("bridge_down=0 spi_hz=25000000\n")
args = types.SimpleNamespace(hz=25000000, ctl_port=0, mon_port=1, stats=stats, amiga_dir=WORK,
                             amiga_menus=WORK, amiga_state=os.path.join(WORK, "a.state"),
                             card=os.path.join(WORK, "none.img"), plug_host="")
d = m.Daemon(args)
mon = []
d.rtc_write = lambda immediate=False: None
d.lx_check = lambda c, r: None
d.lx_step = lambda: 1.0
d.monitor = lambda line, wait=True: mon.append(line)
d.x16_step = lambda now: None
def settle():
    d.next_core_check = 0
    for _ in range(3):
        d.step()
trace = []
def do(cmd):
    n = len(frames); k = len(mon)
    r = d.command(cmd)
    out = [f for f in frames[n:] if f[0] not in (0x01, 0x30)]
    trace.append([cmd, r, mon[k:], out])
settle()
for step in json.loads(SCEN):
    if step[0] == "bridge":
        bridge.update(step[1])
        settle()
        trace.append(["bridge", step[1]])
    elif step[0] == "caps":
        r = d.command("caps")
        # (zxn= / zxncard= and core 6 in cores=: the Next-compatible core's additions, zxnext branch;
        #  x16cfg=: the X16 option builds' `x16` command)
        trace.append(["caps", sorted(w.replace(",6", "") if w.startswith("cores=") else w for w in r.split()
                                     if not w.startswith(("corelist=", "jtag=", "zxn=", "zxncard=", "x16cfg=")))])
    else:
        do(step[1])
        d.core_switching = None
        d.via_mega65 = None
print(json.dumps(trace))
'''

SCENARIO = [["cmd", "core"], ["cmd", "core slot1"], ["bridge", {"core": 5}], ["cmd", "core"],
            ["cmd", "core x16"], ["cmd", "core mega65"], ["cmd", "core toggle"], ["bridge", {"core": 1}],
            ["cmd", "core toggle"], ["cmd", "core mega65"], ["cmd", "core c64"], ["cmd", "core amiga"],
            ["cmd", "core bogus"], ["cmd", "core x16"], ["bridge", {"up": False}], ["cmd", "core"],
            ["cmd", "core mega65"], ["bridge", {"up": True, "core": 1}], ["caps"]]


def run_scenario(d, tag):
    drv = os.path.join(WORK, "driver.py")
    open(drv, "w").write(DRIVER)
    w = os.path.join(WORK, "scen_" + tag)
    os.makedirs(w, exist_ok=True)
    env = dict(os.environ, M65_SLOT1="x16", M65_CORES=os.path.join(w, "no-cores.conf"), M65_HDMI="own")
    r = subprocess.run([sys.executable, "-I", drv, d, w, json.dumps(SCENARIO)], capture_output=True,
                       text=True, env=env, timeout=60)
    if r.returncode != 0:
        print(r.stderr[-2000:])
        return None
    return json.loads(r.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------- 1. flash cores bit for bit
if not REF:
    REF = os.path.join(WORK, "ref_" + REF_COMMIT)
    os.makedirs(os.path.join(REF, "x16"), exist_ok=True)
    for f in REF_FILES:
        try:
            data = subprocess.run(["git", "-C", HERE, "show", "%s:rockchip/%s" % (REF_COMMIT, f)],
                                  capture_output=True, check=True).stdout
            open(os.path.join(REF, f), "wb").write(data)
        except (subprocess.CalledProcessError, OSError):
            pass
ref = run_scenario(REF, "ref")
new = run_scenario(DIR, "new")
check(ref is not None and new is not None, "the scenario ran against both m65d versions")
if ref and new:
    # the one intended change since the reference: the MEGA65's reconfig gets the flash byte address
    # (0x800000) instead of addr >> 8 (0x8000, found wrong on rig B 2026-12-11)
    ref = [[t[0], t[1], ["sffd36c8 00 00 80 00" if l == "sffd36c8 00 80 00 00" else l for l in t[2]]] + t[3:]
           if len(t) > 2 and isinstance(t[2], list) else t for t in ref]
    same = [i for i, (a, b) in enumerate(zip(ref, new)) if a == b]
    for a, b in zip(ref, new):
        if a != b:
            print("   ref: %s\n   new: %s" % (a, b))
    check(len(ref) == len(new) and len(same) == len(ref),
          "flash cores without cores.conf / cable: %d of %d steps identical (replies, monitor lines, IPROG "
          "frames, caps apart from corelist= / jtag= / zxn= / zxncard= / x16cfg= / core 6)" % (len(same), len(ref)))
    check(any(t[0] == "core mega65" and t[3] == [[0x60, 0, 0, 0, 0, 0xA5]] for t in new)
          and any(t[0] == "core slot1" and t[2] == ["sffd36c8 00 00 80 00", "sffd36cf 42"] for t in new),
          "control: the scenario really switches (IPROG frame to 0, MEGA65 reconfig to byte address 0x800000)")

# ---------------------------------------------------------------- 2. JTAG cores, in this process
frames = []
bridge = {"core": 1, "up": True}


class FakeSpi:
    max_speed_hz = 0
    mode = 0
    bits_per_word = 8

    def open(self, *a):
        pass

    def xfer2(self, data):
        frames.append((time.time(), list(data)))
        r = [0] * len(data)
        if data[0] == 0x01 and bridge["up"]:
            r[2:4] = [0x4D, 0x65]
            if len(r) > 54:
                r[54] = bridge["core"]
        return r


sys.modules["spidev"] = types.SimpleNamespace(SpiDev=FakeSpi)
sys.dont_write_bytecode = True
sys.path.insert(0, DIR)
import m65input  # noqa: E402
m65input.inotify_dev_input = lambda: None
m65input.InputHub.scan = lambda self: None
import m65d as m  # noqa: E402

FAKE = os.path.join(WORK, "fake_m65jtag.py")
CTL = os.path.join(WORK, "fake.ctl")
ARGV = os.path.join(WORK, "fake.argv")
open(FAKE, "w").write('''import json, sys, time
c = json.load(open(%r))
open(%r, "a").write(json.dumps(sys.argv[1:]) + "\\n")
print("m65jtag: fake loader", flush=True)
for p in range(0, 101, 20):
    print("progress %%d" %% p, flush=True)
    time.sleep(c["secs"] / 6)
print(c["result"], flush=True)
sys.exit(c["rc"])
''' % (CTL, ARGV))
m.JTAG_SCRIPT = FAKE
cable = {"on": True}
m.cable_present = lambda root=None: cable["on"]
NEXTBIT = os.path.join(WORK, "next.bit")
open(NEXTBIT, "wb").write(b"\0" * 1000000)         # ~3.5 s at the default rate estimate
X16OLD = os.path.join(WORK, "x16old.bit")
open(X16OLD, "wb").write(b"\0" * 1000)
CONF = os.path.join(WORK, "cores.conf")
open(CONF, "w").write("next 6 jtag:%s Next-compatible core\nx16old 5 jtag:%s\nghost 7 jtag:%s/missing.bit\n"
                      % (NEXTBIT, X16OLD, WORK))
os.environ.update(M65_SLOT1="x16", M65_CORES=CONF, M65_HDMI="own")
os.makedirs(os.path.join(WORK, "drm", "card0-HDMI-A-1"), exist_ok=True)
open(os.path.join(WORK, "drm", "card0-HDMI-A-1", "status"), "w").write("disconnected\n")
m.DRM_DIR = os.path.join(WORK, "drm")
stats = os.path.join(WORK, "fake.stats")
open(stats, "w").write("bridge_down=0 spi_hz=25000000\n")
args = types.SimpleNamespace(hz=25000000, ctl_port=0, mon_port=1, stats=stats, amiga_dir=WORK,
                             amiga_menus=WORK, amiga_state=os.path.join(WORK, "a.state"),
                             card=os.path.join(WORK, "none.img"), plug_host="")
d = m.Daemon(args)
mon = []
d.rtc_write = lambda immediate=False: None
d.lx_check = lambda c, r: None
d.lx_step = lambda: 1.0
d.monitor = lambda line, wait=True: mon.append(line)
d.x16_step = lambda now: None
ends = []                                  # len(frames) when each load had ended (before any new frame)
_jstep = d.jtag_step


def jtag_step(now):
    _jstep(now)
    if d.jtag is None or d.jtag["t0"] > now - 0.001 and len(ends) < 99:
        ends.append((len(frames), time.time()))


d.jtag_step = jtag_step
marks = []                                 # len(frames) at each switch_core call
_sw = d.switch_core


def switch_core(target):
    marks.append(len(frames))
    return _sw(target)


d.switch_core = switch_core


def fake(rc=0, secs=1.2, result="result ok seconds=1.2 data_seconds=1.1 done=1 core=6"):
    json.dump({"rc": rc, "secs": secs, "result": result}, open(CTL, "w"))
    if os.path.exists(ARGV):
        os.remove(ARGV)


def run(sec, until=None):
    t0 = time.time()
    while time.time() - t0 < sec:
        d.step()
        if until and until():
            return True
    return False


def argvs():
    try:
        return [json.loads(l) for l in open(ARGV)]
    except OSError:
        return []


def cores():
    r = d.command("cores")
    return json.loads(r[3:]) if r.startswith("ok ") else {}


run(0.3)
check(d.core == 1, "the MEGA65 runs at the start")
cj = cores()
check([c["name"] for c in cj.get("cores", [])] == ["mega65", "x16", "next", "x16old", "ghost"]
      and cj["cores"][2]["title"] == "Next-compatible core" and cj["cable"] is True,
      "cores: the flash cores, then the registry's JTAG cores, titles, cable")
caps = d.command("caps")
check("corelist=1" in caps and "jtag=cable" in caps, "caps: corelist=1 jtag=cable")
cable["on"] = "openfpgaloader"
cj2 = cores()
cable["on"] = None
cj3 = cores()
cable["on"] = True
check(cj2.get("backend") == "openfpgaloader" and cj2.get("cable") is True and cj3.get("backend") is None
      and cj3.get("cable") is False, "cores: the back end m65jtag would use (openfpgaloader), none without a cable")

# refusals that start nothing
fake()
r1 = d.command("core ghost")
cable["on"] = False
r2 = d.command("core next")
cable["on"] = True
r3 = d.command("core nosuch")
check(r1.startswith("err core ghost") and "missing" in r1 and r2.startswith("err") and "cable" in r2
      and r3.startswith("err core") and "|next|x16old|ghost" in r3 and argvs() == [] and d.jtag is None,
      "refused without a loader: missing file, no cable, unknown name (%s | %s | %s)" % (r1, r2, r3))

# a load
fake(secs=1.5)
n0 = len(frames)
r = d.command("core next")
check(r.startswith("ok loading next over JTAG"), "core next: %s" % r)
check(d.command("core") == "ok core=None slot1=x16 loading=next", "core during the load: core=None loading=next")
busy = [d.command(c) for c in ("status", "type hello", "reset", "sd", "view toggle", "x16state")]
check(all(b.startswith("err busy: JTAG load of next") for b in busy), "other commands answer busy: %s" % busy[0])
check(d.command("inputs").startswith("ok") and d.command("caps").startswith("ok caps"),
      "inputs and caps still answer during the load")
run(0.6)
cj = cores()
check(cj.get("loading", {}).get("name") == "next" and cj["loading"]["progress"] > 0 and cj["running"] is None,
      "cores during the load: loading next, progress %s" % cj.get("loading", {}).get("progress"))
marks.clear()
q = d.command("core mega65")
check(q.startswith("ok queued mega65"), "a core request during the load is queued: %s" % q)
bridge.update(core=6)
ends.clear()
run(3.0, lambda: d.jtag is None or d.jtag["kind"] == "reboot")
# (the queued request, applied as the load ends, reads the core id: the first frame after the load)
check(len(marks) >= 2 and marks[1] == n0, "not one SPI frame from the start to the end of the load (%d)"
      % ((marks[1] if len(marks) > 1 else len(frames)) - n0))
check(argvs()[:1] == [["load", NEXTBIT, "--expect-core", "6"]],
      "the loader got exactly: load FILE --expect-core 6 (%s)" % argvs()[:1])
# the queued `core mega65` from core 6 (no IPROG in its bridge): JPROGRAM, started as the load ended
check(d.jtag is not None and d.jtag["kind"] == "reboot", "the queued request: JPROGRAM (reboot) from core 6")
bridge.update(core=1)
run(4.0, lambda: d.jtag is None)
check(argvs()[-1:] == [["reboot", "--expect-core", "1"]], "the loader got: reboot --expect-core 1 (%s)" % argvs()[-1:])
run(0.5)
check(d.core == 1 and d.command("core") == "ok core=mega65 slot1=x16", "the MEGA65 again; `core` as before")

# a load that ends; the core is reported as the JTAG core; INPUT resumes
fake(secs=0.6)
d.command("core next")
bridge.update(core=6)
ends.clear()
run(3.0, lambda: d.jtag is None)
t1 = ends[0][1] if ends else time.time()
run(0.6)
check(d.command("core") == "ok core=next slot1=x16 jtag=next", "after the load: %s" % d.command("core"))
check(any(f[0] == 0x30 for t, f in frames if t >= t1), "INPUT frames go out again after the load")
check(cores()["last"]["ok"] is True and cores()["last"]["name"] == "next", "cores: last load ok")

# hotkey during a load: queued, not lost
fake(secs=1.0)
d.command("core x16old")
d.inp.actions.append("core slot1")
d.inp.actions.append("view toggle")
run(0.3)
check(getattr(d, "core_queued", None) == "slot1", "a hotkey core request during the load is queued (view is not)")
d.core_queued = None                       # (dropped here: the next checks want x16old running)
bridge.update(core=5)
run(3.0, lambda: d.jtag is None)
d.core_queued = None
d.via_mega65 = None
d.core_switching = None
run(0.4)
check(d.command("core") == "ok core=x16 slot1=x16 jtag=x16old", "a JTAG core sharing id 5: %s" % d.command("core"))
mon.clear()
n1 = len(frames)
r = d.command("core x16")
check(r.startswith("ok switching to x16") and "already" not in r,
      "core x16 while the JTAG build x16old runs: the flash X16 is loaded (%s)" % r)
check(any(f[0] == 0x60 for t, f in frames[n1:]), "... through the bridge's IPROG (id 5 has it)")
d.via_mega65 = None
d.core_switching = None
bridge.update(core=5)
run(0.4)
check(d.command("core") == "ok core=x16 slot1=x16", "control: after a flash switch no jtag= any more")

# a failed load with recovery
fake(rc=5, secs=0.6, result="result fail why=not_configured seconds=0.6 done=0 recovered=1")
d.command("core next")
bridge.update(core=1)
run(3.0, lambda: d.jtag is None)
run(0.4)
last = cores()["last"]
check(last["ok"] is False and last["rc"] == 5 and last["recovered"] is True and last["why"] == "not_configured",
      "a failed load: last ok false, exit 5, recovered (%s)" % last)
check(d.command("core") == "ok core=mega65 slot1=x16", "control: no jtag= after a failed load")

# a hanging loader
m.JTAG_TIMEOUT_MIN = 1.0
fake(secs=30.0)
d.jtag_rate = 10 ** 9                      # estimate ~1.5 s -> limit max(1, 4.5) s
d.command("core next")
t0 = time.time()
run(8.0, lambda: d.jtag is None)
check(d.jtag is None and time.time() - t0 < 7.0 and cores()["last"]["why"] == "timeout",
      "a loader that does not end is stopped after the limit (%.1f s)" % (time.time() - t0))

# JPROGRAM for an unconfigured FPGA (bridge down) on `core mega65`; without a cable the old error
bridge.update(up=False)
d.next_core_check = 0
run(0.3)
cable["on"] = False
r = d.command("core mega65")
check(r == "err no bridge answer", "no bridge, no cable: the old reply (%s)" % r)
cable["on"] = True
fake(secs=0.3, result="result ok seconds=0.4 done=1 core=1")
r = d.command("core mega65")
check(r.startswith("ok loading mega65 over JTAG") and d.jtag["kind"] == "reboot",
      "no bridge, cable present: JPROGRAM (%s)" % r)
bridge.update(up=True, core=1)
run(3.0, lambda: d.jtag is None)

print("%d FAIL" % len(fails) if fails else "all PASS")
sys.exit(1 if fails else 0)
