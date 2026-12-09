# Radxa CM3: device-tree overlays

`rockchip/deploy/setup_rockchip.sh install` compiles and installs these; `check` compares them with the
module.

| file | what |
|---|---|
| `bt656-576p50.dts` | the Linux picture as 8-bit BT.656, 720x576 progressive at 50 Hz (27 MHz pixel clock, 54 MHz byte clock); loaded only with `M65_HDMI=fpga` |
| `bt656-576i50.dts` | the same, interlaced (13.5 MHz pixel clock, 27 MHz byte clock); fallback, untested on the board (`M65_BT656=bt656-576i50`) |
| `rk3568-spi3-m0-cs0-spidev.dts` | Radxa's SPI3 overlay (`/dev/spidev3.0`); setup adds `rx-sample-delay-ns` with `M65_SPI_RSD=<ns>` (5 for 49.5 MHz) |
| `pads.py` | read-only: function, direction and bias of the nine BT.656 pads (`ssh root@<module> python3 - < pads.py`) |

The BT.656 overlay is the FPGA-picture mode (README "HDMI outputs").  With `M65_HDMI=own` (the
default) `setup_rockchip.sh install` keeps it as `/boot/dtbo/bt656-576p50.dtbo.disabled`: the module's
own HDMI port shows Linux, and the nine pads stay GPIO inputs (`pads.py` prints `PADS own-ok`).
Nothing else in the overlay is needed by the bridge: SPI3 (and the optional hard-disk SPI0) are their
own overlays.

The overlays target kernel `6.1.84-18-rk2410-nocsf` (github.com/radxa/kernel, branch
`linux-6.1-stan-rkr4.1`).

## The picture link

The only RK3566 video output that reaches the FPGA on this module is VOP_BT656_M1 (the Luckfox's
BT1120 pads drive the CM3's own Ethernet PHY).  The MEGA65 core's `qmtech-k325t-cm4-radxacm3` target
receives it (`bt656_video.v`, `linux_fb`).

| signal | RK3566 pad | CM4 GPIO | FPGA |
|---|---|---|---|
| clock | GPIO4_B4 | BCM0 | C12 |
| D0..D7 | GPIO3_C6, C7, D0, D1, D2, D3, D4, D5 | BCM25, 18, 19, 21, 20, 24, 23, 4 | A13, B15, B9, A8, A9, B14, A14, E18 |

I/O domain VCCIO6, 3.3 V.

## What the overlay does

1. Enables the `rgb` encoder (SYS_GRF syscon at fdc60000) and its VP2 input, with a `simple-panel` of
   bus format `0x2006` (MEDIA_BUS_FMT_UYVY8_2X8, standard Cb Y Cr Y order).  VOP2 then outputs BT.656
   and doubles the dclk (27 → 54 MHz).
2. Uses its own pin group `m65-bt656m1-pins` (the vendor's `bt656m1_pins` with drive level 3).
3. Turns the module's HDMI off and gives VP2 all six VOP2 windows (mask 0x3f, primary Smart0).  With
   HDMI on, VP2 would only get the RK3566's mirror windows.
4. With the always-connected panel, DRM creates `/dev/fb0` at 720x576 and fbcon puts the console
   (`console=tty1`) on it: 90x36 characters with the 8x16 font.

Kernel messages are kept off the console by `/etc/sysctl.d/90-m65-console.conf` (level 4).
`pixelclk-active = <0>`; the FPGA samples on the falling edge by default (`m65ctl view rise|fall`).

## Manual install / removal (module, as root)

`u-boot-update` puts every `/boot/dtbo/*.dtbo` (not `*.dtbo.disabled`) on the `fdtoverlays` line of
`/boot/extlinux/extlinux.conf`; the rescue entry gets none.

    dtc -@ -I dts -O dtb -o bt656-576p50.dtbo bt656-576p50.dts
    cp bt656-576p50.dtbo /boot/dtbo/ && u-boot-update && reboot

    mv /boot/dtbo/bt656-576p50.dtbo /boot/dtbo/bt656-576p50.dtbo.disabled && u-boot-update && reboot

(`setup_rockchip.sh install` with `M65_HDMI=fpga` / `own` does the same and keeps a dated copy of
extlinux.conf.)

If U-Boot cannot apply an overlay it boots without it; ssh and Ethernet are not affected.  The
module's serial console (BCM14/15) goes to the FPGA, so the last resort is reflashing the eMMC in
maskrom mode.

## Checks after boot

    cat /sys/class/drm/card0-DPI-1/status          # connected
    cat /sys/kernel/debug/dri/0/summary            # Video Port2: ACTIVE, bus_format[2006], 720x576p50
    grep dclk_vop2 /sys/kernel/debug/clk/clk_summary   # 54000000
    grep -E '^pin (118|119|120|121|122|123|124|125|140) ' \
        /sys/kernel/debug/pinctrl/pinctrl-rockchip-pinctrl/pinmux-pins   # all: fdc60000.syscon:rgb

On the FPGA side `m65ctl view diag` reports `locked=1 lines=576 px_per_line=720 frames_per_s=50
bt_clk_mhz=54.1`.  `setup_rockchip.sh check` runs the module-side checks.

Pad registers behind pinctrl (SYS_GRF 0xFDC60000, read with `mmap` on `/dev/mem` as `../sd_mode.py`
does): iomux nibbles read 5 (GPIO3_C6/C7: 0x54 bits 8..15, GPIO3_D0..D3: 0x58, GPIO3_D4/D5: 0x5C bits
0..7, GPIO4_B4: 0x6C bits 0..3); drive level 3 reads 0x0F (GPIO3_C6/C7: 0x2AC, D0/D1: 0x2B0, D2/D3:
0x2B4, D4/D5: 0x2B8, GPIO4_B4: 0x2D8 low byte).

## If the picture fails

- No lock or a broken picture with the clock present: try the other capture edge
  (`m65ctl view rise|fall`), then the 576i overlay (half the byte clock), then a higher pad drive
  (`&pcfg_pull_none_drv_level_5`).
- Red and blue swapped: VIDEO bit 2 on the FPGA (the VOP cannot swap Cb and Cr).
- The clock comes from GPLL (1188 MHz / 22); check that `dclk_vop2` reads 54000000.
