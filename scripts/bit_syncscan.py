#!/usr/bin/env python3
"""bit_syncscan.py FILE.bit|FILE.bin -- offsets of the 7-series sync word AA995566 in a slot 0 image.

The configuration data (a .bit file's data field, or a raw .bin) as it lies in the flash from address
0: the first sync word is the image's own; every further one is a stray pattern that a warm boot
starting inside slot 0 would synchronise on (the cores' bridge IPROG still writes WBSTAR = address >> 8:
0x8000 for slot 1, README "Known limits").  Prints each offset and whether it lies at or after 0x8000.
Exit 0 = no stray sync word before 0x800000, 1 = some, 2 = not readable."""
import sys

SYNC = bytes.fromhex("aa995566")


def config_data(raw):
    """a .bit file's data field (header keys a-d, then e = length + data); anything else as it is"""
    try:
        pos = 2 + int.from_bytes(raw[0:2], "big") + 2
        while pos < len(raw) and chr(raw[pos]) in "abcd":
            pos += 3 + int.from_bytes(raw[pos + 1:pos + 3], "big")
        if raw[pos:pos + 1] == b"e":
            return raw[pos + 5:pos + 5 + int.from_bytes(raw[pos + 1:pos + 5], "big")]
    except IndexError:
        pass
    return raw


def main(argv):
    if len(argv) != 1:
        sys.exit(__doc__)
    try:
        data = config_data(open(argv[0], "rb").read())
    except OSError as e:
        print("bit_syncscan: %s" % e)
        return 2
    hits, i = [], data.find(SYNC)
    while i >= 0 and i < 0x800000:
        hits.append(i)
        i = data.find(SYNC, i + 1)
    print("%s: %d bytes of configuration data, sync word at %s" % (
        argv[0], len(data), ", ".join("0x%06x" % h for h in hits) or "none"))
    for h in hits[1:]:
        print("  stray sync word at 0x%06x%s" % (h, " (after 0x008000: a warm boot to 0x8000 stops there)"
                                                if h >= 0x8000 else ""))
    return 1 if len(hits) > 1 else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
