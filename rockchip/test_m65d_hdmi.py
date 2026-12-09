#!/usr/bin/env python3
"""test_m65d_hdmi.py -- m65d's two picture modes (own HDMI port / picture to the FPGA), on the PC.

  python3 rockchip/test_m65d_hdmi.py [DIR] [--work WORKDIR]

DIR holds the m65d.py, m65input.py and m65kbdmap.py under test (default: this directory).  A fake
spidev records every SPI frame and answers STATUS with the bridge magic, a settable core id (byte 52)
and core capability byte (51); a fake /sys/class/drm directory selects the mode; the real
m65input.InputHub (device scan off) gets a fake keyboard (a pipe fed with struct input_event records,
so keys take the daemon's own path); the key map renderer is the real m65kbdmap.py drawing into a
plain file (--fb-geom, --no-console).  Nothing on the PC's console, input devices or SPI is touched.

Checks: hdmi_mode() / hdmi_status() / has_linux_picture(); own mode: VIDEO 0 when a core with the
receiver appears, Ctrl+Alt+Insert and `view` move only the keyboard (no VIDEO b0) on every core, the
reply says so, a core switch keeps the focus, the key map is drawn centred on the Linux screen
without VIDEO and stays up while keys reach the core, caps hdmi=own and no linux_picture core;
FPGA mode as before (VIDEO b0 with the focus, refused on cores without the receiver, focus back to
the core on a switch), STATUS 51 overriding the core-id table both ways.  Exit 0 = all PASS."""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
argv = [a for a in sys.argv[1:]]
WORK = None
if "--work" in argv:
    i = argv.index("--work")
    WORK = os.path.abspath(argv[i + 1])
    del argv[i:i + 2]
DIR = os.path.abspath(argv[0]) if argv else HERE
WORK = WORK or tempfile.mkdtemp(prefix="m65hdmi")
os.makedirs(WORK, exist_ok=True)

frames = []
bridge = {"core": 1, "cap": 0x00}


class FakeSpi:
    max_speed_hz = 0

    def open(self, *a):
        pass

    def xfer2(self, data):
        frames.append((time.time(), list(data)))
        r = [0] * len(data)
        if data[0] == 0x01:
            r[2:4] = [0x4D, 0x65]
            if len(r) > 54:
                r[53], r[54] = bridge["cap"], bridge["core"]
        return r


sys.modules["spidev"] = types.SimpleNamespace(SpiDev=FakeSpi)
sys.dont_write_bytecode = True
sys.path.insert(0, DIR)
import m65input  # noqa: E402
m65input.inotify_dev_input = lambda: None
m65input.InputHub.scan = lambda self: None          # never the PC's own keyboards
import m65d as m  # noqa: E402

fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


def drm(kind):
    """a fake /sys/class/drm with the connectors of one module mode"""
    p = os.path.join(WORK, "drm_" + kind)
    shutil.rmtree(p, ignore_errors=True)
    os.makedirs(os.path.join(p, "card0-Writeback-1"))
    if kind == "own":
        os.makedirs(os.path.join(p, "card0-HDMI-A-1"))
        open(os.path.join(p, "card0-HDMI-A-1", "status"), "w").write("disconnected\n")
    elif kind == "fpga":
        os.makedirs(os.path.join(p, "card0-DPI-1"))
        open(os.path.join(p, "card0-DPI-1", "status"), "w").write("connected\n")
    return p


# ---- 1. the pure functions
try:
    check(m.hdmi_mode(drm("fpga"))[0] == "fpga", "hdmi_mode: DPI connector = fpga")
    check(m.hdmi_mode(drm("own"))[0] == "own", "hdmi_mode: HDMI-A connector, no DPI = own")
    check(m.hdmi_mode(drm("none"), "own")[0] == "own" and m.hdmi_mode(drm("none"), "")[0] == "fpga",
          "hdmi_mode: neither connector = M65_HDMI, default fpga")
    check(m.hdmi_status(drm("own")) == "disconnected" and m.hdmi_status(drm("fpga")) is None,
          "hdmi_status: the HDMI connector's status / None")
    t = {1, 5}
    check([m.has_linux_picture(c, b, t) for c, b in ((1, 0), (2, 0), (5, 0), (1, 0x80), (2, 0x81), (5, 0x80))]
          == [True, False, True, False, True, False], "has_linux_picture: byte 51 when b7, else the core table")
except Exception as e:
    check(False, "the mode functions: %r" % e)

# ---- the daemon
FB = os.path.join(WORK, "fakefb.bin")
FBW, FBH = 1024, 768                    # a larger Linux screen: the map is centred
PATTERN = bytes(range(256)) * (FBW * FBH * 4 // 256)
m.KBDMAP_SCRIPT = os.path.join(DIR, "m65kbdmap.py")
m.KBDMAP_FB = FB
m.KBDMAP_EXTRA = ["--fb-geom", "%dx%dx32" % (FBW, FBH), "--no-console", "--m65dir", DIR, "--chargen", "none"]
m.subprocess = types.SimpleNamespace(run=lambda *a, **k: None, Popen=subprocess.Popen, PIPE=subprocess.PIPE,
                                     TimeoutExpired=subprocess.TimeoutExpired,
                                     SubprocessError=subprocess.SubprocessError)   # no loadkeys on the PC
stats = os.path.join(WORK, "fake.stats")
open(stats, "w").write("bridge_down=0 spi_hz=25000000\n")
os.environ["M65_SLOT1"] = "c64"
CTRL, ALT, INS, A_ = 29, 56, 110, 30


def daemon(kind):
    m.DRM_DIR = drm(kind)
    frames.clear()
    bridge.update(core=1, cap=0x00)
    args = types.SimpleNamespace(hz=25000000, ctl_port=0, mon_port=1, stats=stats, amiga_dir=WORK,
                                 amiga_menus=WORK, amiga_state=os.path.join(WORK, "a.state"),
                                 card=os.path.join(WORK, "none.img"), plug_host="")
    d = m.Daemon(args)
    d.rtc_write = lambda immediate=False: None
    d.lx_check = lambda c, r: None
    d.lx_step = lambda: 1.0
    d.via_mega65_step = lambda c, now: None
    d.monitor = lambda line, wait=True: None
    rfd, wfd = os.pipe()
    os.set_blocking(rfd, False)
    d.inp.devs[rfd] = m65input.Dev(rfd, "/dev/input/fake", {"kbd"}, "fake", None)
    d.inp.paths["/dev/input/fake"] = rfd
    d.kbd_w = wfd
    return d


def ev(d, code, val):
    t = time.monotonic()
    rec = struct.pack(m65input.EVENT_FMT, int(t), int((t % 1) * 1e6), m65input.EV_KEY, code, val)
    rec += struct.pack(m65input.EVENT_FMT, int(t), int((t % 1) * 1e6), m65input.EV_SYN, 0, 0)
    os.write(d.kbd_w, rec)
    for _ in range(3):
        d.step()


def run(d, sec, until=None):
    t0 = time.time()
    while time.time() - t0 < sec:
        d.step()
        if until and until():
            return True
    return False


def video(since):
    return [f for t, f in frames if f[0] == 0x70 and t >= since]


def held(since, name):
    c, r = m.KEYPOS[name]
    return any(f[4 + c] >> r & 1 for t, f in frames if f[0] == 0x30 and t >= since)


def tap(d, code):
    t = time.time()
    ev(d, code, 1); run(d, 0.15); ev(d, code, 0); run(d, 0.15)
    return t


def hotkey(d, code):
    t = time.time()
    ev(d, CTRL, 1); ev(d, ALT, 1); ev(d, code, 1); ev(d, code, 0); ev(d, ALT, 0); ev(d, CTRL, 0)
    run(d, 0.2)
    return t


def caps(d):
    return dict(w.split("=", 1) for w in d.command("caps")[8:].split() if "=" in w)


def new_core(d, core, cap):
    t = time.time()
    bridge.update(core=core, cap=cap)
    d.next_core_check = 0
    run(d, 0.6, lambda: d.core == core)
    return t


# ---- 2. own HDMI port
try:
    d = daemon("own")
    t0 = time.time() - 1
    run(d, 0.6)
    check(d.core == 1 and getattr(d, "hdmi", None) == "own", "own: mode own from the DRM connectors, MEGA65 seen")
    check([v[1] for v in video(t0)] == [0], "own: VIDEO = 0 written once when the MEGA65 (receiver) appears")
    t = hotkey(d, INS)
    check(d.inp.linux_focus, "own: Ctrl+Alt+Insert gives the keyboard to Linux")
    check(not any(v[1] & 1 for v in video(t)), "own: ... and writes no VIDEO b0 (no picture switch)")
    t = tap(d, A_)
    check(not held(t, "A"), "own: A with the focus on Linux does not reach the core")
    t = hotkey(d, INS)
    check(not d.inp.linux_focus, "own: Ctrl+Alt+Insert again: the keyboard is back with the core")
    t = tap(d, A_)
    check(held(t, "A"), "own: A reaches the core again")
    new_core(d, 2, 0x00)
    check(d.core == 2, "own: C64 core seen")
    t = time.time()
    r = d.command("view linux")
    check(r.startswith("ok view linux") and "keyboard and mouse to Linux" in r and d.inp.linux_focus,
          "own: `view linux` on the C64 core (no receiver) moves the keyboard: %r" % r)
    check(not video(t), "own: ... without any VIDEO frame")
    t = time.time()
    r = d.switch_core("mega65")
    run(d, 0.2)
    check(r.startswith("ok switching") and d.inp.linux_focus, "own: a core switch keeps the keyboard with Linux (%r)" % r)
    r = d.command("view core")
    check(r.startswith("ok view core") and "to the core" in r and not d.inp.linux_focus, "own: `view core`: %r" % r)
    c = caps(d)
    check(c.get("hdmi") == "own" and c.get("linux_picture") == "", "own: caps hdmi=own linux_picture= (%s)"
          % {k: c.get(k) for k in ("hdmi", "hdmi_cfg", "linux_picture")})
    # the key map on the Linux screen (C64 core: no receiver; still drawn)
    if os.path.exists(FB):
        os.remove(FB)
    r = d.command("kbdmap on")
    check(r.startswith("err kbdmap: no framebuffer") and d.kbdmap_proc is None,
          "own: kbdmap without a framebuffer (no display since boot): %r" % r)
    open(FB, "wb").write(PATTERN)
    t = time.time()
    r = d.command("kbdmap on")
    check(r.startswith("ok kbdmap on") and "Linux screen" in r and "disconnected" in r, "own: kbdmap on: %r" % r)
    drawn = run(d, 8, lambda: d.kbdmap_shown)
    fb = open(FB, "rb").read()
    x0, y0 = (FBW - 720) // 2, (FBH - 576) // 2
    row = lambda y: fb[y * FBW * 4:(y + 1) * FBW * 4]
    check(drawn and fb != PATTERN, "own: the renderer drew the map")
    check(drawn and row(0) == bytes(FBW * 4) and row(y0 - 1) == bytes(FBW * 4) and row(y0 + 288)[:x0 * 4] == bytes(x0 * 4)
          and row(y0 + 288)[x0 * 4:(x0 + 720) * 4] != bytes(720 * 4), "own: the map is centred in the larger framebuffer")
    check(not video(t), "own: no VIDEO frame for the map")
    t = tap(d, A_)
    check(held(t, "A") and d.kbdmap_proc is not None, "own: a key reaches the core and the map stays up")
    hotkey(d, 37)                                       # Ctrl+Alt+K: the second picture
    hotkey(d, 37)                                       # ... off
    run(d, 1.0, lambda: d.kbdmap_proc is None)
    check(d.kbdmap_proc is None and open(FB, "rb").read() == PATTERN,
          "own: Ctrl+Alt+K twice: map off, the framebuffer's contents back")
    d.ctl_srv.close()
except Exception as e:
    import traceback
    traceback.print_exc()
    check(False, "own mode: %r" % e)

# ---- 3. picture to the FPGA (the old one-HDMI mode)
try:
    d = daemon("fpga")
    run(d, 0.6)
    check(d.core == 1 and getattr(d, "hdmi", "fpga") == "fpga", "fpga: mode fpga, MEGA65 seen")
    t = hotkey(d, INS)
    check(d.inp.linux_focus and video(t) and video(t)[-1][1] & 1, "fpga: Ctrl+Alt+Insert: Linux picture (VIDEO b0) and keyboard")
    t = hotkey(d, INS)
    check(not d.inp.linux_focus and video(t) and not video(t)[-1][1] & 1, "fpga: again: the core's picture and keyboard")
    c = caps(d)
    check(c.get("hdmi") == "fpga" and c.get("linux_picture") == "1,5", "fpga: caps hdmi=fpga linux_picture=1,5 (%s)"
          % {k: c.get(k) for k in ("hdmi", "linux_picture")})
    new_core(d, 2, 0x00)
    t = time.time()
    r = d.command("view linux")
    check(r.startswith("err no Linux picture") and not d.inp.linux_focus and not video(t),
          "fpga: refused on the C64 core (old bitstream, table): %r" % r)
    new_core(d, 2, 0x81)
    r = d.command("view linux")
    check(r == "ok view linux" and d.inp.linux_focus, "fpga: byte 51 = 0x81 gives a C64 bitstream the picture: %r" % r)
    check(caps(d).get("linux_picture") == "1,2,5", "fpga: caps lists the running core with byte 51 = 0x81")
    r = d.switch_core("mega65")
    run(d, 0.2)
    check(not d.inp.linux_focus, "fpga: a core switch gives the keyboard back to the core")
    new_core(d, 1, 0x80)
    t = time.time()
    r = d.command("view linux")
    check(r.startswith("err no Linux picture") and not video(t), "fpga: byte 51 = 0x80 refuses on the MEGA65: %r" % r)
    check(caps(d).get("linux_picture") == "5", "fpga: caps drops the running MEGA65 with byte 51 = 0x80")
    r = d.command("kbdmap on")
    check(r.startswith("err no Linux picture"), "fpga: kbdmap refused without the receiver: %r" % r)
    d.ctl_srv.close()
except Exception as e:
    import traceback
    traceback.print_exc()
    check(False, "fpga mode: %r" % e)

print("== %s (%d failed)" % ("PASS" if not fails else "FAIL", len(fails)))
sys.exit(1 if fails else 0)
