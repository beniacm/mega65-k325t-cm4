#!/usr/bin/env python3
"""test_m65d_x16cfg.py -- m65d's `x16` command, status fields and X16 hotkeys (the X16 core's CPU speed / CPU
select options), on the PC.

  python3 rockchip/test_m65d_x16cfg.py [--control NAME]

A fake spidev answers as the X16 core (core id 5, interface version 6) and models the CONFIG logic of
x16-k325t's x16_board.v for five builds: none (t4b: no CONFIG, STATUS 140..142 = 0), c816 (both CPUs, 8 MHz),
turbo64 (both CPUs, 8/16/24/32 MHz), turbo80 (65C02 only, 8..40 MHz); the requested step is echoed in
STATUS 141 as it is, 142 is clamped to the build's maximum; a machine reset (INPUT ctrl b0) clears the step
and the CPU select is taken when it ends.  The real m65input.InputHub gets a fake keyboard (a pipe of
input_event records), so hotkeys take the daemon's own path.
Checks: off the X16 core `x16` is refused and `status` has no x16 fields; build none: "no option", nothing
sent; c816: the CPU changes only at a reset, `cpu 816 reset` / `cpu 02 reset`, no speed option; turbo64:
`speed next` 16, 24, 32, 8, by MHz and step, refusals (40 MHz, step 4), max / min, a reset returns to 8 MHz,
the table probed once; turbo80: max = 40 MHz (after a core change: a fresh table), the 65C816 refused with
nothing sent; a machine held in reset: the probe fails cleanly; `status` gains x16cpu / x16mhz only on
option builds; hotkeys: Ctrl+Alt+T = next step, Ctrl+Alt+Shift+C = the other CPU + reset, Ctrl+Alt+C
without Shift is an X16 key, the hotkey's key never reaches the X16 and the modifiers are released to it
once; on the MEGA65 Ctrl+Alt+T fires nothing.
Controls (each must FAIL): stale (the table survives a core change), table (a fixed 8/16/24 table instead
of the probe), nogate (the X16 hotkeys on every core), noshift (Ctrl+Alt+C is the CPU hotkey), nomute
(modifiers not released / muted), no816check (the 65C816 select sent to a 65C02-only build).
Exit 0 = all PASS."""
import os
import struct
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[1:]
CONTROL = None
if "--control" in argv:
    i = argv.index("--control"); CONTROL = argv[i + 1]; del argv[i:i + 2]
WORK = tempfile.mkdtemp(prefix="m65x16cfg")

BUILDS = {          # options (turbo, c816), MHZ_MAX
    "none": None, "c816": (False, True, 24), "turbo64": (True, True, 32), "turbo80": (True, False, 40)}
frames = []


class Core:
    def __init__(self):
        self.core, self.build = 1, "none"
        self.fresh()

    def fresh(self):                    # FPGA configured: rst16
        self.last = self.sel = self.speed = 0
        self.is816 = False
        self.reset = False
        self.dropped = 0

    def opts(self):
        return BUILDS[self.build]

    def mhz(self):
        o = self.opts()
        if not o:
            return 0
        s = self.speed if o[0] else 0
        req = (8, 16, 24, 32)[s] if s < 4 else 40
        return min(req, o[2])

    def st141(self):
        o = self.opts()
        if not o:
            return 0
        return (0x80 if o[0] else 0) | (0x40 if o[1] else 0) | (0x10 if self.is816 else 0) | (self.speed if o[0] else 0)

    def cfg(self, b):
        if not self.opts():
            self.dropped += 1
            return
        self.last, self.sel, self.speed = b, b >> 4 & 1, b & 7
        if self.reset:
            self.speed = 0

    def input(self, ctrl):
        r = bool(ctrl & 1)
        if r:
            self.speed = 0
        if self.reset and not r and self.opts() and self.opts()[1]:
            self.is816 = bool(self.sel)
        self.reset = r


core = Core()


class FakeSpi:
    max_speed_hz = 0

    def open(self, *a):
        pass

    def xfer2(self, data):
        frames.append((time.time(), list(data)))
        r = [0] * len(data)
        if data[0] == 0x01:
            r[2:4] = [0x4D, 0x65]
            st = [0] * 230
            st[52] = core.core
            if core.core == 5:
                st[60] = 0x08 | (0x10 if core.reset else 0)
                st[61] = 2
                st[64], st[65] = ord("X"), 6
                st[71] = core.dropped
                st[140], st[141], st[142] = (core.last, core.st141(), core.mhz()) if core.opts() else (0, 0, 0)
            for i in range(2, len(r)):
                if i - 2 < len(st):
                    r[i] = st[i - 2]
            r[2:4] = [0x4D, 0x65]
        elif data[0] == 0x30 and core.core == 5:
            core.input(data[1])
        elif data[0] == 0x90 and core.core == 5 and len(data) > 3 and data[3] == 0x0B:
            core.cfg(data[4])
        return r


os.environ["M65_CORES"] = os.path.join(WORK, "cores.conf")
open(os.environ["M65_CORES"], "w").write("")
os.environ["M65_SLOT1"] = "x16"
os.environ["M65_X16_NVRAM"] = os.path.join(WORK, "nvram.bin")
sys.modules["spidev"] = types.SimpleNamespace(SpiDev=FakeSpi)
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import m65input  # noqa: E402
m65input.inotify_dev_input = lambda: None
m65input.InputHub.scan = lambda self: None
import m65x16  # noqa: E402
import m65d as m  # noqa: E402

if CONTROL == "stale":
    m65x16.Config.forget = lambda self: None
elif CONTROL == "table":
    m65x16.Config.probe = lambda self, c: [8, 16, 24]
elif CONTROL == "nogate":
    _sa = m65input.InputHub._sys_action

    def _sa_all(self, code):
        x = m65input.X16_SYSTEM_KEYS.get(code)
        if code not in m65input.SYSTEM_KEYS and x and (not x[1] or self.kbd_keys & m65input.SHIFT_KEYS):
            return x[0]
        return _sa(self, code)
    m65input.InputHub._sys_action = _sa_all
elif CONTROL == "noshift":
    m65input.X16_SYSTEM_KEYS[46] = ("x16 cpu toggle reset", False)
elif CONTROL == "nomute":
    m65input.X16_MUTE_KEYS = set()
elif CONTROL == "no816check":
    _cpu = m65x16.Config.cpu

    def _cpu_any(self, c, a):
        if a and a[0] in ("816", "65c816"):
            self.x16.cfg_put((1 << 4) | c["step"])
            return "ok x16 cpu 65C816 selected"
        return _cpu(self, c, a)
    m65x16.Config.cpu = _cpu_any

fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


stats = os.path.join(WORK, "fake.stats")
open(stats, "w").write("bridge_down=0 spi_hz=25000000\n")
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
issued = []
d.switch_core = lambda target: issued.append(target) or "ok recorded %s" % target
rfd, wfd = os.pipe()
os.set_blocking(rfd, False)
d.inp.devs[rfd] = m65input.Dev(rfd, "/dev/input/fake", {"kbd"}, "fake", None)
d.inp.paths["/dev/input/fake"] = rfd
CTRL, ALT, SHIFT, KT, KC = 29, 56, 42, 20, 46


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


def load(cid, build="none"):
    """another bitstream: the FPGA reconfigured (bridge_down counter up), the core appears"""
    core.core, core.build = cid, build
    core.fresh()
    n = int(open(stats).read().split("bridge_down=")[1].split()[0]) + 1
    open(stats, "w").write("bridge_down=%d spi_hz=25000000\n" % n)
    d.next_core_check = 0
    run(0.7, lambda: d.core == cid and d.x16cfg.steps is None)
    run(0.1)


def cfg_frames(t):
    return [f for tt, f in frames if tt >= t and f[0] == 0x90 and len(f) > 3 and f[3] == 0x0B]


def keys_sent(t):
    """IBM key numbers in KEYS frames since t"""
    out = []
    for tt, f in frames:
        if tt >= t and f[0] == 0x90 and len(f) > 3 and f[3] == m65x16.SUB_KEYS:
            out += f[4:3 + (f[1] << 8 | f[2])]
    return out


def cmd(line):
    r = d.command(line)
    print("     %s -> %s" % (line, r))
    return r


def reset_done():
    run(0.5, lambda: not core.reset and d.reset_until == 0.0)
    run(0.1)


# ---- MEGA65: refused, status unchanged
load(1)
check(d.core == 1, "MEGA65 core runs")
r = cmd("x16 status")
check(r.startswith("err x16: the X16 core is not running"), "MEGA65: x16 status refused politely")
s = cmd("status")
check(s.startswith("ok ") and "x16" not in s, "MEGA65: status has no x16 fields")
check(cmd("x16 speed next").startswith("err x16: the X16 core is not running"), "MEGA65: x16 speed refused")

# ---- X16 without the options (t4b)
load(5, "none")
t = time.time()
check(cmd("x16 status") == "ok x16 options=none (this X16 build has no speed / CPU option)", "none: status = no option")
check(cmd("x16 speed next") == "err x16: this X16 build has no speed / CPU option", "none: speed refused")
check(cmd("x16 cpu 816 reset") == "err x16: this X16 build has no speed / CPU option", "none: cpu refused")
check(not cfg_frames(t) and not core.reset, "none: no CONFIG frame sent, no reset")
check("x16" not in cmd("status"), "none: status has no x16 fields")
check("x16cfg=1" in cmd("caps"), "caps: x16cfg=1")

# ---- c816: both CPUs, 8 MHz
load(5, "c816")
r = cmd("x16 status")
check(r == "ok x16 options=816 cpu=02 next=02 step=0 mhz=8 steps=8 oc=0", "c816: status after configuration")
check(cmd("x16 speed 1") == "err x16 speed: this X16 build has no speed option (8 MHz only)", "c816: no speed option")
r = cmd("x16 cpu 816")
check("takes effect at the next reset" in r and not core.is816 and core.sel == 1, "c816: cpu 816 without reset: selected only")
check("cpu=02 next=816" in cmd("x16 status"), "c816: status shows 65C02 running, 65C816 next")
check(" x16cpu=02 x16mhz=8 " in cmd("status"), "c816: status fields x16cpu=02 x16mhz=8")
r = cmd("x16 cpu 816 reset")
check("machine reset" in r, "c816: cpu 816 reset -> reset")
reset_done()
check(core.is816 and "cpu=816" in cmd("x16 status"), "c816: after the reset the 65C816 runs")
cmd("x16 cpu 02 reset")
reset_done()
check(not core.is816 and "cpu=02 next=02" in cmd("x16 status"), "c816: cpu 02 reset -> the 65C02 runs")

# ---- turbo64: both CPUs, 8/16/24/32
load(5, "turbo64")
check("steps=? " in cmd("x16 status"), "turbo64: steps unknown before the first speed command")
t = time.time()
seq = [cmd("x16 speed next") for _ in range(4)]
check(seq == ["ok x16 speed step %d = %d MHz" % x for x in ((1, 16), (2, 24), (3, 32), (0, 8))],
      "turbo64: speed next 16, 24, 32, 8 (wrap)")
n1 = len(cfg_frames(t))
cmd("x16 speed next")
check(len(cfg_frames(t)) == n1 + 1, "turbo64: the step table probed once (later commands: one CONFIG each)")
check("steps=8,16,24,32 " in cmd("x16 status"), "turbo64: status lists the steps 8,16,24,32")
check(cmd("x16 speed 24") == "ok x16 speed step 2 = 24 MHz" and core.speed == 2, "turbo64: speed 24 (MHz)")
check(cmd("x16 speed 3") == "ok x16 speed step 3 = 32 MHz" and core.mhz() == 32, "turbo64: speed 3 (step)")
check(cmd("x16 speed 40") == "err x16 speed: 40 MHz is not a step of this build (8,16,24,32 MHz)" and core.speed == 3,
      "turbo64: 40 MHz refused, speed unchanged")
check(cmd("x16 speed 4").startswith("err x16 speed: step 4 is not in this build") and core.speed == 3, "turbo64: step 4 refused")
check(cmd("x16 speed min") == "ok x16 speed step 0 = 8 MHz" and cmd("x16 speed max") == "ok x16 speed step 3 = 32 MHz",
      "turbo64: min / max")
check(" x16cpu=02 x16mhz=32 " in cmd("status"), "turbo64: status fields x16mhz=32")
cmd("reset")
reset_done()
check(core.speed == 0 and "step=0 mhz=8" in cmd("x16 status"), "turbo64: a reset returns to 8 MHz")
cmd("x16 speed max")
r = cmd("x16 cpu toggle reset")
check("65C816 selected; machine reset" in r, "turbo64: cpu toggle reset -> 65C816")
reset_done()
check(core.is816 and core.speed == 0 and " x16cpu=816 x16mhz=8 " in cmd("status"), "turbo64: 65C816 at 8 MHz after the reset")
check(cmd("x16 speed 32") == "ok x16 speed step 3 = 32 MHz" and core.is816 and core.sel == 1,
      "turbo64: speed keeps the CPU select")
cmd("x16 cpu 02 reset")
reset_done()

# ---- a machine held in reset: the probe fails cleanly (fresh table after a reload)
load(5, "turbo64")
cmd("hold_reset 1")
run(0.1)
r = cmd("x16 speed next")
check(r.startswith("err x16 speed: the speed steps could not be read"), "held in reset: the probe fails with a clear message")
cmd("hold_reset 0")
run(0.1)
check(cmd("x16 speed next") == "ok x16 speed step 1 = 16 MHz", "released: speed next works")

# ---- turbo80: 65C02 only, to 40 MHz (after turbo64: the table must be the new build's)
load(5, "turbo80")
check(cmd("x16 speed max") == "ok x16 speed step 4 = 40 MHz", "turbo80: max = 40 MHz (fresh table after the core change)")
t = time.time()
r = cmd("x16 cpu 816 reset")
check(r == "err x16 cpu: this X16 build has no 65C816 (65C02 only)" and not cfg_frames(t) and not core.reset,
      "turbo80: 65C816 refused, nothing sent, no reset")
check(cmd("x16 cpu 02").startswith("ok x16 cpu 65C02 selected and running"), "turbo80: cpu 02 ok")
check("options=turbo cpu=02" in cmd("x16 status"), "turbo80: options=turbo")

# ---- hotkeys
load(5, "turbo64")
cmd("x16 speed min")
t = time.time()
ev(CTRL, 1); ev(ALT, 1); ev(KT, 1); run(0.05); ev(KT, 0)
ev(KT, 1); run(0.05); ev(KT, 0); ev(ALT, 0); ev(CTRL, 0); run(0.1)
ks = keys_sent(t)
ct, at, tt = m65x16.ibm_key(CTRL, True), m65x16.ibm_key(ALT, True), m65x16.ibm_key(KT, True)
check(core.speed == 2, "X16: Ctrl+Alt+T twice -> step 2 (%d)" % core.speed)
check(tt not in ks and tt | 0x80 not in ks, "X16: T never reaches the X16 (%s)" % ks)
check(ks == [ct, at, ct | 0x80, at | 0x80], "X16: the X16 sees Ctrl, Alt pressed and released once, at the first fire (%s)" % ks)
t = time.time()
ev(CTRL, 1); ev(ALT, 1); ev(KC, 1); run(0.05); ev(KC, 0); ev(ALT, 0); ev(CTRL, 0); run(0.3)
ks = keys_sent(t)
check(not core.is816 and not core.reset and m65x16.ibm_key(KC, True) in ks, "X16: Ctrl+Alt+C without Shift: an X16 key, no CPU change")
t = time.time()
ev(CTRL, 1); ev(ALT, 1); ev(SHIFT, 1); ev(KC, 1); run(0.05); ev(KC, 0); ev(SHIFT, 0); ev(ALT, 0); ev(CTRL, 0)
reset_done()
ks = keys_sent(t)
check(core.is816, "X16: Ctrl+Alt+Shift+C -> the 65C816 after a reset")
check(m65x16.ibm_key(KC, True) not in ks, "X16: C never reaches the X16 with the CPU hotkey (%s)" % ks)
load(5, "none")
t = time.time()
ev(CTRL, 1); ev(ALT, 1); ev(KT, 1); run(0.05); ev(KT, 0); ev(ALT, 0); ev(CTRL, 0); run(0.1)
check(not cfg_frames(t) and tt not in keys_sent(t), "none: Ctrl+Alt+T sends nothing (no option), T not passed")
load(1)
del issued[:]
t = time.time()
nact = []
_sa = d.system_action
d.system_action = lambda act: nact.append(act) or _sa(act)
ev(CTRL, 1); ev(ALT, 1); ev(KT, 1); run(0.05); ev(KT, 0); ev(ALT, 0); ev(CTRL, 0); run(0.1)
c_, r_ = m.KEYPOS["T"]
check(not nact and any(f[0] == 0x30 and f[4 + c_] & (1 << r_) for tt_, f in frames if tt_ >= t),
      "MEGA65: Ctrl+Alt+T is no hotkey there (T reaches the matrix) (%s)" % nact)
d.system_action = _sa

print("%s (%d failed)%s" % ("ALL PASS" if not fails else "FAILED", len(fails),
                            " control %s" % CONTROL if CONTROL else ""))
sys.exit(1 if fails else 0)
