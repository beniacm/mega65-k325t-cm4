#!/usr/bin/env python3
"""test_m65zxn.py -- m65d with the Next-compatible core (core id 6), on the PC.

  python3 rockchip/test_m65zxn.py [--work DIR] [--control nokeys|mousesign|no6|nohold|nosame|norate|
                                   nowheel|wheelsign|nodrop]

A fake spidev records every SPI frame and answers STATUS as a bridge with a settable core id (52), the
Next's magic 'N' (64) and two free mailbox slots (61); the real m65input.InputHub (device scan off)
gets a fake keyboard (a pipe fed with input_event records), so keys take the daemon's own path.
Checks on core 6: a USB key -> CORE_PUT KEYS with its PS/2 set-2 make / break (A = 1C / F0 1C, an
E0 key, Page Up as a key and never as the MEGA65's RESTORE bit), `type` (capitals with CAPS SHIFT),
`key ENTER`, `zxn nmi` (F9 tap), `mouse 5 3` (one MOUSE group, up > 0), `zxn status`, caps;
unchanged on core 1 (no CORE_PUT; the key in the INPUT matrix) and core 5 (the X16's IBM key numbers).
Mouse on core 6 (the viewer's `mouse dx dy b wheel` and a USB mouse): signs, buttons, the wheel (PS/2
sense: dz = -wheel), a fast move arrives in full but never more than 100 counts per axis within 20 ms
(the core's 8-bit Kempston counters), USB movement beyond the backlog is dropped, no input = no frame,
`zxn mouse` sums; core 5: `mouse` with a wheel argument still gives the same PS/2 packets; core 1: the
1351 path unchanged.
Controls (each must FAIL): nokeys = the key translation returns nothing; mousesign = the mouse's
y sign flipped; no6 = m65input does not know core 6; nohold = typed keys released at once; nosame = no
extra gap before a repeated key; norate = no rate limit on core 6; nowheel = m65d drops the wheel argument;
wheelsign = the wheel's sign flipped; nodrop = no USB backlog limit.  Exit 0 = all PASS."""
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
WORK = WORK or tempfile.mkdtemp(prefix="m65zxn")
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
                if len(r) > 2 + 84:
                    r[2 + 84] = 0x02
            elif len(r) > 2 + 52:
                r[2 + 52] = bridge["core"]
        return r


sys.modules["spidev"] = types.SimpleNamespace(SpiDev=FakeSpi)
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import m65input  # noqa: E402
m65input.inotify_dev_input = lambda: None
m65input.InputHub.scan = lambda self: None
import zxnkeys  # noqa: E402
import m65x16  # noqa: E402
import m65d as m  # noqa: E402

if CONTROL == "nokeys":
    m65input.zxnkeys.key_bytes = lambda c, d: b""
elif CONTROL == "mousesign":
    _mg = zxnkeys.mouse_groups
    m65input.zxnkeys.mouse_groups = lambda x, y, w, b: _mg(x, -y, w, b)
elif CONTROL == "nohold":
    import m65zxn
    m65zxn.Next.queue_strokes.__defaults__ = (0.0, 0.06, 0.16)
elif CONTROL == "nosame":
    import m65zxn
    m65zxn.Next.queue_strokes.__defaults__ = (0.06, 0.06, 0.06)
elif CONTROL == "no6":
    m65input.zxnkeys.ZXN_CORE_ID = 99
elif CONTROL == "norate":
    m65input.ZXN_MOUSE_RATE = m65input.ZXN_MOUSE_BURST = 1e9
elif CONTROL == "nowheel":
    _mm = m65input.InputHub.move_mouse
    m65input.InputHub.move_mouse = lambda self, dx, dy, wheel=0: _mm(self, dx, dy)
elif CONTROL == "wheelsign":
    _mg = zxnkeys.mouse_groups
    m65input.zxnkeys.mouse_groups = lambda x, y, w, b: _mg(x, y, -w, b)
elif CONTROL == "nodrop":
    m65input.ZXN_MOUSE_BACKLOG = 1e9

fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


stats = os.path.join(WORK, "fake.stats")
open(stats, "w").write("bridge_down=0 spi_hz=25000000\n")
os.environ["M65_SLOT1"] = "x16"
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
d.x16_step = lambda now: None                      # no ROM loading for the fake X16
rfd, wfd = os.pipe()
os.set_blocking(rfd, False)
d.inp.devs[rfd] = m65input.Dev(rfd, "/dev/input/fake", {"kbd"}, "fake", None)
d.inp.paths["/dev/input/fake"] = rfd
mrfd, mwfd = os.pipe()                              # a fake USB mouse
os.set_blocking(mrfd, False)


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
    run(0.1)


def rel(code, val):
    """one USB mouse report (EV_REL + SYN) from the fake mouse"""
    t = time.monotonic()
    rec = struct.pack(m65input.EVENT_FMT, int(t), int((t % 1) * 1e6), m65input.EV_REL, code, val)
    rec += struct.pack(m65input.EVENT_FMT, int(t), int((t % 1) * 1e6), m65input.EV_SYN, 0, 0)
    os.write(mwfd, rec)


def s8(v):
    return v - 256 if v > 127 else v


def groups(since):
    """MOUSE groups since a time: [(time, buttons, dx, dy (up > 0), dz (4-bit signed))]"""
    out = []
    for t, f in frames:
        if t >= since and f[0] == 0x90 and f[3] == 0x03:
            p = bytes(f[4:3 + (f[1] << 8 | f[2])])
            for i in range(0, len(p) - 3, 4):
                out.append((t, p[i], s8(p[i + 1]), s8(p[i + 2]), p[i + 3] - 16 if p[i + 3] > 7 else p[i + 3]))
    return out


def window_peak(gs, win=0.02):
    """largest |sum| of one axis over the groups sent within `win` seconds"""
    peak = 0
    for i, g in enumerate(gs):
        sx = sum(h[2] for h in gs[i:] if h[0] - g[0] < win)
        sy = sum(h[3] for h in gs[i:] if h[0] - g[0] < win)
        peak = max(peak, abs(sx), abs(sy))
    return peak


def puts(since, sub=None):
    """CORE_PUT payloads since a time (optionally only one sub-command)"""
    out = []
    for t, f in frames:
        if t >= since and f[0] == 0x90:
            p = bytes(f[3:3 + (f[1] << 8 | f[2])])
            if sub is None or p[:1] == bytes([sub]):
                out.append(p)
    return out


def keybytes(since):
    return b"".join(p[1:] for p in puts(since, 0x02))


def new_core(core):
    bridge["core"] = core
    d.next_core_check = 0
    run(0.6, lambda: d.core == core)


KEY_A, KEY_PAGEUP, KEY_RIGHTCTRL = 30, 104, 97
# ---- core 6
new_core(6)
check(d.core == 6, "core 6 seen")
t = time.time(); ev(KEY_A, 1); ev(KEY_A, 0); run(0.1)
check(keybytes(t) == bytes([0x1C, 0xF0, 0x1C]), "USB key A -> KEYS 1C, F0 1C (got %s)" % keybytes(t).hex())
t = time.time(); ev(KEY_RIGHTCTRL, 1); ev(KEY_RIGHTCTRL, 0); run(0.1)
check(keybytes(t) == bytes([0xE0, 0x14, 0xE0, 0xF0, 0x14]), "USB Right Ctrl -> E0 14, E0 F0 14 (got %s)"
      % keybytes(t).hex())
t = time.time(); ev(KEY_PAGEUP, 1); run(0.1)
restore = any(f[1] & 2 for tt, f in frames if tt >= t and f[0] == 0x30)
ev(KEY_PAGEUP, 0); run(0.1)
check(keybytes(t) == bytes([0xE0, 0x7D, 0xE0, 0xF0, 0x7D]) and not restore,
      "Page Up -> E0 7D / E0 F0 7D, INPUT ctrl b1 (NMI button) never set (got %s, ctrl b1 %s)"
      % (keybytes(t).hex(), restore))
t = time.time(); r = d.command("type Ab\\n"); run(0.8)
kp = [(tt, bytes(f[4:4 + (f[1] << 8 | f[2]) - 1])) for tt, f in frames if tt >= t and f[0] == 0x90 and f[3] == 0x02]
check(r.startswith("ok 3 keys") and b"".join(p for _, p in kp) == bytes([0x12, 0x1C, 0xF0, 0x1C, 0xF0, 0x12, 0x32,
                                                                         0xF0, 0x32, 0x5A, 0xF0, 0x5A]),
      "type Ab\\n -> CAPS SHIFT + A, B, ENTER (%s; %s)" % (r, keybytes(t).hex()))
held = [kp[i + 1][0] - kp[i][0] for i in range(0, len(kp) - 1, 2)]
check(len(kp) == 6 and min(held) >= 0.04, "type: each key in its own down / up frames, held >= 40 ms (%s)"
      % ["%.3f" % h for h in held])
t = time.time(); r = d.command("type ll"); run(0.8)
kp = [tt for tt, f in frames if tt >= t and f[0] == 0x90 and f[3] == 0x02]
check(len(kp) == 4 and kp[2] - kp[1] >= 0.14, "type ll: the second l pressed >= 140 ms after the first is released (%s)"
      % ["%.3f" % (b - a) for a, b in zip(kp, kp[1:])])
d.jtag_loaded = ("zx", 6)
d.switch_core = lambda name: "ok loading %s over JTAG" % name
check(d.command("zxn hard_reset") == "ok zxn hard_reset: ok loading zx over JTAG", "zxn hard_reset reloads the JTAG core")
d.jtag_loaded = None
check(d.command("zxn hard_reset").startswith("err"), "zxn hard_reset without a JTAG core: refused")
t = time.time(); r = d.command("key ENTER"); run(0.3)
check(r == "ok" and keybytes(t) == bytes([0x5A, 0xF0, 0x5A]), "key ENTER -> 5A, F0 5A")
t = time.time(); r = d.command("zxn nmi"); run(0.3)
check(r == "ok zxn nmi" and keybytes(t) == bytes([0x01, 0xF0, 0x01]), "zxn nmi -> F9 tap (01, F0 01)")
t = time.time(); r = d.command("mouse 5 3"); run(0.3)
mp = puts(t, 0x03)
check(r.startswith("ok") and mp and mp[0][1:5] == bytes([0, 5, 3, 0]),
      "mouse 5 3 -> MOUSE group buttons 0, dx 5, dy 3 (up > 0) (got %s)" % [p.hex() for p in mp])
# ---- mouse on core 6 (the viewer: m65d `mouse dx dy b wheel`, dy > 0 = up, wheel > 0 = away)
d.command("zxn mouse reset")
t = time.time(); run(0.3)
check(not groups(t), "M0 control: no input -> no MOUSE frame")
t = time.time(); r = d.command("mouse 30 -20 1 2"); run(0.3)
g = groups(t)
check(r.startswith("ok") and sum(x[2] for x in g) == 30 and sum(x[3] for x in g) == -20 and g and g[0][1] == 1
      and sum(x[4] for x in g) == -2,
      "M1 mouse 30 -20 1 2 -> dx +30, dy -20 (down), left button, wheel 2 away = dz -2 (got %s)" % g)
t = time.time(); d.command("mouse 0 0 2"); run(0.2); d.command("mouse 0 0 0"); run(0.2)
g = groups(t)
check([x[1] for x in g] == [2, 0], "M2 right button down / up as two groups (got %s)" % g)
t = time.time(); d.command("mouse 0 0 0 -3"); run(0.2)
g = groups(t)
check(sum(x[4] for x in g) == 3 and not any(x[2] or x[3] for x in g), "M3 wheel 3 toward the user -> dz +3 (got %s)" % g)
for what, cmd, ax, total in (("right", "mouse 1000 0", 2, 1000), ("left", "mouse -1000 0", 2, -1000),
                             ("up", "mouse 0 1000", 3, 1000), ("down", "mouse 0 -1000", 3, -1000)):
    t = time.time(); d.command(cmd); run(0.8)
    g = groups(t)
    got = sum(x[ax] for x in g)
    check(got == total and window_peak(g) <= 110,
          "M4 fast %s %d: all of it arrives (%d), <= 100 (+ timing) per 20 ms (peak %d, %d groups over %.2f s)"
          % (what, total, got, window_peak(g), len(g), (g[-1][0] - g[0][0]) if g else 0))
r = d.command("zxn mouse")
pk = int(r.split("peak=")[1].split()[0]) if "peak=" in r else -1
check(r.startswith("ok zxn mouse x=30 y=-20 z=1 b=0") and 0 < pk <= 100 and
      " frames=%d" % len([1 for _, f in frames if f[0] == 0x90 and f[3] == 0x03]) in r,
      "M5 zxn mouse: the sums sent (z: -2 + 3) and the daemon's own 20 ms peak <= 100 (%s)" % r)
d.inp.devs[mrfd] = m65input.Dev(mrfd, "/dev/input/fakemouse", {"mouse"}, "fakemouse", None)
d.inp.paths["/dev/input/fakemouse"] = mrfd
t = time.time(); rel(m65input.REL_X, 40); rel(m65input.REL_Y, 25); run(0.2)
g = groups(t)
check(sum(x[2] for x in g) == 40 and sum(x[3] for x in g) == -25, "M6 USB mouse right 40, down 25 -> dx 40, dy -25 (got %s)" % g)
t = time.time(); rel(m65input.REL_WHEEL, 1); run(0.2)
g = groups(t)
check(sum(x[4] for x in g) == -1, "M7 USB wheel 1 notch away -> dz -1 (got %s)" % g)
t = time.time(); rel(m65input.REL_X, 5000); run(0.8)
g = groups(t)
got = sum(x[2] for x in g)
check(200 <= got <= 300 and window_peak(g) <= 110,
      "M8 USB burst 5000 counts: the backlog (200 + burst) arrives, the rest is dropped (%d, peak %d)" % (got, window_peak(g)))
del d.inp.devs[mrfd]
del d.inp.paths["/dev/input/fakemouse"]
t = time.time(); r = d.command("zxn audio_bypass 1"); run(0.1)
check(r == "ok zxn audio_bypass 1" and puts(t, 0x06) == [bytes([6, 1])], "zxn audio_bypass 1 -> DIAG frame 06 01")
r = d.command("zxn status")
check(r.startswith("ok zxn ") and "magic=N" in r and "free=2" in r and "n_reset=" in r and "n_zero=" in r,
      "zxn status decodes STATUS incl. the reset counters (%s)" % r[:60])
check("clk3m5_adv=1" in r and "audio_bypass=0" in r, "zxn status: STATUS 84 b1 = clk3m5_adv, b0 = audio_bypass")
c = d.command("caps")
check("zxn=" in c and "zxncard=" in c, "caps lists zxn and zxncard")
check(d.command("keys 0 0 0 0 0 0 0 0 0").startswith("err"), "keys (MEGA65 matrix) refused on core 6")
# ---- core 1 unchanged
new_core(1)
t = time.time(); ev(KEY_A, 1); run(0.1)
held = any(f[0] == 0x30 and any(f[4:13]) for tt, f in frames if tt >= t)
ev(KEY_A, 0); run(0.1)
check(d.core == 1 and not puts(t) and held, "core 1: no CORE_PUT, the key in the INPUT matrix")
r1 = d.command("mouse 10 0 0 5"); run(0.2)
check(r1.startswith("ok pots") and d.inp.ax.target == 10 and not puts(time.time() - 0.2),
      "core 1: mouse 10 0 0 5 -> the 1351 path (x target 10, no CORE_PUT; %s)" % r1)
d.command("mouse off")
check(d.command("zxn nmi").startswith("err"), "core 1: zxn refused")
# ---- core 5 unchanged (IBM key numbers, not PS/2)
new_core(5)
t = time.time(); ev(KEY_A, 1); ev(KEY_A, 0); run(0.1)
k = keybytes(t)
check(d.core == 5 and k == bytes([31, 31 | 0x80]), "core 5: A -> the X16's IBM key 31 / 31+128 (got %s)" % k.hex())
t = time.time(); d.command("mouse 300 -2 1 4"); run(0.2)
xp = b"".join(p[1:] for p in puts(t, 0x03))
check(xp == m65x16.mouse_packet(255, -2, 1) + m65x16.mouse_packet(45, 0, 1),
      "core 5: mouse 300 -2 1 4 -> the X16's PS/2 packets as before, wheel ignored (got %s)" % xp.hex())

print("%s (%d failed)%s" % ("ALL PASS" if not fails else "FAILED", len(fails),
                            " control %s" % CONTROL if CONTROL else ""))
sys.exit(1 if fails else 0)
