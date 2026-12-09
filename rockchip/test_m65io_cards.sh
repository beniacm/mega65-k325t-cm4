#!/bin/bash
# test_m65io_cards.sh -- host test of m65io's card per core id (test_m65io_cards.c), with controls.
#   rockchip/test_m65io_cards.sh <work dir>      (scratch files; not /tmp on this rig's PC)
# pass: m65io.c as it is must print TEST PASS.  Controls (each a copy of m65io.c with one change; each
# must print TEST FAIL, else the test cannot see that change):
#   old_else   every core id but 5 gets the shared card (the code before 2026-12-09)
#   no_nak6    no SD_WNAK on core 6
#   no_pf18    CMD18 block requests do not feed the read-ahead
#   pf18_all   CMD18 feeds the read-ahead on every core (not only core 6)
#   silent     the no-card refusal is not counted (the stats would not show it)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
W=${1:?work dir}
mkdir -p "$W"
build() {   # $1 = m65io source, $2 = binary
    gcc -O1 -Wall -Wno-unused-function -Wno-unused-result -DM65IO_SRC="\"$1\"" -o "$2" "$HERE/test_m65io_cards.c"
}
rc=0
run() {     # $1 name, $2 source, $3 expected (PASS|FAIL)
    rm -rf "$W/$1"; mkdir -p "$W/$1"
    build "$2" "$W/$1/t" || { echo "$1: BUILD FAILED"; rc=1; return; }
    out=$("$W/$1/t" "$W/$1" 2>/dev/null | grep -v '^[0-9:.]* m65io:')
    last=$(echo "$out" | tail -1)
    echo "$out" | grep '^FAIL' | sed "s/^/  $1: /"
    case "$last" in "TEST $3"*) echo "$1: $last -- as required";; *) echo "$1: $last -- NOT as required ($3)"; rc=1;; esac
}
run pass "$HERE/m65io.c" PASS
sed 's/^\tcase 0: case 1: case 2: case 3: case 4:$/\tcase 0: case 1: case 2: case 3: case 4: case 6: case 7: case 8: case 9:/' \
    "$HERE/m65io.c" > "$W/c_old_else.c"
sed -i 's/^\t} else if (core == ZXN_CORE_ID) {$/\t} else if (0) {/' "$W/c_old_else.c"
cmp -s "$HERE/m65io.c" "$W/c_old_else.c" && { echo "old_else: sed did not apply"; rc=1; }
run old_else "$W/c_old_else.c" FAIL
sed 's/int zxn = served_core == ZXN_CORE_ID \&\& zxn_ifver >= 1;/int zxn = 0;/' "$HERE/m65io.c" > "$W/c_no_nak6.c"
cmp -s "$HERE/m65io.c" "$W/c_no_nak6.c" && { echo "no_nak6: sed did not apply"; rc=1; }
run no_nak6 "$W/c_no_nak6.c" FAIL
sed 's/static int pf_cmd18 = 1;/static int pf_cmd18 = 0;/; s/pf_cmd18 = getenv("M65IO_NOPF18") == NULL;/pf_cmd18 = 0;/' "$HERE/m65io.c" > "$W/c_no_pf18.c"
cmp -s "$HERE/m65io.c" "$W/c_no_pf18.c" && { echo "no_pf18: sed did not apply"; rc=1; }
run no_pf18 "$W/c_no_pf18.c" FAIL
sed 's/(rc == 18 \&\& pf_cmd18 \&\& served_core == ZXN_CORE_ID)/(rc == 18 \&\& pf_cmd18)/' "$HERE/m65io.c" > "$W/c_pf18_all.c"
cmp -s "$HERE/m65io.c" "$W/c_pf18_all.c" && { echo "pf18_all: sed did not apply"; rc=1; }
run pf18_all "$W/c_pf18_all.c" FAIL
sed 's/^\t\tst.nocard_starts++;$/\t\t;/' "$HERE/m65io.c" > "$W/c_silent.c"
cmp -s "$HERE/m65io.c" "$W/c_silent.c" && { echo "silent: sed did not apply"; rc=1; }
run silent "$W/c_silent.c" FAIL
exit $rc
