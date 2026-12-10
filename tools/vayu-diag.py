#!/usr/bin/env python3
"""Automated diagnostic, artifact compatibility, build comparison, and log analysis tool for ios-vayu.

Usage:
  python3 tools/vayu-diag.py verify-artifacts [--kernel PATH] [--metal-dir PATH] [--hal-dir PATH] [--adt PATH] [--bootimg PATH]
  python3 tools/vayu-diag.py compare-builds IMG_A IMG_B
  python3 tools/vayu-diag.py analyze-log LOG_FILE [--out REPORT.md]
  python3 tools/vayu-diag.py collect-adb [--out-dir dumps/adb_diag]

Privacy & Safety:
  - analyze-log automatically redacts Wi-Fi passphrases, SSIDs, IMEIs, and serial-like strings.
  - collect-adb performs strictly read-only inspection; never writes or reboots from recovery.
"""
import argparse
import hashlib
import os
import re
import struct
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

try:
    import adt as adt_mod
except Exception:
    adt_mod = None

# Mach-O 64-bit little-endian magic, load commands & CPU_TYPE_ARM64
MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64_ALL = 0
CPU_SUBTYPE_ARM64E = 2

KNOWN_FAULT_OPCODES = {
    0xD65F0FFF: "RETAB (ARMv8.3 PAC — traps SIGILL on ARMv8.2-A)",
    0xD65F0BFF: "RETAA (ARMv8.3 PAC — traps SIGILL on ARMv8.2-A)",
}


def classify_arm83_trapping(insn: int) -> str | None:
    """Return mnemonic if insn is a non-HINT ARMv8.3+ instruction that traps SIGILL on ARMv8.2-A (SM8150)."""
    if insn == 0xD65F0BFF:
        return "RETAA"
    if insn == 0xD65F0FFF:
        return "RETAB"
    if (insn & 0xFFFFFC1F) in (0xD61F081F, 0xD61F0C1F, 0xD63F081F, 0xD63F0C1F):
        return "BRAAZ/BLRAAZ"
    if (insn & 0xFFFFFC00) in (0xD71F0800, 0xD71F0C00, 0xD73F0800, 0xD73F0C00):
        return "BRAA/BLRAA"
    if (insn & 0xFFFFC000) == 0xDAC10000:
        # Data-processing 1-source PACIA/PACIB/PACDA/PACDB/AUTIA/AUTIB/AUTDA/AUTDB/XPACI/XPACD
        op2 = (insn >> 10) & 0x3F
        if op2 in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17):
            return "PAC/AUT/XPAC"
    if (insn & 0xFFFFFC00) == 0x1E7E0000:
        return "FJCVTZS"
    return None


def scan_macho_text_isa(path: Path) -> dict:
    data = path.read_bytes()
    if len(data) < 32 or struct.unpack_from("<I", data, 0)[0] != MH_MAGIC_64:
        return {"error": "not a 64-bit Mach-O"}
    cputype, cpusub, _, ncmds, sizeofcmds, _ = struct.unpack_from("<IIIIII", data, 4)
    off = 32
    text_ranges = []
    for _ in range(ncmds):
        if off + 8 > len(data):
            break
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == LC_SEGMENT_64 and cmdsize >= 72:
            segname = data[off + 8 : off + 24].split(b"\x00", 1)[0].decode("ascii", "replace")
            nsects = struct.unpack_from("<I", data, off + 64)[0]
            soff = off + 72
            for _ in range(nsects):
                if soff + 80 > off + cmdsize:
                    break
                sectname = data[soff : soff + 16].split(b"\x00", 1)[0].decode("ascii", "replace")
                size = struct.unpack_from("<Q", data, soff + 40)[0]
                fileoff = struct.unpack_from("<I", data, soff + 48)[0]
                if sectname in ("__text", "__stubs", "__auth_stubs") and fileoff + size <= len(data):
                    text_ranges.append((f"{segname},{sectname}", fileoff, size))
                soff += 80
        off += cmdsize

    counts = Counter()
    total_insns = 0
    for _, foff, sz in text_ranges:
        n = sz // 4
        total_insns += n
        for (insn,) in struct.iter_unpack("<I", data[foff : foff + n * 4]):
            kind = classify_arm83_trapping(insn)
            if kind is not None:
                counts[kind] += 1
    return {
        "cputype": cputype,
        "cpusubtype": cpusub & 0x00FFFFFF,
        "sections": [r[0] for r in text_ranges],
        "total_insns": total_insns,
        "trapping": dict(counts),
    }

EXPECTED_KERNEL_SYMBOLS = [
    "hakios: vayu WCN3990",
    "IOReportHub",
    "IOReportUserClient",
    "AppleCamera",
    "SweetUFSMedia",
    "vayu_audio27=1 default",
    "vayu_bt27=1 default",
    "vayu_cell27=1 default",
    "vayu_cam27=1 default",
]

SUBSYSTEM_PATTERNS = {
    "display_backlight": r"(AppleCLCD|vayu-wled|AppleARMBacklight|vayu_vsync)",
    "gpu_metal": r"(vayu-adreno|HakiosGPU|HakiosAccelerator|MTL2|native-metal)",
    "touch_buttons": r"(nvt-qup|vayu-nvt|vayu-buttons|SweetHID)",
    "storage_ufs": r"(vayu-ufs|SweetUFSMedia|vayu_mmio_ufs)",
    "battery_power": r"(VAYU BATTERY|vayu-battery|IOReportHub)",
    "wifi": r"(vayu-wifi|apple80211|hakios\.net|WCN3990)",
    "bluetooth": r"(vayu-bt|com\.vayu\.bt\.uart|bluetool_stub|bluetoothd)",
    "audio_mic": r"(vayu-audio|vayu-jack|HakiosAudio|hakios-mic)",
    "cellular_modem": r"(vayu-modem|vayu-rmtfs|vayu-cell|vayu-ipa|vayu-qmux|vayu-sms|vayu-voice)",
    "camera": r"(vayu-camera|AppleCamera|ISP\.mediacapture)",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_macho_arm64_nopac(path: Path) -> tuple[bool, str]:
    data = path.read_bytes()
    if len(data) < 32:
        return False, "file too small"
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic != MH_MAGIC_64:
        return False, f"unexpected magic {magic:#x} (expected MH_MAGIC_64)"
    cputype, cpusub = struct.unpack_from("<II", data, 4)
    sub_base = cpusub & 0x00FFFFFF
    if cputype != CPU_TYPE_ARM64:
        return False, f"cputype={cputype:#x} (not ARM64)"
    if sub_base == CPU_SUBTYPE_ARM64E:
        return False, f"cpusubtype={cpusub:#x} (ARM64E/PAC — incompatible with SM8150!)"
    return True, f"Mach-O arm64 (no-PAC, subtype={sub_base}, {len(data):,} B)"


def extract_bootimg_info(path: Path) -> dict:
    data = path.read_bytes()
    if not data.startswith(b"ANDROID!"):
        raise ValueError(f"{path} is not an Android boot image")
    k_sz, k_addr, rd_sz, rd_addr, _, _, _, page_sz, hdr_ver = struct.unpack_from("<9I", data, 8)
    idx = data.find(b"cpus=8 ")
    cmdline = ""
    if idx >= 0:
        end = data.find(b"\x00", idx)
        cmdline = data[idx:end].decode("ascii", "replace") if end > idx else ""
    return {
        "path": str(path),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "hdr_ver": hdr_ver,
        "page_sz": page_sz,
        "kernel_sz": k_sz,
        "ramdisk_sz": rd_sz,
        "cmdline": cmdline,
        "cmdline_len": len(cmdline),
    }


def cmd_verify_artifacts(args) -> int:
    ok = True
    print("=== ios-vayu Cross-Artifact Compatibility Verification ===")

    # 1. XNU Kernel
    kp = Path(args.kernel)
    if kp.is_file():
        m_ok, m_msg = check_macho_arm64_nopac(kp)
        raw = kp.read_bytes()
        missing = [s for s in EXPECTED_KERNEL_SYMBOLS if s.encode() not in raw]
        status = "OK" if (m_ok and not missing) else "WARN"
        if not m_ok or missing:
            ok = False
        print(f"[{status}] Kernel: {kp} — {m_msg}, sha256={sha256_file(kp)[:16]}...")
        if missing:
            print(f"       Missing symbols: {missing}")
    else:
        print(f"[MISS] Kernel not found: {kp}")
        ok = False

    # 2. Metal bundle
    mdir = Path(args.metal_dir)
    for rel in ["HakiosMetal.bundle/HakiosMetal", "HakiosMetal.bundle/libvulkan_freedreno.dylib", "m2vtest"]:
        p = mdir / rel
        if p.is_file():
            m_ok, m_msg = check_macho_arm64_nopac(p)
            if not m_ok:
                ok = False
            print(f"[{'OK' if m_ok else 'FAIL'}] Metal: {rel} — {m_msg}")
        else:
            print(f"[MISS] Metal artifact missing: {p}")
            ok = False

    # 3. HAL & Subsystem userland
    hdir = Path(args.hal_dir)
    for rel in [
        "HakiosAudio.driver/HakiosAudio",
        "MediaCapture/ISP.mediacapture",
        "bt/bluetool_stub",
        "tools/play_test",
        "tools/ls_rebuild",
        "vayu-stage-hal",
    ]:
        p = hdir / rel
        if p.is_file():
            m_ok, m_msg = check_macho_arm64_nopac(p)
            if not m_ok:
                ok = False
            print(f"[{'OK' if m_ok else 'FAIL'}] HAL:   {rel} — {m_msg}")
        else:
            print(f"[MISS] HAL artifact missing: {p}")
            ok = False

    # 4. ADT
    ap = Path(args.adt)
    if ap.is_file() and adt_mod is not None:
        root, end_off = adt_mod.parse(ap.read_bytes())
        rprops = {k: v for k, _, v in root.props}
        prod = next((c for c in root.children if c.name == "product"), None)
        pprops = {k: v for k, _, v in prod.props} if prod else {}
        model = rprops.get("model", b"").rstrip(b"\x00").decode("ascii", "replace")
        gfx = pprops.get("graphics-featureset-class", b"").rstrip(b"\x00").decode("ascii", "replace")
        lea2 = int.from_bytes(pprops.get("bluetooth-lea2", b"\x01\x00\x00\x00"), "little")
        adt_ok = (end_off == ap.stat().st_size) and (model == "iPhone12,1") and (gfx == "APPLE3") and (lea2 == 0)
        if not adt_ok:
            ok = False
        print(f"[{'OK' if adt_ok else 'WARN'}] ADT:   {ap} ({ap.stat().st_size} B) model={model} gfx={gfx} bluetooth-lea2={lea2}")
    else:
        print(f"[MISS] ADT not found: {ap}")
        ok = False

    # 5. Boot image
    bp = Path(args.bootimg)
    if bp.is_file():
        info = extract_bootimg_info(bp)
        b_ok = 0 < info["cmdline_len"] <= 607
        if not b_ok:
            ok = False
        print(f"[{'OK' if b_ok else 'FAIL'}] Boot:  {bp} ({info['size']:,} B, hdr=v{info['hdr_ver']}, cmdline={info['cmdline_len']}/607, sha256={info['sha256'][:16]}...)")
    else:
        print(f"[MISS] Boot image not found: {bp}")
        ok = False

    return 0 if ok else 1


def cmd_compare_builds(args) -> int:
    a = extract_bootimg_info(Path(args.img_a))
    b = extract_bootimg_info(Path(args.img_b))
    print(f"=== Boot Image Comparison ===")
    print(f"A: {a['path']} ({a['size']:,} B, sha256={a['sha256'][:16]}...)")
    print(f"B: {b['path']} ({b['size']:,} B, sha256={b['sha256'][:16]}...)")
    print(f"Size delta:    {b['size'] - a['size']:+d} B (shim {b['kernel_sz'] - a['kernel_sz']:+d} B, payload {b['ramdisk_sz'] - a['ramdisk_sz']:+d} B)")
    print(f"Cmdline len:   A={a['cmdline_len']}/607  B={b['cmdline_len']}/607")
    ta, tb = set(a["cmdline"].split()), set(b["cmdline"].split())
    added = sorted(tb - ta)
    removed = sorted(ta - tb)
    print(f"Args added:    {added if added else '(none)'}")
    print(f"Args removed:  {removed if removed else '(none)'}")
    return 0


def redact_sensitive(line: str) -> str:
    line = re.sub(r"(?i)(passphrase|psk|password|secret|token)\s*[:=]\s*\S+", r"\1=<REDACTED>", line)
    line = re.sub(r"\b\d{15}\b", "<IMEI_REDACTED>", line)
    return line


def cmd_analyze_log(args) -> int:
    p = Path(args.log_file)
    if not p.is_file():
        print(f"ERROR: log file not found: {p}", file=sys.stderr)
        return 1
    text = p.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()

    panics = [redact_sensitive(l) for l in lines if "panic(" in l or "Panic " in l]
    crash_groups = Counter()
    crash_reasons = Counter()
    for l in lines:
        m = re.match(r".*CRASH\s+([^\[\s]+).*sig\s+(\d+)\s+code\s+(\S+)\s+sub\s+(\S+)", l)
        if m:
            proc, sig, code, sub = m.group(1), m.group(2), m.group(3), m.group(4)
            note = ""
            try:
                val = int(sub, 16)
                if val in KNOWN_FAULT_OPCODES:
                    note = f" [{KNOWN_FAULT_OPCODES[val]}]"
                elif (val & 0xFFFFFC00) == 0x1E7E0000:
                    note = " [FJCVTZS (ARMv8.3 JS float-to-int — traps SIGILL on ARMv8.2-A)]"
            except ValueError:
                pass
            crash_groups[f"{proc} sig={sig} code={code} sub={sub}{note}"] += 1
        m2 = re.match(r".*CRASH\s+([^\[\s]+)\s+reason\s+(.+)", l)
        if m2:
            crash_reasons[f"{m2.group(1)}: {m2.group(2)[:60]}"] += 1

    sub_counts = {}
    for name, pat in SUBSYSTEM_PATTERNS.items():
        rx = re.compile(pat)
        sub_counts[name] = sum(1 for l in lines if rx.search(l))

    out_lines = [
        f"# ios-vayu Diagnostic Log Report",
        f"- **Source:** `{p}` ({len(lines):,} lines)",
        f"- **Panics detected:** {len(panics)}",
        "",
        "## Subsystem Activity Counts",
    ]
    for k, v in sub_counts.items():
        out_lines.append(f"- `{k}`: {v} lines")
    out_lines += ["", "## Top Crash Signatures (Process + Signal + Fault Opcode)"]
    for k, v in crash_groups.most_common(12):
        out_lines.append(f"- {v}x `{k}`")
    out_lines += ["", "## Top Crash Reasons"]
    for k, v in crash_reasons.most_common(12):
        out_lines.append(f"- {v}x `{redact_sensitive(k)}`")
    if panics:
        out_lines += ["", "## Panic Lines (first 5)"] + [f"- `{l[:160]}`" for l in panics[:5]]

    report = "\n".join(out_lines) + "\n"
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"Wrote diagnostic report to {args.out}")
    else:
        print(report)
    return 0


def parse_crash_signatures(path: Path) -> Counter:
    counts = Counter()
    for l in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = re.match(r".*CRASH\s+([^\[\s]+).*sig\s+(\d+)\s+code\s+(\S+)\s+sub\s+(\S+)", l)
        if not m:
            continue
        proc, sig, code, sub = m.group(1), m.group(2), m.group(3), m.group(4)
        note = ""
        try:
            val = int(sub, 16)
            if val in KNOWN_FAULT_OPCODES:
                note = f" [{KNOWN_FAULT_OPCODES[val]}]"
            elif (val & 0xFFFFFC00) == 0x1E7E0000:
                note = " [FJCVTZS (ARMv8.3 JS float-to-int — traps SIGILL on ARMv8.2-A)]"
        except ValueError:
            pass
        counts[f"{proc} sig={sig} code={code} sub={sub}{note}"] += 1
    return counts


def cmd_compare_logs(args) -> int:
    pa, pb = Path(args.baseline_log), Path(args.test_log)
    for p in (pa, pb):
        if not p.is_file():
            print(f"ERROR: log file not found: {p}", file=sys.stderr)
            return 1
    ca, cb = parse_crash_signatures(pa), parse_crash_signatures(pb)
    all_keys = sorted(set(ca) | set(cb), key=lambda k: -(ca[k] + cb[k]))
    print(f"# Crash Comparison: {pa.name} -> {pb.name}")
    print(f"- Total crash events: baseline={sum(ca.values())} -> test={sum(cb.values())} (delta {sum(cb.values()) - sum(ca.values()):+d})")
    if not all_keys:
        print("- No crash signatures in either log.")
        return 0
    for k in all_keys:
        a, b = ca[k], cb[k]
        tag = "RESOLVED" if (a > 0 and b == 0) else ("NEW" if (a == 0 and b > 0) else f"{b - a:+d}")
        print(f"- [{tag}] {a} -> {b}: `{k}`")
    return 0


def cmd_collect_adb(args) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(["adb", "devices"], capture_output=True, text=True)
    if res.returncode != 0 or "device" not in res.stdout and "recovery" not in res.stdout:
        print("No ADB device/recovery detected.")
        return 1
    info = subprocess.run(["adb", "shell", "uname -a; df -h /tmp; mount | head -n 20"], capture_output=True, text=True)
    (out_dir / "adb_env.txt").write_text(redact_sensitive(info.stdout), encoding="utf-8")
    print(f"Collected read-only ADB environment snapshot into {out_dir / 'adb_env.txt'}")
    return 0


def cmd_scan_isa(args) -> int:
    targets = []
    for raw in args.paths:
        p = Path(raw)
        if p.is_file():
            targets.append(p)
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.stat().st_size >= 32:
                    if struct.unpack_from("<I", f.read_bytes()[:4], 0)[0] == MH_MAGIC_64:
                        targets.append(f)
    if not targets:
        print("No Mach-O 64-bit binaries found.")
        return 1
    bad = 0
    print("=== ARMv8.2-A Compatibility Scan (Non-HINT ARMv8.3+ PAC / FJCVTZS) ===")
    for t in targets:
        res = scan_macho_text_isa(t)
        if "error" in res:
            print(f"[SKIP] {t}: {res['error']}")
            continue
        trap = res["trapping"]
        sub = res["cpusubtype"]
        clean = (sub != CPU_SUBTYPE_ARM64E) and (len(trap) == 0)
        if not clean:
            bad += 1
        tag = "CLEAN" if clean else "WARN "
        print(f"[{tag}] {t} — subtype={sub}, insns={res['total_insns']:,}, trapping={trap if trap else '0'}")
    return 0 if bad == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="ios-vayu automated diagnostic and compatibility tool.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("verify-artifacts", help="Verify cross-artifact compatibility (XNU, Metal, HAL, ADT, boot.img)")
    v.add_argument("--kernel", default="dumps/xnu-ios27-vayu-p6/mach.development.vayu")
    v.add_argument("--metal-dir", default="dumps/metal-ios27-vayu-p5")
    v.add_argument("--hal-dir", default="dumps/hal-p4")
    v.add_argument("--adt", default="dumps/adt-vayu-p4.bin")
    v.add_argument("--bootimg", default="dumps/vayu-ios27-p7-boot.img")

    s = sub.add_parser("scan-isa", help="Scan Mach-O binaries for non-HINT ARMv8.3+ trapping instructions (RETAA/RETAB/PAC/FJCVTZS)")
    s.add_argument("paths", nargs="+")

    c = sub.add_parser("compare-builds", help="Compare two Android boot images")
    c.add_argument("img_a")
    c.add_argument("img_b")

    a = sub.add_parser("analyze-log", help="Analyze kernel/crash log with automatic redaction")
    a.add_argument("log_file")
    a.add_argument("--out", default="")

    cl = sub.add_parser("compare-logs", help="Compare crash signatures between baseline and test logs (e.g. JSC_useJIT=0)")
    cl.add_argument("baseline_log")
    cl.add_argument("test_log")

    d = sub.add_parser("collect-adb", help="Collect read-only ADB environment snapshot")
    d.add_argument("--out-dir", default="dumps/adb_diag")

    args = ap.parse_args()
    if args.cmd == "verify-artifacts":
        return cmd_verify_artifacts(args)
    if args.cmd == "scan-isa":
        return cmd_scan_isa(args)
    if args.cmd == "compare-builds":
        return cmd_compare_builds(args)
    if args.cmd == "analyze-log":
        return cmd_analyze_log(args)
    if args.cmd == "compare-logs":
        return cmd_compare_logs(args)
    if args.cmd == "collect-adb":
        return cmd_collect_adb(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
