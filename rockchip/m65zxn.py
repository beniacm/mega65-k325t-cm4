#!/usr/bin/env python3
"""m65zxn.py -- m65d's side of the Next-compatible core (rk_bridge core id 6, next-k325t).

The core has its own PS/2 keyboard decoder, a PS/2 mouse and two joystick ports; m65d sends them as
CORE_PUT frames (zxnkeys.py builds the payloads).  The INPUT register (0x30) is still written by m65d's
usual path: ctrl b0 = power-on reset hold (`reset`, `hold_reset`, the card tool), b1 = the NMI button
(`restore 1`; m65input sends Page Up to this core as a key, never as RESTORE), b3 = the drive button
(never set by m65d's MEGA65 path).

Commands (m65d control port; `zxn_command` answers them while core 6 runs, None = not ours):
    type <text>              the machine's own keys (capitals with CAPS SHIFT, symbols with SYMBOL SHIFT)
    key <NAME> [ms]          ENTER SPACE BREAK EDIT DELETE UP DOWN LEFT RIGHT CAPSLOCK EXTEND GRAPH
                             TRUEVIDEO INVVIDEO, a single character, or a special key below
    zxn <special>            nmi drive soft_reset 5060 turbo expbus_on expbus_off kbd_reset (zxnkeys.SPECIAL);
                             hard_reset = reload the running JTAG core (no key for it on this board)
    zxn status               the core's STATUS bytes 60..71, decoded
    zxn mouse [reset]        what m65d has sent to the core's mouse (m65input.zxn_mouse_stats: summed
                             x, y (up > 0), z, buttons, groups, the largest change in 20 ms, backlog;
                             frames = MOUSE frames the core took since m65d's start, not reset)
    zxn esp on|off           the ESP modem (network builds) on / off
    pckeys <codes>           the held PC keys (Linux key codes, the browser viewer), as PS/2 bytes
    zxncard ...              the card image (m65zxncard.py; m65d dispatches it)

Network: a bitstream built with ZXN_NET_ESP=1 has the core's ESP UART on the bridge's monitor UART and
says so in STATUS 51 b1 (CAP_ESP).  While such a core runs, EspModem keeps m65esp.py (an ESP8266
AT modem, TCP through Linux) running on m65io's monitor pipe; on a core change it is stopped.
M65_ZXN_ESP=0: never started.  Library (m65zxnlib.py, m65zxncat.py): when the folder M65_ZXN_LIBRARY
(default /root/m65/zxnext/library; 0 or empty = off) exists at the modem's start, the modem gets --library
and answers the zxdb-dl app's API host from it plus the online sources M65_ZXN_LIBRARY_SOURCES (in order;
default local,zxdb; also pouet, remy) up to M65_ZXN_LIBRARY_MAX_SIZE bytes per online file
(default 163840); M65_ZXN_LIBRARY_ONLINE=0: the folder alone.  Server mode (AT+CIPSERVER: a Next program
serves the LAN, e.g. Nexus File Share): on by default, M65_ZXN_ESP_SERVER=0 passes --no-server; while
the modem listens, `zxn status` adds esp_server=ADDR:PORT esp_accepted=N esp_open=N (m65esp's state file).
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import ctypes
import os
import signal
import subprocess
import sys
import time

import zxnkeys

ZXN_CORE_ID = zxnkeys.ZXN_CORE_ID

# `key NAME` -> evdev code (the PC key the core's default keymap turns into that key of the machine)
KEYNAMES = {"ENTER": 28, "RETURN": 28, "SPACE": 57, "BREAK": 1, "ESC": 1, "EDIT": 41, "DELETE": 14,
            "BACKSPACE": 14, "UP": 103, "DOWN": 108, "LEFT": 105, "RIGHT": 106, "CAPSLOCK": 58,
            "EXTEND": 56, "GRAPH": 100, "TRUEVIDEO": 15, "INVVIDEO": 43, "CAPSSHIFT": 42,
            "SYMBOLSHIFT": 29, "F3": 61, "F4": 62, "F5": 63, "F6": 64, "F8": 66, "F9": 67, "F10": 68}
TYPE_HOLD = 0.06         # s a typed key stays down (the machine scans its keyboard once per 20 ms frame)
TYPE_GAP = 0.06          # s between keystrokes of `type`
TYPE_GAP_SAME = 0.16     # s between two strokes of the same key: the ROM's keyboard routine counts a key
                         # as still held for 5 frames after its release (board, 2026-12-09: "hello" typed
                         # with 0.06 s came out as "helo")


class Next:
    """frames to core 6 over m65d's Bridge (an object with .spi.xfer2)"""

    def __init__(self, br, log=print):
        self.br, self.log = br, log
        self.put = zxnkeys.mailbox(br)
        self.q = []                  # (due time, KEYS payload bytes) from type / key / specials
        self.pads_sent = None
        self.pc_down = []            # pckeys: held evdev codes in press order
        self.lost = 0                # frames not taken by the core (mailbox full for 1 s)
        self.mouse_frames = 0        # MOUSE frames the core took (since m65d's start; `zxn mouse`)

    def status(self):
        r = self.br.spi.xfer2([0x01, 0] + [0] * 88)[2:]
        if bytes(r[0:2]) != b"Me" or r[52] != ZXN_CORE_ID:
            return None
        f = r[60]
        return {"caps": r[51], "sd_init": f & 1, "hdmi_clk": f >> 1 & 1, "in_reset": f >> 2 & 1,
                "hard_reset": f >> 3 & 1, "cpu_speed": (3.5, 7, 14, 28)[f >> 4 & 3],
                "hz": 60 if f & 0x40 else 50, "hold": f >> 7 & 1, "free": r[61] & 15, "sd_last": r[62],
                "frames": r[63], "magic": chr(r[64]) if 32 < r[64] < 127 else r[64], "ver": r[65],
                "vsync": r[66] << 8 | r[67], "video_mode": r[68] >> 3 & 7, "timing": r[68] & 7,
                "sd_cmds": r[69], "dropped": r[71],
                # reset diagnosis (bitstreams since 2026-12-09; older ones read 0): STATUS 72..83, 84
                "n_lock": r[72] << 8 | r[73], "n_ctrl0": r[74] << 8 | r[75], "n_sw": r[76] << 8 | r[77],
                "n_hard": r[78] << 8 | r[79], "n_reset": r[80] << 8 | r[81], "n_zero": r[82] << 8 | r[83],
                "audio_bypass": r[84] & 1, "clk3m5_adv": r[84] >> 1 & 1}

    def _send(self, payloads, timeout=1.0):
        ok = True
        for p in payloads:
            if not self.put(p, timeout=timeout):
                self.lost += 1
                ok = False
        return ok

    # ---- input from m65input (USB devices)
    def keys(self, data):
        if data:
            self._send(zxnkeys.keys_frames(data))

    def mouse(self, groups):
        for f in zxnkeys.mouse_frames(groups) if groups else []:
            if self._send([f], timeout=0.05):
                self.mouse_frames += 1

    def pads(self, present, words):
        p = zxnkeys.pads_from_snes(present, words)
        if p != self.pads_sent:
            if self._send([p], timeout=0.05):
                self.pads_sent = p

    # ---- queued keystrokes (type / key / specials): one KEYS frame per entry, due in order
    def queue(self, payloads, gap=TYPE_GAP):
        t = max([time.time()] + [d for d, _ in self.q])
        for p in payloads:
            self.q.append((t, p))
            t += gap

    def queue_strokes(self, strokes, hold=TYPE_HOLD, gap=TYPE_GAP, gap_same=TYPE_GAP_SAME):
        """(down, up) pairs: each key held for `hold`, `gap` between keys (`gap_same` before a repeat of
        the key just typed)"""
        t = max([time.time()] + [d for d, _ in self.q])
        prev = None
        for down, up in strokes:
            if down == prev:
                t += gap_same - gap
            self.q.append((t, down))
            self.q.append((t + hold, up))
            t += hold + gap
            prev = down

    def step(self, now):
        while self.q and self.q[0][0] <= now:
            _, p = self.q.pop(0)
            self.keys(p)

    def pckeys(self, codes):
        """the viewer's held PC keys -> make / break bytes for the changes"""
        out = b""
        for c in [c for c in self.pc_down if c not in codes]:
            out += zxnkeys.key_bytes(c, False)
        for c in [c for c in codes if c not in self.pc_down]:
            out += zxnkeys.key_bytes(c, True)
        self.pc_down = [c for c in self.pc_down if c in codes] + [c for c in codes if c not in self.pc_down]
        if out:
            self.queue([out], gap=0)

    def reset_state(self):
        """a core (re)start: nothing held, nothing queued"""
        self.q, self.pc_down, self.pads_sent = [], [], None


SERVER_STATE = "/dev/shm/m65esp.server"   # m65esp.SERVER_STATE: "pid addr port accepted open" while listening
CAP_VALID, CAP_ESP = 0x80, 0x02      # STATUS 51: b7 the byte is valid, b1 the ESP UART on the monitor UART
LIBRARY_DIR = "/root/m65/zxnext/library"


def _die_with_parent():
    """the modem ends with m65d (prctl PR_SET_PDEATHSIG = SIGTERM)"""
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)
    except OSError:
        pass


class EspModem:
    """m65esp.py as a child of m65d while a Next-compatible core with CAP_ESP runs"""
    RESTART_S = 5.0

    def __init__(self, mon_port=4510, stats="/run/m65io.stats", log=print, popen=subprocess.Popen):
        self.mon_port, self.stats, self.log, self.popen = mon_port, stats, log, popen
        self.proc = None
        self.want = False
        self.started_at = 0.0
        self.enabled = os.environ.get("M65_ZXN_ESP", "1") != "0"
        lib = os.environ.get("M65_ZXN_LIBRARY", LIBRARY_DIR)
        self.library = None if lib in ("", "0") else lib
        self.library_online = os.environ.get("M65_ZXN_LIBRARY_ONLINE", "1") != "0"
        self.library_sources = os.environ.get("M65_ZXN_LIBRARY_SOURCES", "")
        self.library_max = os.environ.get("M65_ZXN_LIBRARY_MAX_SIZE", "")
        self.server = os.environ.get("M65_ZXN_ESP_SERVER", "1") != "0"
        self.state_file = SERVER_STATE

    def update(self, core, cap):
        """a core has appeared (its id and STATUS 51)"""
        self.want = self.enabled and core == ZXN_CORE_ID and cap & CAP_VALID != 0 and cap & CAP_ESP != 0
        if self.want and not self.running():
            self.start()
        elif not self.want and self.proc is not None:
            self.stop()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "m65esp.py")
        args = [sys.executable, "-u", script, "--port", str(self.mon_port), "--stats", self.stats]
        lib = self.library if self.library and os.path.isdir(self.library) else None
        if lib:
            args += ["--library", lib] + ([] if self.library_online else ["--library-only"])
            args += ["--sources", self.library_sources] if self.library_sources else []
            args += ["--max-size", self.library_max] if self.library_max.isdigit() else []
        if not self.server:
            args.append("--no-server")
        self.proc = self.popen(args, preexec_fn=_die_with_parent)
        self.started_at = time.monotonic()
        self.log("m65d: ESP modem started (pid %d) on the monitor pipe%s" % (self.proc.pid, ", library " + lib if lib else ""))

    def stop(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(3)
        self.log("m65d: ESP modem stopped (pid %d)" % p.pid)

    def poll(self):
        """restart a modem that ended while it is wanted (at most every RESTART_S)"""
        if self.want and not self.running() and time.monotonic() - self.started_at >= self.RESTART_S:
            self.log("m65d: ESP modem ended (exit %s): restarting" % (self.proc.poll() if self.proc else None))
            self.start()

    def state(self):
        return ("on(pid %d)" % self.proc.pid) if self.running() else "off"

    def server_state(self):
        """" esp_server=ADDR:PORT esp_accepted=N esp_open=N" while this modem listens, else "" """
        if not self.running():
            return ""
        try:
            with open(self.state_file) as fh:
                pid, addr, port, accepted, live = fh.read().split()[:5]
            if int(pid) != self.proc.pid:
                return ""
            return " esp_server=%s:%d esp_accepted=%d esp_open=%d" % (addr, int(port), int(accepted), int(live))
        except (OSError, ValueError):
            return ""


def zxn_command(d, cmd, rest):
    """m65d's commands while core 6 runs (d = the Daemon, d.zxn = its Next); None = not handled"""
    a = rest.split()
    z = d.zxn
    if cmd == "zxn":
        if not a or a[0] == "status":
            st = z.status()
            if st is None:
                return "err zxn: core 6 does not answer"
            esp = getattr(d, "esp", None)
            return "ok zxn " + " ".join("%s=%s" % kv for kv in st.items()) + " lost=%d" % z.lost + \
                (" esp=%s%s" % (esp.state(), esp.server_state()) if esp else "")
        if a[0] == "mouse":
            st = d.inp.zxn_mouse_stats(reset=len(a) > 1 and a[1] == "reset")
            return "ok zxn mouse " + " ".join("%s=%s" % kv for kv in st.items()) + " frames=%d" % z.mouse_frames
        if a[0] == "audio_bypass" and len(a) > 1 and a[1] in ("0", "1"):
            # diagnosis: mailbox DIAG b0 = the official audio path instead of the DC blocker
            ok = z.put(bytes([0x06, int(a[1])]))
            return "ok zxn audio_bypass %s" % a[1] if ok else "err zxn audio_bypass: mailbox full"
        if a[0] == "esp" and len(a) > 1 and a[1] in ("on", "off"):
            # the ESP modem on (as at start: M65_ZXN_ESP) or off until `zxn esp on` / an m65d restart
            esp = getattr(d, "esp", None)
            if esp is None:
                return "err zxn esp: no modem in this m65d"
            esp.enabled = a[1] == "on"
            esp.update(d.core, d.core_cap)
            return "ok zxn esp %s" % esp.state()
        if a[0] == "hard_reset":
            # the official board reloads its core from flash; this core has no key for it (F1 has no
            # entry in the default keymap, NMI + 1 needs the membrane): reload the running JTAG core
            jl = getattr(d, "jtag_loaded", None)
            if not jl:
                return "err zxn hard_reset: the running core is not a registry JTAG core (core NAME reloads it)"
            return "ok zxn hard_reset: " + d.switch_core(jl[0])
        if a[0] in zxnkeys.SPECIAL:
            z.queue(zxnkeys.SPECIAL[a[0]], gap=zxnkeys.STEP_S)
            return "ok zxn %s" % a[0]
        return "err zxn status | mouse [reset] | hard_reset | audio_bypass 0|1 | esp on|off | " + \
            " | ".join(sorted(zxnkeys.SPECIAL))
    if cmd in ("type", "typecase"):
        strokes, skipped = zxnkeys.text_strokes(rest.replace("\\n", "\n"))
        z.queue_strokes(strokes)
        return "ok %d keys%s" % (len(strokes), (" (no key for %r)" % skipped) if skipped else "")
    if cmd == "key":
        if not a:
            return "err key NAME [ms]"
        hold = int(a[1]) / 1000.0 if len(a) > 1 else 0.06
        name = a[0]
        if name.lower() in zxnkeys.SPECIAL:
            z.queue(zxnkeys.SPECIAL[name.lower()], gap=zxnkeys.STEP_S)
            return "ok"
        ev = KEYNAMES.get(name.upper())
        if ev is None and len(name) == 1:
            strokes, skipped = zxnkeys.text_strokes(name)
            if strokes:
                z.queue_strokes(strokes, hold=hold)
                return "ok"
        if ev is None:
            return "err no key for %r on this core" % name
        z.queue([zxnkeys.key_bytes(ev, True), zxnkeys.key_bytes(ev, False)], gap=hold)
        return "ok"
    if cmd == "pckeys":
        try:
            codes = [int(x) for x in rest.replace(",", " ").split()]
        except ValueError:
            return "err pckeys <linux key codes>"
        z.pckeys(codes)
        return "ok"
    if cmd == "keys":
        return "err keys: the MEGA65 matrix does not reach this core (use pckeys / key / type)"
    return None
