/*
 * spibench.c -- time spidev transactions to rk_bridge (apollo-disk, 2026-11-15): is the sector
 * traffic limited by SCK or by the receive DMA's burst size (odd lengths -> burst 1)?
 * Every transaction is a STATUS command (0x01, read-only for the bridge: any length is harmless);
 * runs beside m65io (the kernel serialises the ioctls; best while the Amiga is idle).
 *   spibench [-d /dev/spidev3.0] [-s hz] [-n count] [-c cmd]
 * -c: the command byte (default 0x01 = rk_bridge STATUS).  Only for a bus whose slave treats that byte
 *     as read-only, or with no slave behind it (e.g. /dev/spidev0.0 = hdd_spi while a core without it
 *     is loaded); the timing is the driver's and the controller's, not the slave's.
 * Prints, per case, us per ioctl and the effective rate of the bytes.
 * Build: gcc -O2 -Wall -o spibench spibench.c
 */
#include <fcntl.h>
#include <linux/spi/spidev.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

static double now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec * 1e-9;
}

int main(int argc, char **argv)
{
	const char *dev = "/dev/spidev3.0";
	uint32_t hz = 50000000;
	int n = 500, o, cmd = 0x01;
	while ((o = getopt(argc, argv, "d:s:n:c:")) != -1)
		switch (o) {
		case 'd': dev = optarg; break;
		case 's': hz = strtoul(optarg, NULL, 0); break;
		case 'n': n = atoi(optarg); break;
		case 'c': cmd = strtoul(optarg, NULL, 0); break;
		default: fprintf(stderr, "usage: spibench [-d dev] [-s hz] [-n count] [-c cmd]\n"); return 2;
		}
	int fd = open(dev, O_RDWR);
	if (fd < 0) { perror(dev); return 1; }
	static uint8_t tx[4096], rx[4096];
	memset(tx, 0, sizeof tx);
	tx[0] = (uint8_t)cmd;
	struct { unsigned len; int rx; const char *what; } c[] = {
		{ 24, 1, "STATUS poll (PIO)" },
		{ 513, 1, "513 rx  (SD_PUT today)" },
		{ 513, 0, "513 tx-only (SD_PUT new)" },
		{ 514, 1, "514 rx  (SD_GET today: burst 2)" },
		{ 520, 1, "520 rx  (SD_GET new)" },
		{ 3587, 1, "3587 rx  (hddsrv GET x7: odd)" },
		{ 3586, 0, "3586 tx-only (hddsrv PUT x7)" },
		{ 3591, 1, "3591 rx  (SD_PREF x7 today: burst 1)" },
		{ 3592, 1, "3592 rx  (even: burst 8)" },
		{ 3591, 0, "3591 tx-only (SD_PREF x7 new)" },
		{ 4096, 0, "4096 tx-only" },
	};
	printf("%s at %u Hz requested, command 0x%02x, %d transactions per case\n", dev, hz, cmd, n);
	for (unsigned k = 0; k < sizeof c / sizeof c[0]; k++) {
		struct spi_ioc_transfer t;
		memset(&t, 0, sizeof t);
		t.tx_buf = (unsigned long)tx;
		t.rx_buf = c[k].rx ? (unsigned long)rx : 0;
		t.len = c[k].len;
		t.speed_hz = hz;
		t.bits_per_word = 8;
		double t0 = now();
		for (int i = 0; i < n; i++)
			if (ioctl(fd, SPI_IOC_MESSAGE(1), &t) < 0) { perror("ioctl"); return 1; }
		double us = (now() - t0) / n * 1e6;
		printf("%-40s %8.1f us/ioctl  %6.1f Mbit/s incl. overhead\n", c[k].what, us,
		       c[k].len * 8 / us);
	}
	return 0;
}
