#!/usr/bin/env python3
"""test_m65d_hotkeys.py -- m65d's Ctrl+Alt core hotkeys at the module's USB keyboard, on the PC.

  python3 rockchip/test_m65d_hotkeys.py [--work DIR] [--control nof3|order|allmain]

A fake spidev answers STATUS as a bridge with a settable core id (as test_m65zxn.py); the real
m65input.InputHub gets a fake keyboard (a pipe fed with input_event records), so the keys take the
daemon's own path; m65d's switch_core is recorded (the command a hotkey issues).  A sample cores.conf
has the JTAG cores next (@main), nextsd (@main), nextplain (@list) and m65test (no marker).
Checks: Ctrl+Alt+F3 = core next, F4 = core nextsd, F5..F8 = nothing (and the F-key does not reach the
core); F1 / F2 / F12 = core mega65 / slot1 / toggle as before; the same on the MEGA65 (1), X16 (5) and
Next (6) cores, the F-key never in the MEGA65 matrix / the X16's key numbers / the Next's PS/2 bytes;
a cores.conf without @main JTAG cores: F3 does nothing; during a JTAG load F3 is queued as
`core next` is.
Controls (each must FAIL): nof3 = F3..F8 are not hotkeys; order = the @main cores in reverse order;
allmain = every JTAG core counts (the marker ignored).  Exit 0 = all PASS."""
import os
import struct
import subprocess
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[1:]
WORK, CONTROL = None, None
if "--work" in argv:
    i = argv.index("--work"); WORK = os.path.abspath(argv[i + 1]); del argv[i:i + 2]
if "--control" in argv:
    i = argv.index("--control"); CONTROL = argv[i + 1]; del argv[i:i + 2]
WORK = WORK or tempfile.mkdtemp(prefix="m65hotkeys")
os.makedirs(WORK, exist_ok=True)

frames = []
bridge = {"core": 1}


class FakeSpi:
    max_speed_hz = 0

    def open(self, *a):
        pass

    def xfer2(self, data):
        frames.append((time.time(), list(data)))
        r = [0] * len(data)
        if data[0] == 0x01:
            r[2:4] = [0x4D, 0x65]
            if len(r) > 2 + 65:
                r[2 + 52] = bridge["core"]
                r[2 + 61] = 2
                r[2 + 64] = ord("N") if bridge["core"] == 6 else ord("X") if bridge["core"] == 5 else 0
                r[2 + 65] = 1 if bridge["core"] == 6 else 6 if bridge["core"] == 5 else 0
            elif len(r) > 2 + 52:
                r[2 + 52] = bridge["core"]
        return r


CONF = os.path.join(WORK, "cores.conf")
open(CONF, "w").write("next 6 jtag:/x/next.bit @main Next\nnextsd 6 jtag:/x/nextsd.bit @main\n"
                      "nextplain 6 jtag:/x/np.bit @list\nm65test 1 jtag:/x/t.bit\n")
os.environ["M65_CORES"] = CONF
os.environ["M65_SLOT1"] = "x16"
sys.modules["spidev"] = types.SimpleNamespace(SpiDev=FakeSpi)
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import m65input  # noqa: E402
m65input.inotify_dev_input = lambda: None
m65input.InputHub.scan = lambda self: None
import m65cores  # noqa: E402
import m65x16  # noqa: E402
import zxnkeys  # noqa: E402
import m65d as m  # noqa: E402

if CONTROL == "nof3":
    for c in range(61, 67):
        m65input.SYSTEM_KEYS.pop(c, None)
elif CONTROL == "order":
    _mj = m65cores.Registry.main_jtag
    m65cores.Registry.main_jtag = lambda self: list(reversed(_mj(self)))
elif CONTROL == "allmain":
    m65cores.Registry.main_jtag = lambda self: self.jtag_cores()

fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


stats = os.path.join(WORK, "fake.stats")
open(stats, "w").write("bridge_down=0 spi_hz=25000000\n")
m.subprocess = types.SimpleNamespace(run=lambda *a, **k: None, Popen=subprocess.Popen, PIPE=subprocess.PIPE,
                                     TimeoutExpired=subprocess.TimeoutExpired,
                                     SubprocessError=subprocess.SubprocessError)
args = types.SimpleNamespace(hz=25000000, ctl_port=0, mon_port=1, stats=stats, amiga_dir=WORK,
                             amiga_menus=WORK, amiga_state=os.path.join(WORK, "a.state"),
                             card=os.path.join(WORK, "none.img"), plug_host="")
d = m.Daemon(args)
d.rtc_write = lambda immediate=False: None
d.lx_check = lambda c, r: None
d.lx_step = lambda: 1.0
d.via_mega65_step = lambda c, now: None
d.monitor = lambda line, wait=True: None
d.x16_step = lambda now: None
d.esp = None
real_switch = d.switch_core
issued = []
d.switch_core = lambda target: issued.append(target) or "ok recorded %s" % target
rfd, wfd = os.pipe()
os.set_blocking(rfd, False)
d.inp.devs[rfd] = m65input.Dev(rfd, "/dev/input/fake", {"kbd"}, "fake", None)
d.inp.paths["/dev/input/fake"] = rfd
CTRL, ALT = 29, 56
F = {1: 59, 2: 60, 3: 61, 4: 62, 5: 63, 6: 64, 7: 65, 8: 66, 12: 88}


def run(sec, until=None):
    t0 = time.time()
    while time.time() - t0 < sec:
        d.step()
        if until and until():
            return True
    return False


def ev(code, val):
    t = time.monotonic()
    rec = struct.pack(m65input.EVENT_FMT, int(t), int((t % 1) * 1e6), m65input.EV_KEY, code, val)
    rec += struct.pack(m65input.EVENT_FMT, int(t), int((t % 1) * 1e6), m65input.EV_SYN, 0, 0)
    os.write(wfd, rec)
    run(0.05)


def hotkey(n):
    """Ctrl+Alt+Fn; returns (the switch_core targets it issued, the frames sent meanwhile)"""
    del issued[:]
    t = time.time()
    ev(CTRL, 1); ev(ALT, 1); ev(F[n], 1); run(0.1); ev(F[n], 0); ev(ALT, 0); ev(CTRL, 0)
    run(0.1)
    return list(issued), [f for tt, f in frames if tt >= t]


def new_core(core):
    bridge["core"] = core
    d.next_core_check = 0
    run(0.6, lambda: d.core == core)


def matrix_has(fs, name):
    c, r = m.KEYPOS[name]
    return any(f[0] == 0x30 and f[4 + c] & (1 << r) for f in fs)


def ps2(fs):
    return b"".join(bytes(f[4:3 + (f[1] << 8 | f[2])]) for f in fs if f[0] == 0x90 and f[3] == 0x02)


for core, fam in ((1, "MEGA65"), (5, "X16"), (6, "Next")):
    new_core(core)
    check(d.core == core, "%s core (%d) runs" % (fam, core))
    got, fs = hotkey(3)
    if core == 1:
        leak = matrix_has(fs, "F3")
    elif core == 5:
        leak = any(f[0] == 0x90 and f[3] == m65x16.SUB_KEYS and m65x16.ibm_key(61, True) in f[4:] for f in fs)
    else:
        leak = zxnkeys.key_bytes(61, True) in ps2(fs)
    check(got == ["next"] and not leak, "%s: Ctrl+Alt+F3 -> core next, F3 not passed to the core (%s, leak %s)"
          % (fam, got, leak))
    got, _ = hotkey(4)
    check(got == ["nextsd"], "%s: Ctrl+Alt+F4 -> core nextsd (%s)" % (fam, got))
    for n in (5, 6, 7, 8):
        got, fs = hotkey(n)
        if core == 1:
            leak = matrix_has(fs, "F5") if n == 5 else matrix_has(fs, "F7") if n == 7 else False
        elif core == 6:
            leak = zxnkeys.key_bytes(F[n], True) in ps2(fs)
        else:
            leak = any(f[0] == 0x90 and f[3] == m65x16.SUB_KEYS and m65x16.ibm_key(F[n], True) in f[4:] for f in fs)
        check(got == [] and not leak, "%s: Ctrl+Alt+F%d (no @main JTAG core for it) -> nothing, not passed (%s, leak %s)"
              % (fam, n, got, leak))
    for n, want in ((1, "mega65"), (2, "slot1"), (12, "toggle")):
        got, _ = hotkey(n)
        check(got == [want], "%s: Ctrl+Alt+F%d -> core %s, unchanged (%s)" % (fam, n, want, got))

# a plain F3 (no Ctrl+Alt) still reaches the Next as its 50/60 Hz key
del issued[:]
t = time.time(); ev(F[3], 1); ev(F[3], 0); run(0.1)
check(not issued and zxnkeys.key_bytes(61, True) in ps2([f for tt, f in frames if tt >= t]),
      "Next: F3 alone still goes to the core (its 50/60 Hz key), no core switch")

# during a JTAG load: F3 is queued as `core next` is (the real switch_core)
d.switch_core = real_switch
d.jtag = {"kind": "load", "name": "nextsd"}
d.core_queued = None
d.system_action("jtagmain 1")
check(getattr(d, "core_queued", None) == "next", "during a JTAG load: Ctrl+Alt+F3 queued as core next (%s)"
      % getattr(d, "core_queued", None))
d.system_action("jtagmain 3")
check(d.core_queued == "next", "during a JTAG load: Ctrl+Alt+F5 (no core) changes nothing")
d.jtag = None
d.core_queued = None

# no @main JTAG core in cores.conf: F3 does nothing
open(CONF, "w").write("next 6 jtag:/x/next.bit @list\nm65test 1 jtag:/x/t.bit\n")
os.utime(CONF, (time.time() + 5, time.time() + 5))
d.switch_core = lambda target: issued.append(target) or "ok"
got, _ = hotkey(3)
check(got == [], "no @main JTAG core: Ctrl+Alt+F3 -> nothing (%s)" % got)

print("%s (%d failed)%s" % ("ALL PASS" if not fails else "FAILED", len(fails),
                            " control %s" % CONTROL if CONTROL else ""))
sys.exit(1 if fails else 0)
