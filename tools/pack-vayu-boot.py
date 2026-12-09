#!/usr/bin/env python3
"""Reproducible POCO X3 Pro (vayu) iOS 27.2.1 fastboot boot-image packer and verifier.

Usage:
  python3 tools/pack-vayu-boot.py --dry-run [--profile full|minimal|safe]
  python3 tools/pack-vayu-boot.py --kernel dumps/xnu-ios27-vayu-p5/mach.development.vayu \
      --adt dumps/adt-vayu-p3.bin --output dumps/vayu-ios27-boot.img [--profile full]

Enforces XNU's 607-byte BOOT_LINE_LENGTH limit, embeds the payload via tools/mkpayload.py
and tools/mkguacboot.py, and verifies byte-for-byte payload embedding + cmdline readback.
"""
import argparse
import hashlib
import os
import subprocess
import sys

BOOT_LINE_MAX = 607
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BASE_ARGS = [
    "cpus=8",
    "vayu_smp=1",
    "rd=ufsroot0",
    "ufsroot=userdata",
    "ufsrw=1",
    "rootrw=1",
    "vayu27=1",
    "vayu_spawnattr=27",
    "cs_enforcement_disable=1",
    "cs_integrity_skip=1",
    "ignition_level=1",
    "launchd_unsecure_cache=1",
    "wdt=-1",
    "sweetmemscale=4",
    "sweetfb_noconsole=1",
    "touchscreen=1",
    "nvt_qup=1",
    "nvt_qup_xnu_reset=1",
    "gpu=1",
    "vayu_gpu=1",
    "vayu_cmd_db=0x85f20000",
    "metal=1",
    "cpufreq=1",
    "cpufreq_vayu=1",
    "cpufreq_gov=0",
    "cpufreq_turbo=1",
    "cpufreq_l3=1",
    "vayu_ddr=1",
    "buttons=1",
    "sweetinject=/usr/lib/m.dylib,SpringBoard",
    "vayu_mdp=2",
    "vayu_vsync=2",
    "vayu_wifi27=1",
    "vayu_wled=2",
    "vayu_armbl=1",
    "vayu_spmi_fast=1",
    "vayu_battery27=1",
]

PROFILES = {
    "minimal": [],
    "safe": ["vayu_audio27=1", "vayu_bt27=1"],
    "full": ["vayu_audio27=1", "vayu_bt27=1", "vayu_cell27=1", "vayu_cam27=1"],
}


def build_cmdline(profile: str, extra_args: list[str], drop_args: list[str]) -> str:
    tokens = list(BASE_ARGS) + list(PROFILES[profile])
    drop_set = set(drop_args)
    tokens = [t for t in tokens if t not in drop_set and t.split("=", 1)[0] not in drop_set]
    for tok in extra_args:
        tok = tok.strip()
        if not tok:
            continue
        key = tok.split("=", 1)[0]
        tokens = [t for t in tokens if t.split("=", 1)[0] != key]
        tokens.append(tok)
    cmdline = " ".join(tokens)
    if len(cmdline) > BOOT_LINE_MAX:
        raise SystemExit(
            f"ERROR: cmdline length {len(cmdline)} exceeds XNU BOOT_LINE_MAX ({BOOT_LINE_MAX}):\n{cmdline}"
        )
    return cmdline


def main() -> int:
    ap = argparse.ArgumentParser(description="Pack and verify a POCO X3 Pro (vayu) iOS 27 boot image.")
    ap.add_argument("--profile", choices=sorted(PROFILES.keys()), default="full")
    ap.add_argument("--kernel", default=os.path.join("dumps", "xnu-ios27-vayu-p5", "mach.development.vayu"))
    ap.add_argument("--adt", default=os.path.join("dumps", "adt-vayu-p3.bin"))
    ap.add_argument("--stock-boot", default=os.path.join("dumps", "stock_boot.img"))
    ap.add_argument("--shim", default=os.path.join("shim", "out", "Image"))
    ap.add_argument("--payload", default="")
    ap.add_argument("--output", default=os.path.join("dumps", "vayu-ios27-boot.img"))
    ap.add_argument("--extra-args", default="", help="Space-separated extra/override boot-args")
    ap.add_argument("--drop-args", default="", help="Space-separated boot-arg keys/tokens to remove")
    ap.add_argument("--dry-run", action="store_true", help="Validate cmdline only without reading/writing files")
    args = ap.parse_args()

    extra = args.extra_args.split() if args.extra_args else []
    drop = args.drop_args.split() if args.drop_args else []
    cmdline = build_cmdline(args.profile, extra, drop)
    print(f"[pack-vayu-boot] profile={args.profile} cmdline_len={len(cmdline)}/{BOOT_LINE_MAX}")
    print(f"[pack-vayu-boot] cmdline: {cmdline}")
    if args.dry_run:
        return 0

    for label, path in [("kernel", args.kernel), ("adt", args.adt), ("stock-boot", args.stock_boot), ("shim", args.shim)]:
        if not os.path.isfile(path):
            print(f"ERROR: missing {label}: {path}", file=sys.stderr)
            return 1

    payload = args.payload or (os.path.splitext(args.output)[0] + ".payload")
    mkpayload = os.path.join(REPO_ROOT, "tools", "mkpayload.py")
    mkguacboot = os.path.join(REPO_ROOT, "tools", "mkguacboot.py")

    subprocess.check_call([sys.executable, mkpayload, args.kernel, args.adt, payload, "--cmdline", cmdline])
    subprocess.check_call([sys.executable, mkguacboot, args.stock_boot, args.shim, args.output, "--ramdisk", payload])

    with open(payload, "rb") as f:
        payload_bytes = f.read()
    with open(args.output, "rb") as f:
        boot_bytes = f.read()

    if payload_bytes not in boot_bytes:
        print("ERROR: payload not found verbatim inside output boot image", file=sys.stderr)
        return 1

    embedded = payload_bytes[0x48 : 0x48 + 608].split(b"\x00", 1)[0].decode("ascii")
    if embedded != cmdline:
        print(f"ERROR: embedded cmdline mismatch!\nExpected: {cmdline}\nGot:      {embedded}", file=sys.stderr)
        return 1

    sha256 = hashlib.sha256(boot_bytes).hexdigest()
    print(f"[pack-vayu-boot] VERIFIED {args.output}: size={len(boot_bytes)} B, cmdline_len={len(embedded)}, sha256={sha256}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
