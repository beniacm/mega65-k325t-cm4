# Luckfox Core3566 boot image (partition p3)

The Luckfox sends the Linux picture to the FPGA as 16-bit BT1120 on GPIO3_A1-A7/B0-B6/C1-C3 (17
lines).  Its stock kernel DTB does not enable that output, so p3 (`/dev/block/by-name/boot`) gets a
modified boot image.  `rockchip/deploy/setup_rockchip.sh check` verifies it; `install` does not
write it.  (The Radxa CM3 uses overlays instead: `../cm3/`.)

| file | what |
|---|---|
| `boot_sd.img.xz` | the image to install: BT1120 720x576@50 (CEA 576p50 timing, 27 MHz) + sdmmc2 enabled (unused); 24,863,744 bytes, sha256 `35f646ee0b55285fe7d680d5a9623155fedf086a833ee4f3e85a3a27aacc8930` |
| `boot_sd_720p.img.xz` | the same with 1280x720@60 (sha256 `a34f418c…`); `linux_fb` shows its top-left 720x576 |
| `p3_boot_backup.img.xz` | the factory p3 dump, for recovery (sha256 `bc8d2529492bab7dbf18632f6b1653acfbcc5e8632fb3da702e6c17fb9ea9531`) |
| `edit_dts.py` → `fdt_new.dts` | the BT1120 changes on the decompiled stock DTB |
| `edit_dts_sd.py` → `fdt_sd.dts` | + sdmmc2, and the 576p50 panel timing |
| `make_boot.py`, `fit_hdr.dts` | repack a boot image from a DTB |

All images contain the vendor kernel (Linux 4.19, source in the Luckfox SDK).

## Install

The module has no `xz`; unpack on the PC (keep the file out of `/tmp` if that is RAM-limited):

    xz -dc rockchip/boot_dtb/boot_sd.img.xz | sha256sum        # 35f646ee…
    xz -dc rockchip/boot_dtb/boot_sd.img.xz > boot_sd.img && scp boot_sd.img root@<module>:/root/
    ssh root@<module> 'dd if=/root/boot_sd.img of=/dev/block/by-name/boot bs=1M conv=fsync && sync && reboot'

## What the DTB changes

1. `/syscon@fdc60000/rgb` enabled with its VP2 input and a new port to a `bt1120-panel`
   (`simple-panel`, bus format `0x2011` = MEDIA_BUS_FMT_YUYV8_1X16).
2. A pin group `bt1120hd`: the vendor's 17 BT1120 pins with drive level 3.  With the default drive
   the link fails above about 25 MHz.
3. VOP2 plane masks: VP1 `0x0a → 0x02` (primary 3 → 1), VP2 mask `0x08`, primary 3 (Esmart1).
4. Optional (`edit_dts_sd.py`): sdmmc2 `dwmmc@fe000000` enabled, 4-bit.

i2c3 loses GPIO3_B5/B6 to the BT1120 pins (an expected kernel log line).  All 17 pads must stay in
their video function: a pad switched to GPIO behind pinctrl still shows "bt1120hd" in debugfs; read
the GRF iomux registers (`../sd_mode.py` shows how).

## How the image is built

U-Boot takes the kernel DTB from the `rk-kernel.dtb` entry of the RSCE `resource` image, not from the
FIT `fdt` node.  `make_boot.py` appends the new DTB to the resource image (block 3049), updates the
`rk-kernel.dtb` entry (sha1 at +224, `<hash_size, off_blk, size>` at +256), points the FIT header's
`images/fdt` at it, updates the data sizes and sha256 hashes and the header's `totalsize`.  U-Boot
checks the sha256 image hashes, not a signature (`verifiedbootstate=orange`).  Inputs:
`make_boot.py [fdt.dtb] [out.img]` with the stock p3 dump as `boot_now.img` (from
`p3_boot_backup.img.xz`) and its resource image as `resource.img` (3049 blocks from 0x1615400).

## Recovery

    xz -dc p3_boot_backup.img.xz | sha256sum      # bc8d2529…
    # module still boots (adb):
    adb push p3.img /data/p3.img
    adb shell 'dd if=/data/p3.img of=/dev/block/by-name/boot bs=1M conv=fsync; sync; reboot'
    # module does not boot: loader / maskrom (USB 2207:0006), then
    rkdeveloptool wl <p3_start_lba> p3.img        # p3 = /dev/block/mmcblk0p3
