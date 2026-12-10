#!/usr/bin/env python3
"""Controlled, reversible JSC_useJIT=0 experiment helper for WebKit.WebContent / MobileSafari on ios-vayu.

Purpose:
  Isolate the confirmed ARMv8.3 RETAB (0xd65f0fff) SIGILL in JavaScriptCore's runtime JIT
  on Snapdragon 860 (ARMv8.2-A, no PAC) WITHOUT touching AMFI, code-signing, or adding
  kernel PAC/RETAB emulation.

Modes:
  1. Live (non-persistent, on-device via SSH/root, zero disk writes):
       python3 tools/webkit-nojit-test.py live-cmds
  2. Offline launchd.plist override (reversible with SHA-256 backup):
       python3 tools/webkit-nojit-test.py apply  --plist PATH [--labels com.apple.SpringBoard]
       python3 tools/webkit-nojit-test.py status --plist PATH
       python3 tools/webkit-nojit-test.py revert --plist PATH
"""
import argparse
import hashlib
import os
import plistlib
import shutil
import sys
from pathlib import Path

JSC_ENV = {
    "JSC_useJIT": "0",
    "JSC_useDFGJIT": "0",
    "JSC_useFTLJIT": "0",
}

DEFAULT_LABELS = [
    "com.apple.SpringBoard",
    "com.apple.runningboardd",
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_job(pl: dict, label: str):
    daemons = pl.get("LaunchDaemons", {})
    matches = [(k, v) for k, v in daemons.items() if isinstance(v, dict) and v.get("Label") == label]
    return matches[0] if len(matches) == 1 else (None, None)


def cmd_live_cmds() -> int:
    print("# Apply live (on-device as root, reversible without reboot):")
    for k, v in JSC_ENV.items():
        print(f"launchctl setenv {k} {v}")
    print("killall -9 com.apple.WebKit.WebContent MobileSafari 2>/dev/null || true")
    print()
    print("# Revert live:")
    for k in JSC_ENV:
        print(f"launchctl unsetenv {k}")
    print("killall -9 com.apple.WebKit.WebContent MobileSafari 2>/dev/null || true")
    return 0


def cmd_status(plist_path: Path, labels: list[str]) -> int:
    if not plist_path.is_file():
        print(f"ERROR: plist not found: {plist_path}", file=sys.stderr)
        return 1
    raw = plist_path.read_bytes()
    pl = plistlib.loads(raw.rstrip(b"\x00"))
    bak = plist_path.with_suffix(plist_path.suffix + ".nojit.bak")
    print(f"plist:  {plist_path} ({len(raw):,} B, sha256={sha256_bytes(raw)[:16]}...)")
    print(f"backup: {bak} ({'present' if bak.is_file() else 'absent'})")
    for label in labels:
        key, job = find_job(pl, label)
        if job is None:
            print(f"  {label}: NOT FOUND in LaunchDaemons")
            continue
        env = job.get("EnvironmentVariables", {})
        cur = {k: env.get(k) for k in JSC_ENV}
        active = all(cur[k] == v for k, v in JSC_ENV.items())
        print(f"  {label} ({key}): {'ACTIVE' if active else 'INACTIVE'} {cur}")
    return 0


def cmd_apply(plist_path: Path, labels: list[str]) -> int:
    if not plist_path.is_file():
        print(f"ERROR: plist not found: {plist_path}", file=sys.stderr)
        return 1
    raw = plist_path.read_bytes()
    orig_len = len(raw)
    pl = plistlib.loads(raw.rstrip(b"\x00"))

    bak = plist_path.with_suffix(plist_path.suffix + ".nojit.bak")
    if not bak.is_file():
        shutil.copy2(plist_path, bak)
        print(f"Created backup: {bak} (sha256={sha256_bytes(raw)[:16]}...)")

    applied = 0
    for label in labels:
        key, job = find_job(pl, label)
        if job is None:
            print(f"WARN: {label} not found in LaunchDaemons; skipping", file=sys.stderr)
            continue
        env = job.setdefault("EnvironmentVariables", {})
        for k, v in JSC_ENV.items():
            env[k] = v
        applied += 1
        print(f"Applied JSC_useJIT=0 override to {label} ({key})")

    if applied == 0:
        print("ERROR: no target labels found; plist unchanged.", file=sys.stderr)
        return 1

    out = plistlib.dumps(pl, fmt=plistlib.FMT_BINARY)
    plist_path.write_bytes(out)
    print(f"Wrote {plist_path}: {len(out):,} B (delta {len(out) - orig_len:+d} B, sha256={sha256_bytes(out)[:16]}...)")
    return 0


def cmd_revert(plist_path: Path, labels: list[str]) -> int:
    bak = plist_path.with_suffix(plist_path.suffix + ".nojit.bak")
    if bak.is_file():
        shutil.copy2(bak, plist_path)
        restored = plist_path.read_bytes()
        bak.unlink()
        print(f"Restored {plist_path} byte-for-byte from backup (sha256={sha256_bytes(restored)[:16]}...)")
        return 0

    if not plist_path.is_file():
        print(f"ERROR: plist not found: {plist_path}", file=sys.stderr)
        return 1
    raw = plist_path.read_bytes()
    pl = plistlib.loads(raw.rstrip(b"\x00"))
    for label in labels:
        _, job = find_job(pl, label)
        if job is None:
            continue
        env = job.get("EnvironmentVariables")
        if isinstance(env, dict):
            for k in JSC_ENV:
                env.pop(k, None)
            if not env:
                del job["EnvironmentVariables"]
    out = plistlib.dumps(pl, fmt=plistlib.FMT_BINARY)
    plist_path.write_bytes(out)
    print(f"Removed JSC_* keys from {plist_path} (no .nojit.bak present; sha256={sha256_bytes(out)[:16]}...)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Controlled, reversible JSC_useJIT=0 test helper for ios-vayu.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("live-cmds", help="Print non-persistent on-device launchctl apply/revert commands")
    for name in ("apply", "revert", "status"):
        p = sub.add_parser(name, help=f"{name.capitalize()} JSC_useJIT=0 override on a pulled launchd.plist")
        p.add_argument("--plist", required=True, help="Path to pulled /System/Library/xpc/launchd.plist")
        p.add_argument("--labels", nargs="+", default=DEFAULT_LABELS, help="Target LaunchDaemon labels")

    args = ap.parse_args()
    if args.cmd == "live-cmds":
        return cmd_live_cmds()
    if args.cmd == "apply":
        return cmd_apply(Path(args.plist), args.labels)
    if args.cmd == "revert":
        return cmd_revert(Path(args.plist), args.labels)
    if args.cmd == "status":
        return cmd_status(Path(args.plist), args.labels)
    return 1


if __name__ == "__main__":
    sys.exit(main())
