# XNU for POCO X3 Pro (`vayu` / `SM8150-AC`)

Built on GitHub Actions macOS runners by [`.github/workflows/xnu-ios27-vayu.yml`](../.github/workflows/xnu-ios27-vayu.yml) targeting **iOS 27.2.1 (`xnu-12377`)** on plain `arm64` (no ARMv8.3 PAC).

## Pipeline

1. Fetches `Scion-Project/xnu` at the pinned commit + `blacktop/darwin-xnu-build` (`dxb`) + `Scion-Project/scion-kernel` (`hakios.net.c`, `hakios.wlan.cpp`).
2. Overlays `nomorecoolnicknames/hackios-xnu-kernel-vayu` (`xnu/lines/ios27`) hardware drivers for POCO X3 Pro (`vayu`).
3. Applies repository-local files from `xnu/vayu/files/` (`vayu_mmio_ufs.c`, `SweetCamera.cpp`, `SweetIOReport.cpp`) and contiguous patches from `xnu/vayu/patches/0001..0015`.
4. Stages CoreEntitlements V2 headers from KDK 26.5 (`25F71`) and builds `mach.development.vayu`.

## Validation

Run `python3 tools/validate-repo.py` before opening a PR or dispatching a build to verify contiguous patch numbering (`0001..NNNN`), unified diff headers, and `xnu/vayu/soc-sm8150.args`.
