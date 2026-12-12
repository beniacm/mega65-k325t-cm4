# Freezer with the 54 / 81 MHz entry

`freezer-54-81mhz.patch` adds the turbo step to the freeze menu's CPU (F)REQ item (40 -> 54 or 81 ->
1 -> 2 -> 3.5 -> 40) on a core whose `$D7E2` reads `$52` / `$53` (the K325T core with a CPU clock
switch). The entry is named from `$FFD71F1` bit 6: `81MHZ` on the 40.5 / 81 MHz build, `54MHZ` on the
40.5 / 54 MHz build. On any other core `$D7E2` reads `$FF`, `$FFD71F1` is not read, and the menu
behaves as without the patch. A freeze slot keeps the setting: `$D7E2` is in the `$D710-$D7FF` block
that a freeze saves.

`freezer-54mhz.patch` is the earlier patch (54 MHz entry only, tag `rig-2026-12-11b` and before).
The new patch contains it; its `FREEZER.M65` works on both builds.

Sources, all public:

| part | repository | commit | in the core fork |
|---|---|---|---|
| freeze menu | MEGA65/mega65-freezemenu | `844754576a6f1a4e92e4c10614ea853719d56037` | submodule `src/mega65-freezemenu` |
| library headers | MEGA65/mega65-libc | `f1e784b03b46fc37d5bf252fe053d123d879b222` | submodule `src/mega65-libc` |
| compiler | cc65/cc65 (V2.19) | `79018fd424bcf64533f82a19167f25b5fc02d1de` | submodule `cc65` (the core build compiles it; or `make cc65/bin/cc65`) |

Build in a `mega65-core-k325t-cm4` checkout with its submodules:

```
cd src/mega65-freezemenu
patch -p1 < <this repository>/patches/freezer/freezer-54-81mhz.patch
printf '.segment "CODE"\n_version:\n  .asciiz "v:20261211.20-k325t81-8447545"\n' > version.s
PATH=$PWD/../../cc65/bin:$PATH make USE_LOCAL_CC65=1 DO_MKVER=0 FREEZER.M65
md5sum FREEZER.M65
```

| file | md5 |
|---|---|
| `FREEZER.M65` with `freezer-54-81mhz.patch` and the version string above (24,903 bytes) | `ddcde5b73b564334cd6c93d1adf35ad2` |
| `FREEZER.M65` with `freezer-54mhz.patch` and the string `v:20261105.21-develo-8447545` (24,854 bytes) | `e13de3bdda774c422dcc94b6aaf8cf4a` |
| the same commands without a patch, string `v:20261105.21-develo-8447545` (24,702 bytes) | `1ffb600f3ee3ff8aa9b18c6f31f6f082` |

`version.s` holds the version string the menu shows. The fixed strings above reproduce the md5s.
`DO_MKVER=1` writes the current git version and date instead; the file then works the same but
differs in those bytes.

Install: copy `FREEZER.M65` to the root of the MEGA65 card in place of the one from `make
freezer_files` (with the daemons running: `mega65_ftp ... -c "put FREEZER.M65"`, or "Preparing a
new card" in the main README).
