/*
 * bridge_sim.c -- LD_PRELOAD model of rk_bridge v4's sector service + a disk consumer, for testing
 * m65io without hardware (apollo-disk, 2026-11-15).
 *
 * m65io opens BRIDGE_SIM_DEV (default /dev/spidev-sim); open/ioctl on that fd are served here:
 * STATUS (0x01, the v4 frame incl. bytes 54-57), SD_PUT 0x10, SD_GET 0x11, SD_WACK 0x12, SD_RERR 0x13,
 * SD_PREF 0x14 (16 slots, tags, busy-slot skip, no validation of an LBA being written), SD_INVAL 0x15,
 * per transfer, as the bridge does at CS rise / per byte.  A consumer thread plays the FPGA side:
 * the IDE engine's disk-2 reads (bit 31) in sequential runs of READ MULTIPLE blocks and random single
 * reads, port A's card reads (no bit 31) interleaved, and disk-2 writes, many of them to sectors that
 * are cached, being prefetched or just read (the stale-copy fault of a read cache).  Every sector read
 * is compared with the expected content (the image file + the consumer's own writes).
 *
 * Env: BRIDGE_SIM_DISK2 (image), BRIDGE_SIM_CARD (card image), BRIDGE_SIM_OPS (default 20000),
 *      BRIDGE_SIM_SEED, BRIDGE_SIM_REPORT (result file), BRIDGE_SIM_BREAK=nowinval|nobusy|stalepf
 *      (negative controls: the bridge model leaves out one protection; the run must then FAIL).
 * Result: "BRIDGE_SIM PASS ..." or "BRIDGE_SIM FAIL ..." in the report file; the process exits.
 * Card-only mode (m65io-evenxfer, 2026-11-15: the MEGA65 / C64 daemon has no disk 2): BRIDGE_SIM_DISK2
 * unset -> every read and write of the consumer goes to the card (bit 31 clear), and at the end the
 * card FILE must equal the consumer's model (the image plus every acknowledged write).
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <linux/spi/spidev.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define NS 16
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static int sim_fd = -1;
static const char *sim_break;
/* bridge state */
static uint8_t slot[NS + 1][512], wbuf[512];
static uint32_t tag[NS];
static int vld[NS], act = NS;          /* act: slot being read (NS = demand) */
static int rd_req, rd_ready, rd_err, wr_req, wr_ack;
static uint32_t lba;
static uint8_t seq, lastcmd, cmds;
static unsigned hits;
/* statistics */
static unsigned long n_tx_only[256], n_rx[256], n_xfer, n_put, n_pref_sect, n_skip, cs_left_low;

static int (*real_open)(const char *, int, ...);
static int (*real_ioctl)(int, unsigned long, ...);

static void hit_check(void)            /* the bridge's tag compare for a pending read */
{
	if (!rd_req || rd_ready || rd_err)
		return;
	for (int i = 0; i < NS; i++)
		if (vld[i] && tag[i] == lba) {
			act = i; rd_ready = 1; hits++;
			return;
		}
}

static int busy(int s)
{
	if (sim_break && !strcmp(sim_break, "nobusy"))
		return 0;
	return act == s && rd_req && rd_ready;
}

static void status_frame(uint8_t *rx, unsigned len)
{
	uint8_t f[80];
	memset(f, 0, sizeof f);
	uint8_t *r = f + 2;
	r[0] = 0x4D; r[1] = 0x65; r[2] = 4;
	r[3] = (rd_req ? 1 : 0) | (rd_ready ? 2 : 0) | (wr_req ? 4 : 0) | 8 | (rd_err ? 0x20 : 0);
	r[4] = seq;
	r[5] = lba >> 24; r[6] = lba >> 16; r[7] = lba >> 8; r[8] = lba;
	r[11] = 0x04; r[12] = 0x00;        /* uart tx free 1024 */
	r[13] = cmds; r[14] = lastcmd;
	r[52] = 3;
	unsigned v = 0;
	for (int i = 0; i < NS; i++) v |= vld[i] << i;
	r[54] = v >> 8; r[55] = v; r[56] = hits >> 8; r[57] = hits; r[58] = act;
	memcpy(rx, f, len < sizeof f ? len : sizeof f);
	if (len > sizeof f) memset(rx + sizeof f, 0, len - sizeof f);
}

static void transfer(const uint8_t *tx, uint8_t *rx, unsigned len)
{
	uint8_t c = len ? tx[0] : 0;
	n_xfer++;
	if (rx) n_rx[c]++; else n_tx_only[c]++;
	uint8_t tmp[65536];
	uint8_t *o = rx ? rx : tmp;
	memset(o, 0, len);
	switch (c) {
	case 0x01: status_frame(o, len); break;
	case 0x10:
		if (len >= 513 && rd_req && !rd_ready && !rd_err) {
			memcpy(slot[NS], tx + 1, 512); act = NS; rd_ready = 1; n_put++;
		}
		break;
	case 0x11:
		if (len > 2) memcpy(o + 2, wbuf, len - 2 < 512 ? len - 2 : 512);
		break;
	case 0x12: if (wr_req) wr_ack = 1; break;
	case 0x13: if (rd_req) rd_err = 1; break;
	case 0x14: {
		if (len < 7) break;
		int s = tx[1] & 15, n = tx[2] > 7 ? 7 : tx[2];
		uint32_t l = (uint32_t)tx[3] << 24 | tx[4] << 16 | tx[5] << 8 | tx[6];
		for (int k = 0; k < n && 7 + 512 * (k + 1) <= (int)len; k++, s = (s + 1) & 15, l++) {
			if (busy(s)) { n_skip++; continue; }
			vld[s] = 0;
			memcpy(slot[s], tx + 7 + 512 * k, 512);
			int writing = wr_req && lba == l;
			if (sim_break && !strcmp(sim_break, "stalepf")) writing = 0;
			if (!writing) { tag[s] = l; vld[s] = 1; }
			n_pref_sect++;
		}
		break; }
	case 0x15: memset(vld, 0, sizeof vld); break;
	default: break;
	}
	hit_check();
}

int open(const char *p, int fl, ...)
{
	if (!real_open) real_open = dlsym(RTLD_NEXT, "open");
	va_list ap; va_start(ap, fl); int mode = va_arg(ap, int); va_end(ap);
	const char *dev = getenv("BRIDGE_SIM_DEV") ? getenv("BRIDGE_SIM_DEV") : "/dev/spidev-sim";
	if (!strcmp(p, dev)) {
		sim_fd = real_open("/dev/null", O_RDWR);
		return sim_fd;
	}
	return real_open(p, fl, mode);
}

int ioctl(int fd, unsigned long req, ...)
{
	if (!real_ioctl) real_ioctl = dlsym(RTLD_NEXT, "ioctl");
	va_list ap; va_start(ap, req); void *arg = va_arg(ap, void *); va_end(ap);
	if (fd != sim_fd || sim_fd < 0)
		return real_ioctl(fd, req, arg);
	if (_IOC_TYPE(req) == SPI_IOC_MAGIC && _IOC_NR(req) == 0) {
		unsigned n = _IOC_SIZE(req) / sizeof(struct spi_ioc_transfer);
		struct spi_ioc_transfer *t = arg;
		unsigned total = 0;
		for (unsigned i = 0; i < n; i++) total += t[i].len;
		if (total > 4096) return -1;             /* spidev bufsiz */
		pthread_mutex_lock(&mu);
		for (unsigned i = 0; i < n; i++)
			if (t[i].cs_change && i == n - 1) {      /* CS would stay low after the message */
				fprintf(stderr, "bridge_sim: cs_change on the last transfer\n");
				cs_left_low++;
			}
		for (unsigned i = 0; i < n; i++)
			transfer((const uint8_t *)(uintptr_t)t[i].tx_buf,
			         t[i].rx_buf ? (uint8_t *)(uintptr_t)t[i].rx_buf : NULL, t[i].len);
		pthread_mutex_unlock(&mu);
		usleep(20 + total / 6);                  /* ~6 bytes/us */
		return 0;
	}
	return 0;                                    /* mode, bits, speed */
}

/* ---------------- consumer ---------------- */
static uint8_t *disk2, *card;
static uint64_t n2, nc;
static int cardonly;                    /* no disk 2: disk2 == card */
static uint8_t *wmap;                    /* disk-2 sectors written by the consumer */
static FILE *rep;
static unsigned long errors, reads, writes;

static void fail(const char *fmt, ...)
{
	va_list ap; va_start(ap, fmt);
	if (errors < 20) { vfprintf(rep, fmt, ap); fflush(rep); }
	va_end(ap);
	errors++;
}

static uint8_t *load(const char *p, uint64_t *n)
{
	int fd = real_open(p, O_RDONLY);
	if (fd < 0) { perror(p); exit(3); }
	struct stat sb; fstat(fd, &sb);
	uint8_t *b = malloc(sb.st_size);
	if (read(fd, b, sb.st_size) != sb.st_size) exit(3);
	close(fd);
	*n = sb.st_size / 512;
	return b;
}

static int wait_flag(int *f, double tmo)
{
	struct timespec t0; clock_gettime(CLOCK_MONOTONIC, &t0);
	for (;;) {
		pthread_mutex_lock(&mu);
		hit_check();
		int v = *f;
		pthread_mutex_unlock(&mu);
		if (v) return 1;
		struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
		if (t.tv_sec - t0.tv_sec + (t.tv_nsec - t0.tv_nsec) * 1e-9 > tmo) return 0;
		usleep(30);
	}
}

static void rd(uint32_t l)             /* one sector: bit 31 = disk 2 */
{
	pthread_mutex_lock(&mu);
	lba = l; seq++; cmds++; lastcmd = 17; rd_ready = rd_err = 0; rd_req = 1;
	hit_check();
	pthread_mutex_unlock(&mu);
	if (!wait_flag(&rd_ready, 5.0)) { fail("read %08x: no answer\n", l); goto out; }
	usleep(40);                          /* the engine moves the sector (the slot stays busy) */
	pthread_mutex_lock(&mu);
	const uint8_t *d = slot[act];
	const uint8_t *e = (l & 0x80000000u) || cardonly ? disk2 + (uint64_t)(l & 0x7fffffff) * 512 : card + (uint64_t)l * 512;
	if (memcmp(d, e, 512))
		fail("read %08x: WRONG DATA from slot %d%s\n", l, act,
		     (l & 0x80000000u) && wmap[l & 0x7fffffff] ? " (a written sector: stale copy)" : "");
	rd_req = 0; rd_ready = 0; act = NS;
	pthread_mutex_unlock(&mu);
	reads++;
out:
	pthread_mutex_lock(&mu); rd_req = 0; rd_ready = 0; pthread_mutex_unlock(&mu);
}

static void wr(uint32_t l, unsigned salt)   /* disk 2 only (the overlay) */
{
	uint8_t d[512];
	for (int i = 0; i < 512; i++) d[i] = (uint8_t)(salt * 7 + i * 13 + (l >> (i & 7)));
	pthread_mutex_lock(&mu);
	memcpy(wbuf, d, 512);
	lba = l; seq++; cmds++; lastcmd = 24; wr_ack = 0; wr_req = 1;
	if (!(sim_break && !strcmp(sim_break, "nowinval")))
		for (int i = 0; i < NS; i++) if (tag[i] == l) vld[i] = 0;
	pthread_mutex_unlock(&mu);
	if (!wait_flag(&wr_ack, 8.0)) fail("write %08x: no ack\n", l);
	else {
		memcpy(disk2 + (uint64_t)(l & 0x7fffffff) * 512, d, 512);
		wmap[l & 0x7fffffff] = 1;
		writes++;
	}
	pthread_mutex_lock(&mu); wr_req = 0; wr_ack = 0; pthread_mutex_unlock(&mu);
	usleep(200);
}

static void *consumer(void *arg)
{
	(void)arg;
	unsigned ops = getenv("BRIDGE_SIM_OPS") ? atoi(getenv("BRIDGE_SIM_OPS")) : 20000;
	srand(getenv("BRIDGE_SIM_SEED") ? atoi(getenv("BRIDGE_SIM_SEED")) : 1);
	sleep(4);                            /* m65io: link check, SD_INVAL, write guard hold time */
	struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
	const uint32_t B = cardonly ? 0 : 0x80000000u;
	uint32_t pos = 4096;
	unsigned done = 0;
	while (done < ops) {
		int r = rand() % 100;
		if (r < 55) {                    /* a sequential run: READ MULTIPLE of 8..256 */
			unsigned n = 8 + rand() % 249;
			if (rand() % 3 == 0) pos = 2048 + rand() % (unsigned)(n2 - 4096);
			for (unsigned k = 0; k < n && pos < n2 - 1; k++) {
				rd(B | pos++);
				if (k % 8 == 7) usleep(rand() % 300);   /* the CPU drains the block */
				if (rand() % 40 == 0)                    /* a write into the stream: */
					wr(B | (pos + rand() % 20), done);   /* ahead (cached / being prefetched) */
				if (rand() % 60 == 0) rd(rand() % (unsigned)nc);   /* port A meanwhile */
				done++;
			}
		} else if (r < 75) {             /* random single reads (directories, bitmaps) */
			rd(B | (2048 + rand() % (unsigned)(n2 - 2048)));
			done++;
		} else if (r < 85) {             /* port A */
			rd(rand() % (unsigned)nc);
			done++;
		} else {                         /* write, then read back soon */
			uint32_t l = 2048 + rand() % (unsigned)(n2 - 4096);
			rd(B | l); rd(B | (l + 1));
			wr(B | l, done);
			rd(B | l); rd(B | (l + 1)); rd(B | (l + 2));
			done += 5;
		}
	}
	clock_gettime(CLOCK_MONOTONIC, &t1);
	if (cardonly) {                      /* the file = the model (image + acknowledged writes) */
		const char *cd = getenv("BRIDGE_SIM_CARD");
		uint64_t nf; uint8_t *f = load(cd, &nf);
		unsigned long bad = 0;
		for (uint64_t k = 0; k < nc && k < nf; k++)
			if (memcmp(f + k * 512, card + k * 512, 512)) bad++;
		if (bad || nf != nc) fail("card file differs from the model in %lu sectors\n", bad);
		else fprintf(rep, "card file = model (%lu writes)\n", writes);
		free(f);
	}
	double dt = t1.tv_sec - t0.tv_sec + (t1.tv_nsec - t0.tv_nsec) * 1e-9;
	fprintf(rep, "BRIDGE_SIM %s reads %lu writes %lu errors %lu hits %u puts %lu pref_sectors %lu "
	        "skips %lu  %.0f reads/s  tx-only: PUT %lu PREF %lu  with rx: PUT %lu PREF %lu STATUS %lu GET %lu\n",
	        (errors || cs_left_low) ? "FAIL" : "PASS", reads, writes, errors, hits, n_put, n_pref_sect, n_skip,
	        reads / dt, n_tx_only[0x10], n_tx_only[0x14], n_rx[0x10], n_rx[0x14], n_rx[0x01], n_rx[0x11]);
	if (cs_left_low) fprintf(rep, "CS left low after %lu messages\n", cs_left_low);
	fclose(rep);
	_exit(errors || cs_left_low ? 1 : 0);
	return NULL;
}

__attribute__((constructor)) static void init(void)
{
	if (!real_open) real_open = dlsym(RTLD_NEXT, "open");
	const char *d2 = getenv("BRIDGE_SIM_DISK2"), *cd = getenv("BRIDGE_SIM_CARD");
	if (!cd) return;
	sim_break = getenv("BRIDGE_SIM_BREAK");
	card = load(cd, &nc);
	if (d2) disk2 = load(d2, &n2);
	else { cardonly = 1; disk2 = card; n2 = nc; }
	wmap = calloc(n2, 1);
	const char *rp = getenv("BRIDGE_SIM_REPORT");
	rep = rp ? fopen(rp, "w") : stderr;
	pthread_t th;
	pthread_create(&th, NULL, consumer, NULL);
}
