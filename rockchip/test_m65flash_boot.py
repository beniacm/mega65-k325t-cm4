#!/usr/bin/env python3
"""test_m65flash_boot.py -- `m65flash.py boot`, on the PC (a fake spidev records the frames).

The cores' bridge IPROG (rk_iprog.vhdl) writes WBSTAR = address >> 8, wrong for any address but 0
(README "Known limits"), so `boot` sends the IPROG frame (0x60) only for slot 0 and refuses the rest
without a frame.  Control: the same checks against a copy without the refusal must fail.
Exit 0 = all PASS."""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
frames = []


class FakeSpi:
    mode = 0
    max_speed_hz = 0

    def open(self, bus, dev):
        pass

    def xfer2(self, data):
        frames.append(list(data))
        return [0] * len(data)


sys.modules["spidev"] = types.SimpleNamespace(SpiDev=FakeSpi)
sys.dont_write_bytecode = True
fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


def load(src):
    mod = types.ModuleType("m65flash_t")
    exec(compile(src, "m65flash.py", "exec"), mod.__dict__)
    return mod


def boot(mod, arg):
    frames.clear()
    sys.argv = ["m65flash.py", "boot", arg]
    try:
        mod.main()
        return 0, [f for f in frames if f[0] == 0x60]
    except SystemExit as e:
        return (e.code if isinstance(e.code, int) else 1), [f for f in frames if f[0] == 0x60]


def run(mod):
    rc0, f0 = boot(mod, "0")
    rc1, f1 = boot(mod, "1")
    rc2, f2 = boot(mod, "0x800000")
    return (rc0 == 0 and f0 == [[0x60, 0, 0, 0, 0, 0xA5]], rc1 != 0 and f1 == [], rc2 != 0 and f2 == [])


src = open(os.path.join(HERE, "m65flash.py")).read()
a, b, c = run(load(src))
check(a, "boot 0: one IPROG frame to address 0")
check(b, "boot 1: refused, no IPROG frame")
check(c, "boot 0x800000: refused, no IPROG frame")
ctl = src.replace("        if addr != 0:\n", "        if False:\n", 1)
check(ctl != src, "control copy made")
a, b, c = run(load(ctl))
check(a and not b and not c, "control: without the refusal boot 1 sends the frame (the test sees it)")
print("%d FAIL" % len(fails) if fails else "all PASS")
sys.exit(1 if fails else 0)
