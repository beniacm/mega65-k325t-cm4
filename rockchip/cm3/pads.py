#!/usr/bin/env python3
"""pads.py -- read-only state of the nine Radxa CM3 pads that carry the BT.656 picture to the FPGA
(rockchip/cm3/bt656-576p50.dts).  Runs on the module as root; writes nothing.

For each pad: the iomux function (SYS_GRF; 5 = BT.656, 0 = GPIO), the GPIO direction and input level
(GPIO bank registers: the direction register, not debugfs -- its pinconf shows "pin output
(<level>)" for every pad muxed to GPIO, whatever the direction), and the bias / owner the kernel
reports (pinctrl debugfs).  With the module's own HDMI port (no BT.656 overlay) every pad must read
func=0 dir=in: the module drives none of the FPGA's pins.  setup_rockchip.sh check runs it as `ssh <module> python3 - < pads.py`.

Output: one line per pad, "PAD <pad> <BCM> <FPGA pin> <signal> func=<n> dir=in|out level=0|1
bias=<...> owner=<...>", then "PADS own-ok" (all GPIO inputs), "PADS bt656" (all function 5) or
"PADS mixed"."""
import mmap
import os
import re
import struct
import sys

SYS_GRF = 0xFDC60000            # iomux: bank b (1..4) at (b-1)*0x20 + (pin//4)*4, 4 bits per pin
GPIO_BASE = {3: 0xFE760000, 4: 0xFE770000}
GPIO_DEV = {3: "fe760000.gpio", 4: "fe770000.gpio"}
SWPORT_DDR_L, SWPORT_DDR_H, EXT_PORT = 0x08, 0x0C, 0x70
PINCTRL = "/sys/kernel/debug/pinctrl/pinctrl-rockchip-pinctrl"
# (pad, bank, pin, CM4 GPIO, FPGA pin, BT.656 signal)
PADS = [("GPIO4_B4", 4, 12, "BCM0", "C12", "clock"),
        ("GPIO3_C6", 3, 22, "BCM25", "A13", "D0"), ("GPIO3_C7", 3, 23, "BCM18", "B15", "D1"),
        ("GPIO3_D0", 3, 24, "BCM19", "B9", "D2"), ("GPIO3_D1", 3, 25, "BCM21", "A8", "D3"),
        ("GPIO3_D2", 3, 26, "BCM20", "A9", "D4"), ("GPIO3_D3", 3, 27, "BCM24", "B14", "D5"),
        ("GPIO3_D4", 3, 28, "BCM23", "A14", "D6"), ("GPIO3_D5", 3, 29, "BCM4", "E18", "D7")]


def regs(base):
    fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
    try:
        return mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=base)
    finally:
        os.close(fd)


def rd(mm, off):
    return struct.unpack("<I", mm[off:off + 4])[0]


def debugfs(name):
    out = {}
    try:
        for ln in open(os.path.join(PINCTRL, name)):
            m = re.match(r"pin (\d+) \(gpio\d-\d+\): (.*)", ln.strip())
            if m:
                out[int(m.group(1))] = m.group(2)
    except OSError:
        pass
    return out


def main():
    for b, dev in GPIO_DEV.items():
        # the GPIO driver keeps each bound bank's clock on: only then are its registers readable
        if not os.path.exists("/sys/bus/platform/drivers/rockchip-gpio/" + dev):
            print("PADS unknown (GPIO bank %d driver not bound)" % b)
            return 1
    grf = regs(SYS_GRF)
    gpio = {b: regs(a) for b, a in GPIO_BASE.items()}
    mux, conf = debugfs("pinmux-pins"), debugfs("pinconf-pins")
    funcs, dirs = [], []
    for pad, bank, pin, bcm, fpga, sig in PADS:
        f = rd(grf, (bank - 1) * 0x20 + (pin // 4) * 4) >> (pin % 4 * 4) & 0xF
        ddr = rd(gpio[bank], SWPORT_DDR_H if pin >= 16 else SWPORT_DDR_L) >> (pin % 16) & 1
        lvl = rd(gpio[bank], EXT_PORT) >> pin & 1
        num = bank * 32 + pin
        bias = (re.search(r"input bias ([a-z ]+)", conf.get(num, "")) or [None, "?"])[1].strip()
        owner = mux.get(num, "?").split(" (")[0]
        funcs.append(f)
        dirs.append(ddr)
        print("PAD %s %s %s %s func=%d dir=%s level=%d bias=%s owner=%s" % (
            pad, bcm, fpga, sig, f, "out" if ddr else "in", lvl, bias.replace(" ", "-"), owner.replace(" ", "_")))
    if all(f == 0 for f in funcs) and not any(dirs):
        print("PADS own-ok")
    elif all(f == 5 for f in funcs):
        print("PADS bt656")
    else:
        print("PADS mixed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
