/*
 * Milestone 4: act as iBoot for xnu.
 *
 * mkpayload.py already resolved the kernel's chained fixups and built the
 * ADT, so this only has to: find the payload in the ABL ramdisk, copy the
 * segments to phys_base + (vmaddr - virt_base), place the ADT and
 * boot_args behind the kernel, and jump to the entry point with the MMU
 * and caches off, x0 = boot_args (physical).
 */
#include <stdint.h>
#include "board.h"
#include "console.h"
#include "fdt.h"
#include "loader.h"

#define BOOT_LINE_LENGTH	608
#define PAGE_16K		0x4000UL

struct payload_seg {
	uint64_t vmaddr, vmsize, file_off, file_size;
};

struct payload {
	char magic[8];
	uint32_t version, nsegs;
	uint64_t virt_base, entry_va, adt_off, adt_size, kernel_end;
	uint64_t phys_base, mem_size;
	char cmdline[BOOT_LINE_LENGTH];
	struct payload_seg segs[];
};

/* pexpert/pexpert/arm64/boot.h, Revision/Version 2 */
struct boot_video {
	uint64_t v_baseAddr, v_display, v_rowBytes, v_width, v_height, v_depth;
};

struct boot_args {
	uint16_t Revision, Version;
	uint64_t virtBase, physBase, memSize, topOfKernelData;
	struct boot_video Video;
	uint32_t machineType;
	uint64_t deviceTreeP;
	uint32_t deviceTreeLength;
	char CommandLine[BOOT_LINE_LENGTH];
	uint64_t bootFlags, memSizeActual;
};

_Static_assert(__builtin_offsetof(struct payload, segs) == 0x2a8, "payload header layout");
_Static_assert(__builtin_offsetof(struct boot_args, Video) == 40, "boot_args layout");
_Static_assert(__builtin_offsetof(struct boot_args, CommandLine) == 108, "boot_args layout");
_Static_assert(sizeof(struct boot_args) == 736, "boot_args layout");

/* MMU off: everything is Device memory, so copy in aligned 8-byte words. */
static void copy64(uintptr_t dst, uintptr_t src, uint64_t n)
{
	volatile uint64_t *d = (volatile uint64_t *)dst;
	volatile const uint64_t *s = (volatile const uint64_t *)src;
	for (uint64_t i = 0; i < (n + 7) / 8; i++)
		d[i] = s[i];
}

static void zero64(uintptr_t dst, uint64_t n)
{
	volatile uint64_t *d = (volatile uint64_t *)dst;
	for (uint64_t i = 0; i < n / 8; i++)
		d[i] = 0;
}

static int magic_ok(const char *m)
{
	static const char want[] = "SWEETXNU";
	for (int i = 0; i < 8; i++)
		if (m[i] != want[i])
			return 0;
	return 1;
}

typedef void (*xnu_entry_t)(uint64_t boot_args_pa);

#if defined(BOARD_VAYU)
#define NVT_TLMM_NORTH	0x03900000UL
#define NVT_TLMM_SOUTH	0x03D00000UL
#define NVT_PIN_CFG(tile, pin)	((tile) + 0x1000UL * (pin))
#define NVT_PIN_IO(tile, pin)	(NVT_PIN_CFG(tile, pin) + 4)
#define NVT_PIN_RESET	12U
#define NVT_PIN_INT	122U
#define NVT_PIN_VDDIO	100U
#define NVT_SPI_PIN0	55U
#define NVT_SPI_FUNC	1U

static inline uint32_t nvt_rd(uintptr_t pa)
{
	return *(volatile uint32_t *)pa;
}

static inline void nvt_wr(uintptr_t pa, uint32_t v)
{
	__asm__ volatile("dsb sy" ::: "memory");
	*(volatile uint32_t *)pa = v;
	__asm__ volatile("dsb sy" ::: "memory");
}

static void nvt_udelay(uint64_t us)
{
	uint64_t frq, start, end;

	__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(frq));
	__asm__ volatile("isb; mrs %0, cntpct_el0" : "=r"(start));
	end = start + (frq / 1000000ULL) * us;
	for (;;) {
		uint64_t cur;
		__asm__ volatile("isb; mrs %0, cntpct_el0" : "=r"(cur));
		if (cur >= end)
			break;
	}
}

static int nvt_has_word(const char *cmdline, const char *word)
{
	uint64_t n = 0;

	while (word[n] != 0)
		n++;
	for (const char *p = cmdline; *p != 0;) {
		while (*p == ' ')
			p++;
		const char *q = p;
		while (*q != 0 && *q != ' ')
			q++;
		if ((uint64_t)(q - p) == n) {
			uint64_t i = 0;
			while (i < n && p[i] == word[i])
				i++;
			if (i == n)
				return 1;
		}
		p = q;
	}
	return 0;
}

static int nvt_pin_out_high(uintptr_t tile, unsigned pin)
{
	uint32_t cfg = nvt_rd(NVT_PIN_CFG(tile, pin));
	uint32_t io = nvt_rd(NVT_PIN_IO(tile, pin));

	return ((cfg >> 2) & 0xfU) == 0 && ((cfg >> 9) & 1U) != 0 && (io & 2U) != 0;
}

static void nvt_pin_set(uintptr_t tile, unsigned pin, unsigned func, unsigned pull,
			unsigned ma, int output, int high)
{
	uintptr_t cfg_pa = NVT_PIN_CFG(tile, pin);
	uintptr_t io_pa = NVT_PIN_IO(tile, pin);
	uint32_t cfg = nvt_rd(cfg_pa);
	uint32_t newcfg = cfg & ~((0xfU << 2) | 0x3U | (0x7U << 6) | (1U << 9));

	if (output)
		nvt_wr(io_pa, high ? 2U : 0U);
	newcfg |= ((func & 0xfU) << 2) | (pull & 3U) | ((((ma / 2U) - 1U) & 7U) << 6);
	if (output)
		newcfg |= 1U << 9;
	nvt_wr(cfg_pa, newcfg);
}

static void vayu_nvt_qup_setup(const char *cmdline)
{
	int keep, reset_up, vddio_up;
	unsigned i;

	if (!nvt_has_word(cmdline, "nvt_qup=1") && !nvt_has_word(cmdline, "touch_driver=nvt_qup"))
		return;
	keep = !nvt_has_word(cmdline, "nvt_qup_keep_power=0");
	reset_up = nvt_pin_out_high(NVT_TLMM_NORTH, NVT_PIN_RESET);
	vddio_up = nvt_pin_out_high(NVT_TLMM_SOUTH, NVT_PIN_VDDIO);
	if (!(keep && reset_up && vddio_up)) {
		keep = 0;
		nvt_pin_set(NVT_TLMM_SOUTH, NVT_PIN_VDDIO, 0, 0, 2, 1, 1);
		nvt_pin_set(NVT_TLMM_NORTH, NVT_PIN_RESET, 0, 3, 8, 1, 0);
		nvt_pin_set(NVT_TLMM_SOUTH, NVT_PIN_INT, 0, 1, 8, 0, 0);
		nvt_udelay(4000);
	}
	for (i = 0; i < 4; i++)
		nvt_pin_set(NVT_TLMM_SOUTH, NVT_SPI_PIN0 + i, NVT_SPI_FUNC, 1, 6, 0, 0);
	for (i = 0; i < 4; i++) {
		uint32_t cfg = nvt_rd(NVT_PIN_CFG(NVT_TLMM_SOUTH, NVT_SPI_PIN0 + i));
		if (((cfg >> 2) & 0xfU) != NVT_SPI_FUNC) {
			con_str("NVT", "qup17 mux failed");
			return;
		}
	}
	if (!keep) {
		nvt_pin_set(NVT_TLMM_NORTH, NVT_PIN_RESET, 0, 3, 8, 1, 1);
		nvt_udelay(10000);
	}
	con_str("NVT", keep ? "qup17 muxed (power kept)" : "qup17 muxed + reset released");
}

#define BT_TLMM_EAST		0x03500000UL
#define BT_GCC_VOTE		0x00152014UL
#define BT_GCC_S3_HALT		0x0011E4D4UL
#define BT_GCC_S3_CMD		0x0011E4D8UL
#define BT_GCC_S3_CFG		0x0011E4DCUL
#define BT_GCC_S3_M		0x0011E4E0UL
#define BT_GCC_S3_N		0x0011E4E4UL
#define BT_GCC_S3_D		0x0011E4E8UL

static void vayu_bt_qup_setup(const char *cmdline)
{
	uint32_t vote, halt;
	unsigned i;

	/* Audio QUAT_MI2S pins (GPIO 137-140 in TLMM_SOUTH, func 1 = qua_mi2s)
	 * + WCD934x codec active-low reset (GPIO 143 in TLMM_SOUTH, drive high). */
	if (nvt_has_word(cmdline, "vayu_audio27=1")) {
		for (i = 137; i <= 140; i++)
			nvt_pin_set(NVT_TLMM_SOUTH, i, 1, 0, 8, 0, 0);
		nvt_pin_set(NVT_TLMM_SOUTH, 143, 0, 0, 2, 1, 1);
		con_str("AUD", "qua_mi2s gpio137-140 + wcd rst gpio143 high");
	}

	if (!nvt_has_word(cmdline, "vayu_bt27=1"))
		return;
	/* GPIO 43=CTS (no pull), 44=RTS (pull-down), 45=TX (no pull), 46=RX (pull-up); func 1 = qup13 */
	nvt_pin_set(BT_TLMM_EAST, 43, 1, 0, 2, 0, 0);
	nvt_pin_set(BT_TLMM_EAST, 44, 1, 1, 2, 0, 0);
	nvt_pin_set(BT_TLMM_EAST, 45, 1, 0, 2, 0, 0);
	nvt_pin_set(BT_TLMM_EAST, 46, 1, 3, 2, 0, 0);

	/* Program SE3 RCG to 7,372,800 Hz (GPLL0_EVEN 300 MHz, dual-edge M=384, N=15625) so both 2400 & 115200 baud work */
	nvt_wr(BT_GCC_S3_M, 384U);
	nvt_wr(BT_GCC_S3_N, (~(15625U - 384U)) & 0xFFFFU);
	nvt_wr(BT_GCC_S3_D, (~15625U) & 0xFFFFU);
	nvt_wr(BT_GCC_S3_CFG, (6U << 8) | (2U << 12));
	nvt_wr(BT_GCC_S3_CMD, nvt_rd(BT_GCC_S3_CMD) | 1U);
	for (i = 0; i < 50; i++) {
		if (!(nvt_rd(BT_GCC_S3_CMD) & 1U))
			break;
		nvt_udelay(20);
	}

	/* Enable QUP wrapper 2 s_ahb (bit 1), m_ahb (bit 2), and SE3 (bit 7) */
	vote = nvt_rd(BT_GCC_VOTE);
	nvt_wr(BT_GCC_VOTE, vote | (1U << 1) | (1U << 2) | (1U << 7));
	for (i = 0; i < 50; i++) {
		nvt_udelay(100);
		halt = nvt_rd(BT_GCC_S3_HALT);
		if (!(halt & (1U << 31)))
			break;
	}
	con_str("BT", (halt & (1U << 31)) ? "qup13 muxed (se3 clk still off)" : "qup13 + 7.37MHz se3 clk ON");
}
#endif

/* Bytes a payload takes in the ramdisk: up to the end of its last segment or its ADT. */
static uint64_t payload_span(const struct payload *p)
{
	uint64_t end = p->adt_off + p->adt_size;
	for (uint32_t i = 0; i < p->nsegs; i++) {
		uint64_t e = p->segs[i].file_off + p->segs[i].file_size;
		if (e > end)
			end = e;
	}
	return end;
}

/* The n-th payload in [rd_start, rd_end), or 0. */
static uint64_t payload_at(uint64_t rd_start, uint64_t rd_end, int n)
{
	uint64_t at = rd_start;
	for (int k = 0;; k++) {
		if (at + sizeof(struct payload) > rd_end)
			return 0;
		const struct payload *p = (const struct payload *)at;
		if (!magic_ok(p->magic) || p->version != 1 || p->nsegs > 64)
			return 0;
		if (k == n)
			return at;
		/* mktripleboot.py aligns each payload offset relative to the ramdisk.
		 * ABL's initrd-start is not guaranteed to have the same alignment, so
		 * align the offset, then add the ramdisk base back. */
		uint64_t offset = at - rd_start;
		offset = (offset + payload_span(p) + 0xfff) & ~0xfffUL;
		at = rd_start + offset;
	}
}

int loader_count(uintptr_t dtb)
{
	uint64_t rd_start, rd_end;
	if (!fdt_chosen_u64(dtb, "linux,initrd-start", &rd_start) ||
	    !fdt_chosen_u64(dtb, "linux,initrd-end", &rd_end))
		return 0;
	int n = 0;
	while (n < 8 && payload_at(rd_start, rd_end, n))
		n++;
	return n;
}

const char *loader_boot(uintptr_t dtb)
{
	return loader_boot_n(dtb, 0);
}

const char *loader_boot_n(uintptr_t dtb, int n)
{
	uint64_t rd_start, rd_end;

	if (!fdt_chosen_u64(dtb, "linux,initrd-start", &rd_start) ||
	    !fdt_chosen_u64(dtb, "linux,initrd-end", &rd_end))
		return "no initrd in /chosen";
	con_hex2("INITRD", "lo=", rd_start, "hi=", rd_end);

	uint64_t pay = payload_at(rd_start, rd_end, n);
	if (pay == 0)
		return n == 0 ? "no SWEETXNU payload" : "no such SWEETXNU payload";
	const struct payload *p = (const struct payload *)pay;
	if (p->version != 1 || (p->adt_off & 7) || (pay & 7))
		return "bad payload header";
	/* the payload's own offsets are from its start; the overlap check below covers the whole ramdisk */
	uint64_t base = pay;

	uint64_t pa_of_va_base = p->phys_base - p->virt_base;	/* pa = va + this */
	con_hex2("PHYS", "base=", p->phys_base, "size=", p->mem_size);
	con_hex("VIRT", p->virt_base);
	con_hex("ENTRY", p->entry_va);

	/* The payload must not overlap where the kernel goes. */
	if (rd_end > p->phys_base && rd_start < p->phys_base + p->mem_size)
		return "ramdisk overlaps kernel memory";

	for (uint32_t i = 0; i < p->nsegs; i++) {
		const struct payload_seg *s = &p->segs[i];
		uintptr_t dst = s->vmaddr + pa_of_va_base;
		copy64(dst, base + s->file_off, s->file_size);
		if (s->vmsize > s->file_size)
			zero64(dst + ((s->file_size + 7) & ~7UL), s->vmsize - ((s->file_size + 7) & ~7UL));
	}
	con_hex2("SEGS", "n=", p->nsegs, "end=", p->kernel_end + pa_of_va_base);

	/* ADT, then boot_args, behind the kernel; everything below topOfKernelData is ours. */
	uintptr_t adt_pa = p->kernel_end + pa_of_va_base;
	copy64(adt_pa, base + p->adt_off, p->adt_size);
	uintptr_t ba_pa = (adt_pa + p->adt_size + PAGE_16K - 1) & ~(PAGE_16K - 1);
	uintptr_t top = ba_pa + PAGE_16K;

	zero64(ba_pa, PAGE_16K);
	volatile struct boot_args *ba = (volatile struct boot_args *)ba_pa;
	ba->Revision = 2;
	ba->Version = 2;
	ba->virtBase = p->virt_base;
	ba->physBase = p->phys_base;
	ba->memSize = p->mem_size;
	ba->topOfKernelData = top;
	ba->Video.v_baseAddr = FB_BASE;
	ba->Video.v_display = 1;
	ba->Video.v_rowBytes = FB_STRIDE;
	ba->Video.v_width = FB_W;
	ba->Video.v_height = FB_H;
	ba->Video.v_depth = 32;
	ba->deviceTreeP = adt_pa - pa_of_va_base;	/* xnu reads it with the MMU on: a VA */
	ba->deviceTreeLength = (uint32_t)p->adt_size;
	for (int i = 0; i < BOOT_LINE_LENGTH; i++)
		ba->CommandLine[i] = p->cmdline[i];
	ba->memSizeActual = p->mem_size;
	con_hex2("BOOTARG", "pa=", ba_pa, "top=", top);

#if defined(BOARD_VAYU)
	vayu_nvt_qup_setup(p->cmdline);
	vayu_bt_qup_setup(p->cmdline);
#endif

	uintptr_t entry_pa = p->entry_va + pa_of_va_base;
	con_hex("JUMP", entry_pa);
	con_str("XNU", "jumping (fbcon clears screen)");

	/* Everything was written with the MMU and caches off; drop any stale I-cache lines too. */
	__asm__ volatile("dsb sy; ic iallu; dsb sy; isb" ::: "memory");
	((xnu_entry_t)entry_pa)(ba_pa);
	return "xnu returned";
}
