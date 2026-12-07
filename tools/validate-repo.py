#!/usr/bin/env python3
"""Validate ios-vayu (POCO X3 Pro, SM8150-AC) repository integrity, patch sequences, plists, and scripts.

  python3 tools/validate-repo.py [--verbose]

Checks:
  1. Patch sequence in xnu/vayu/patches/ (0001..NNNN contiguous, non-empty, valid unified diff).
  2. Patch format in userland/turnip/patches/ and userland/metal2/bridge/patches/.
  3. Python script syntax across tools/*.py (py_compile).
  4. XML plist & entitlements validity across userland/ (plistlib).
  5. Shell script syntax across tools/*.sh and shim/*.sh (bash -n, when bash is available).
  6. SM8150 SoC args format in xnu/vayu/soc-sm8150.args.
"""
import argparse, glob, os, plistlib, py_compile, re, shutil, subprocess, sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def green(text): return f"\033[92m{text}\033[0m"
def red(text): return f"\033[91m{text}\033[0m"
def yellow(text): return f"\033[93m{text}\033[0m"


def validate_vayu_patches(verbose=False):
    patch_dir = os.path.join(REPO_ROOT, "xnu", "vayu", "patches")
    patch_files = sorted(glob.glob(os.path.join(patch_dir, "*.patch")))
    if not patch_files:
        print(red("[-] Error: No patch files found in xnu/vayu/patches/"))
        return False

    errors = []
    seen_numbers = {}
    for path in patch_files:
        fname = os.path.basename(path)
        m = re.match(r"^(\d{4})-(.+)\.patch$", fname)
        if not m:
            errors.append(f"Invalid patch filename format: {fname}")
            continue
        num = int(m.group(1))
        if num in seen_numbers:
            errors.append(f"Duplicate patch number {num:04d}: {fname} and {seen_numbers[num]}")
        seen_numbers[num] = fname
        if os.path.getsize(path) == 0:
            errors.append(f"Patch is empty: {fname}")
            continue
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(2048)
            if not ("--- " in head or "diff " in head):
                errors.append(f"Patch missing unified diff header: {fname}")
        if verbose:
            print(f"    [OK] xnu/vayu/patches/{fname}")

    expected = 1
    for num in sorted(seen_numbers.keys()):
        if num != expected:
            errors.append(f"Gap in xnu/vayu/patches/: expected {expected:04d}, found {num:04d} ({seen_numbers[num]})")
            expected = num + 1
        else:
            expected += 1

    if errors:
        print(red(f"[-] xnu/vayu/patches validation failed ({len(errors)} error(s)):"))
        for err in errors:
            print(f"    - {err}")
        return False
    print(green(f"[OK] Validated {len(patch_files)} xnu/vayu patches (0001-{len(patch_files):04d} contiguous, diff OK)"))
    return True


def validate_extra_patches(verbose=False):
    dirs = [
        os.path.join(REPO_ROOT, "userland", "turnip", "patches"),
        os.path.join(REPO_ROOT, "userland", "metal2", "bridge", "patches"),
    ]
    total = 0
    errors = []
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for path in sorted(glob.glob(os.path.join(d, "*.patch"))):
            total += 1
            rel = os.path.relpath(path, REPO_ROOT)
            if os.path.getsize(path) == 0:
                errors.append(f"Empty patch: {rel}")
                continue
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(2048)
                if not ("--- " in head or "diff " in head):
                    errors.append(f"Missing diff header: {rel}")
            if verbose:
                print(f"    [OK] {rel}")
    if errors:
        print(red(f"[-] Userland patch validation failed ({len(errors)} error(s)):"))
        for err in errors:
            print(f"    - {err}")
        return False
    print(green(f"[OK] Validated {total} Turnip/Metal2 patches"))
    return True


def validate_python_scripts(verbose=False):
    py_files = sorted(glob.glob(os.path.join(REPO_ROOT, "tools", "*.py")))
    errors = []
    for path in py_files:
        fname = os.path.basename(path)
        try:
            py_compile.compile(path, doraise=True)
            if verbose:
                print(f"    [OK] tools/{fname}")
        except py_compile.PyCompileError as e:
            errors.append(f"{fname}: {e}")
    if errors:
        print(red(f"[-] Python syntax validation failed ({len(errors)} error(s)):"))
        for err in errors:
            print(f"    - {err}")
        return False
    print(green(f"[OK] Validated {len(py_files)} Python tools (syntax OK)"))
    return True


def validate_plists(verbose=False):
    plist_files = sorted(
        glob.glob(os.path.join(REPO_ROOT, "userland", "**", "*.plist"), recursive=True) +
        glob.glob(os.path.join(REPO_ROOT, "userland", "**", "*.entitlements"), recursive=True)
    )
    errors = []
    for path in plist_files:
        rel = os.path.relpath(path, REPO_ROOT)
        try:
            with open(path, "rb") as f:
                plistlib.load(f)
            if verbose:
                print(f"    [OK] {rel}")
        except Exception as e:
            errors.append(f"{rel}: {e}")
    if errors:
        print(red(f"[-] Plist/entitlements validation failed ({len(errors)} error(s)):"))
        for err in errors:
            print(f"    - {err}")
        return False
    print(green(f"[OK] Validated {len(plist_files)} XML plist/entitlements files"))
    return True


def validate_shell_scripts(verbose=False):
    bash = shutil.which("bash")
    if not bash:
        print(yellow("[SKIP] bash not in PATH; skipping bash -n check"))
        return True
    sh_files = sorted(
        glob.glob(os.path.join(REPO_ROOT, "tools", "*.sh")) +
        glob.glob(os.path.join(REPO_ROOT, "shim", "*.sh"))
    )
    errors = []
    for path in sh_files:
        rel = os.path.relpath(path, REPO_ROOT).replace("\\", "/")
        res = subprocess.run([bash, "-n", rel], cwd=REPO_ROOT, capture_output=True, text=True)
        if res.returncode != 0:
            errors.append(f"{rel}: {res.stderr.strip()}")
        elif verbose:
            print(f"    [OK] {rel}")
    if errors:
        print(red(f"[-] Shell syntax validation failed ({len(errors)} error(s)):"))
        for err in errors:
            print(f"    - {err}")
        return False
    print(green(f"[OK] Validated {len(sh_files)} shell scripts (bash -n OK)"))
    return True


def validate_soc_args(verbose=False):
    path = os.path.join(REPO_ROOT, "xnu", "vayu", "soc-sm8150.args")
    if not os.path.isfile(path):
        print(red("[-] Missing xnu/vayu/soc-sm8150.args"))
        return False
    count = 0
    with open(path, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if "=" not in s:
                print(red(f"[-] Invalid line {lineno} in soc-sm8150.args: {s}"))
                return False
            count += 1
    print(green(f"[OK] Validated xnu/vayu/soc-sm8150.args ({count} entries)"))
    return True


def main():
    ap = argparse.ArgumentParser(description="Validate ios-vayu repository health.")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    ok = True
    ok &= validate_vayu_patches(args.verbose)
    ok &= validate_extra_patches(args.verbose)
    ok &= validate_python_scripts(args.verbose)
    ok &= validate_plists(args.verbose)
    ok &= validate_shell_scripts(args.verbose)
    ok &= validate_soc_args(args.verbose)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
