/*
 * test_m65io_cards.c -- which card m65io serves to which core id (host test, runs on the PC).
 *
 * m65io.c is compiled into this file with a simulated rk_bridge behind the SPI ioctl (every other
 * ioctl goes to the kernel).  The tests drive serve_for_core() / serve_sd() / prefetch_step() with
 * STATUS frames as the bridge would report them and check what reaches the bridge and the images:
 *   T1 core 6 reads its image file           T2 core 6 writes land in its image (acked)
 *   T3 core 6 write past the image end: refused with SD_WNAK, nothing written
 *   T4 core 6 read past the end: read error  T5 core 6 without an image: no card
 *   T6 an unknown core id (9): no card -- reads 0x13, writes neither acked nor written nor NAKed; the
 *      refusal is counted (nocard_starts / nocard_rd / nocard_wr in the stats)
 *   T7 core 1 (MEGA65): the shared card, read + write; a write past its end acked and dropped
 *   T8 core 5 (X16) with M65_X16_IMAGE: its image, unchanged
 *   T9 core 6, CMD18 block requests: the read-ahead sends SD_PREF (M65IO_NOPF18: none)
 *   T10 core 1, command byte 18: no read-ahead (as before 2026-12-09)
 * Build / run: rockchip/test_m65io_cards.sh (pass + the controls, which must FAIL).
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/ethtool.h>
#include <linux/fs.h>
#include <linux/if_packet.h>
#include <linux/sockios.h>
#include <net/if.h>
#include <linux/spi/spidev.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define MOCK_SPI_FD 1000
int mock_ioctl(int fd, unsigned long req, ...);
#define ioctl mock_ioctl
#define main m65io_main
#include M65IO_SRC
#undef main
#undef ioctl

/* ---- the simulated bridge */
static struct {
	int core, magic, ifver;          /* STATUS 52, 64, 65 */
	uint8_t wbuf[512];               /* the captured write block (SD_GET) */
	uint8_t last_put[512];           /* data of the last SD_PUT */
	uint32_t last_put_lba;
	int puts, errs, acks, naks, prefs, invals;
	struct bstat cur;                /* the request the bridge shows in its STATUS frames */
} br;

int mock_ioctl(int fd, unsigned long req, ...)
{
	va_list ap;
	va_start(ap, req);
	void *arg = va_arg(ap, void *);
	va_end(ap);
	if (fd != MOCK_SPI_FD)
		return ioctl(fd, req, arg);
	struct spi_ioc_transfer *t = arg;
	const uint8_t *tx = (const uint8_t *)(uintptr_t)t->tx_buf;
	uint8_t *rx = (uint8_t *)(uintptr_t)t->rx_buf;
	if (rx)
		memset(rx, 0, t->len);
	switch (tx[0]) {
	case 0x01:                               /* STATUS (idle bridge, v4) */
		if (rx && t->len > 4) {
			uint8_t *r = rx + 2;
			r[0] = 0x4D; r[1] = 0x65; r[2] = 4;
			r[3] = br.cur.flags; r[4] = br.cur.seq;
			r[5] = br.cur.lba >> 24; r[6] = br.cur.lba >> 16; r[7] = br.cur.lba >> 8; r[8] = br.cur.lba;
			r[13] = br.cur.sdcmds; r[14] = br.cur.lastcmd;
			if (t->len > 2 + 52) r[52] = br.core;
			if (t->len > 2 + 65) { r[64] = br.magic; r[65] = br.ifver; }
		}
		break;
	case 0x10: br.puts++; memcpy(br.last_put, tx + 1, 512); break;
	case 0x11: if (rx) memcpy(rx + 2, br.wbuf, 512); break;
	case 0x12: br.acks++; break;
	case 0x13: br.errs++; break;
	case 0x14: br.prefs++; break;
	case 0x15: br.invals++; break;
	case 0x16: br.naks++; break;
	}
	return 0;
}

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL %s:%d ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static char dir[512];

static void mkimage(const char *name, unsigned sectors, uint8_t tag)
{
	char p[600];
	snprintf(p, sizeof p, "%s/%s", dir, name);
	FILE *f = fopen(p, "wb");
	for (unsigned s = 0; s < sectors; s++) {
		uint8_t b[512];
		memset(b, tag, 512);
		b[0] = s & 0xFF; b[1] = s >> 8;
		fwrite(b, 1, 512, f);
	}
	fclose(f);
}

static int sector_is(const char *name, unsigned lba, const uint8_t *want)
{
	char p[600];
	uint8_t b[512];
	snprintf(p, sizeof p, "%s/%s", dir, name);
	int fd = open(p, O_RDONLY);
	int ok = fd >= 0 && pread(fd, b, 512, (off_t)lba * 512) == 512 && !memcmp(b, want, 512);
	if (fd >= 0) close(fd);
	return ok;
}

static void reset_counts(void)
{
	br.puts = br.errs = br.acks = br.naks = br.prefs = br.invals = 0;
}

static void use_core(int core, int magic, int ifver)
{
	br.core = core; br.magic = magic; br.ifver = ifver;
	memset(&br.cur, 0, sizeof br.cur);
	serve_for_core(bridge_core_id(), 1);
	served_seq = impl_seq = -1;
	reset_counts();
}

static struct bstat rd_req(uint32_t lba, uint8_t seq, uint8_t cmd)
{
	struct bstat b = { .ok = 1, .ver = 4, .flags = 0x01, .seq = seq, .lba = lba, .lastcmd = cmd, .sdcmds = seq };
	br.cur = b;
	return b;
}

static struct bstat wr_req(uint32_t lba, uint8_t seq)
{
	struct bstat b = { .ok = 1, .ver = 4, .flags = 0x04, .seq = seq, .lba = lba, .lastcmd = 24, .sdcmds = seq };
	br.cur = b;
	return b;
}

int main(int argc, char **argv)
{
	(void)argc;
	snprintf(dir, sizeof dir, "%s", argv[1]);
	mkimage("main.img", 64, 0x11);      /* the shared card */
	mkimage("x16.img", 32, 0x55);
	mkimage("zxn.img", 16, 0x66);
	char p[600];
	setvbuf(stdout, NULL, _IOLBF, 0);

	spi_fd = MOCK_SPI_FD;
	snprintf(p, sizeof p, "%s/main.img", dir);
	img_fd = open(p, O_RDWR);
	img_sectors = 64;
	img_fd_main = img_fd; img_sectors_main = 64; img_name_main = strdup(p);
	snprintf(p, sizeof p, "%s/x16.img", dir);
	x16_image = strdup(p);
	snprintf(p, sizeof p, "%s/zxn.img", dir);
	zxn_image = strdup(p);
	pf_on = 1;
	good_run = 1000;
	link_event_t = now() - 100.0;       /* link verified, not on probation */

	uint8_t w[512];
	struct bstat b;

	/* T1 core 6 reads its image */
	use_core(6, 'N', 1);
	b = rd_req(3, 1, 17);
	serve_sd(&b);
	CHECK(br.puts == 1 && br.last_put[0] == 3 && br.last_put[5] == 0x66, "T1 core 6 read sector 3 of its image (puts %d, byte %02x)", br.puts, br.last_put[5]);

	/* T2 core 6 write */
	memset(w, 0xA7, 512); w[510] = 0x55; w[511] = 0xAA;
	memcpy(br.wbuf, w, 512);
	b = wr_req(9, 2);
	serve_sd(&b);
	CHECK(br.acks == 1 && sector_is("zxn.img", 9, w), "T2 core 6 write acked and in the image (acks %d)", br.acks);
	CHECK(sector_is("main.img", 9, (uint8_t[512]){0}) == 0, "T2 shared card untouched");

	/* T3 core 6 write past the end */
	reset_counts();
	b = wr_req(16, 3);
	serve_sd(&b);
	CHECK(br.acks == 0 && br.naks == 1, "T3 core 6 write past the end: NAK, no ack (acks %d naks %d)", br.acks, br.naks);

	/* T4 core 6 read past the end */
	reset_counts();
	b = rd_req(16, 4, 17);
	serve_sd(&b);
	CHECK(br.errs == 1 && br.puts == 0, "T4 core 6 read past the end: read error (errs %d puts %d)", br.errs, br.puts);

	/* T6 an unknown core id: no card */
	unsigned long ns0 = st.nocard_starts, nr0 = st.nocard_rd, nw0 = st.nocard_wr;
	use_core(9, 0, 0);
	b = rd_req(0, 5, 17);
	serve_sd(&b);
	CHECK(br.errs == 1 && br.puts == 0, "T6 unknown core: read answered with a read error (errs %d puts %d)", br.errs, br.puts);
	{
		uint8_t before[512], m[512];
		int fd = open(img_name_main, O_RDONLY);
		pread(fd, before, 512, 5 * 512);
		memset(w, 0xC3, 512);
		memcpy(br.wbuf, w, 512);
		b = wr_req(5, 6);
		serve_sd(&b);
		pread(fd, m, 512, 5 * 512);
		close(fd);
		CHECK(br.acks == 0 && br.naks == 0 && !memcmp(before, m, 512),
		      "T6 unknown core: write not acked, not NAKed, shared card unchanged (acks %d naks %d)", br.acks, br.naks);
	}
	CHECK(st.nocard_starts == ns0 + 1 && st.nocard_rd == nr0 + 1 && st.nocard_wr == nw0 + 1,
	      "T6 unknown core: refusal visible in the stats (nocard_starts +%lu, nocard_rd +%lu, nocard_wr +%lu)",
	      st.nocard_starts - ns0, st.nocard_rd - nr0, st.nocard_wr - nw0);

	/* T7 core 1: the shared card */
	use_core(1, 0, 0);
	b = rd_req(7, 7, 17);
	serve_sd(&b);
	CHECK(br.puts == 1 && br.last_put[0] == 7 && br.last_put[5] == 0x11, "T7 core 1 reads the shared card (byte %02x)", br.last_put[5]);
	memset(w, 0x3C, 512);
	memcpy(br.wbuf, w, 512);
	b = wr_req(12, 8);
	serve_sd(&b);
	CHECK(br.acks == 1 && sector_is("main.img", 12, w), "T7 core 1 write lands on the shared card");
	reset_counts();
	b = wr_req(64, 9);
	serve_sd(&b);
	CHECK(br.acks == 1 && br.naks == 0, "T7 core 1 write past the end: acked and dropped as before (acks %d)", br.acks);

	/* T8 core 5: its image */
	use_core(5, 'X', 4);
	b = rd_req(2, 10, 17);
	serve_sd(&b);
	CHECK(br.puts == 1 && br.last_put[5] == 0x55, "T8 core 5 reads its X16 image (byte %02x)", br.last_put[5]);

	/* T9 core 6, CMD18: read-ahead */
	use_core(6, 'N', 1);
	for (uint32_t l = 1; l <= 3; l++) {
		b = rd_req(l, 10 + l, 18);
		serve_sd(&b);
		b.flags = 0x02;              /* answered */
		prefetch_step(&b);
	}
	CHECK(br.prefs > 0, "T9 CMD18 block requests start the read-ahead (prefs %d)", br.prefs);

	/* T10 core 1, command byte 18 (the MEGA65's emulator answers CMD18 illegal): no read-ahead, as before */
	use_core(1, 0, 0);
	for (uint32_t l = 20; l <= 22; l++) {
		b = rd_req(l, 30 + l, 18);
		b.flags = 0x02;
		br.cur = b;
		prefetch_step(&b);
	}
	CHECK(br.prefs == 0, "T10 core 1: command 18 starts no read-ahead (prefs %d)", br.prefs);

	/* T5 core 6 without an image (last: it changes zxn_image) */
	close(img_fd_zxn);
	img_fd_zxn = -1;
	zxn_image = "/nonexistent/zxn.img";
	use_core(6, 'N', 1);
	b = rd_req(0, 20, 17);
	serve_sd(&b);
	CHECK(br.errs == 1 && br.puts == 0 && img_sectors == 0, "T5 core 6 without an image: no card (errs %d)", br.errs);

	printf("%s (%d failed checks)\n", fails ? "TEST FAIL" : "TEST PASS", fails);
	return fails ? 1 : 0;
}
