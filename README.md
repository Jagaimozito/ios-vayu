# iOS 27.2.1 on POCO X3 Pro (`vayu` / `bhima`)

Experimental port of Apple **iOS 27.2.1 (`24B156`, `iPhone12,1` / `N104AP`)** to the **Xiaomi POCO X3 Pro** (`vayu` / `bhima`, model `M2102J20SG`), powered by the Qualcomm **Snapdragon 860 (`SM8150-AC`)**, **Adreno 640** GPU, 8 GB RAM, and 256 GB UFS 3.1 storage.

Tracked on iOSOnAnd: https://hackios.appaiproxy.com/device/poco-x3-pro

> **Warning:** This is an experimental developer bring-up, not a daily-driver OS. Code-signing, sandbox, and security checks are modified or stubbed for development. Never store personal or sensitive data on test images, and never flash critical Qualcomm partitions (`xbl`, `abl`, `aop`, `modemst1`, `modemst2`, `fsg`, `persist`, `recovery`).

---

## Hardware & Feature Status

Status snapshot: **2026-12-09**. For exact commits, CI run IDs, logs, and hardware proofs, see [`NOTES.md`](NOTES.md).

| Subsystem | Status | Implementation & Notes |
|---|---|---|
| **Boot & SMP** | Hardware-verified | 8× Kryo 485 cores via PSCI SMC (`cpus=8 vayu_smp=1`), `shim/` UEFI/Android boot wrapper (`fastboot boot`), lowered `arm64e → arm64` userland |
| **Display & Backlight** | Hardware-verified | CSOT 1080×2400 IPS (`cont_splash@0x9c000000`), `AppleCLCD`, `vayu_vsync=2`, real PM8150L WLED off/on & smooth brightness slider (`vayu_wled=2 vayu_armbl=1`) |
| **GPU & Metal** | Hardware-verified | Adreno 640 native Metal via `HakiosMetal.bundle` (`userland/metal2/` + Mesa Turnip `userland/turnip/` + `HakiosGPU` zero-copy `0004`), Liquid Glass UI, Dynamic Island (`2556`), Metal `QOS_CLASS_USER_INTERACTIVE` completion handlers (`529d602` port, compiled in CI `#47948516856`) |
| **Touchscreen & Buttons** | Hardware-verified | Flashless Novatek NT36675 over QUPv3 SPI (`shim/loader.c` + `vayu_nvt.c`), PM8150 SPMI Power/Vol+/Vol− (`vayu_buttons.c`) |
| **Storage & Device ID** | Hardware-verified | Direct UFSHCI MMIO (`vayu_mmio_ufs.c`), `SweetUFSMedia` `disk0` (`0012`), 220 GiB HFS+ rootfs on `userdata` (`243 GB` capacity / `211+ GB` free), `M2102J20SG` / `VAYU2721IOS0` in Settings > About |
| **Battery** | Hardware-verified | Live 0.5 s PM8150B fuel gauge & charger polling (`vayu_battery27=1`) |
| **Wi-Fi (WCN3990)** | Hardware-verified | Native kernel-mode WPA2-PSK/CCMP (`0005`, `0009`, `0010`), 2.4/5 GHz scan, DHCP, ICMP ping & internet traffic |
| **Audio (ADSP + TAS256x + WCD934x)** | Hardware-verified (speaker) / Compiled (stereo + mic) | `HakiosAudio.driver` (`/dev/hakios-audio`, `/dev/hakios-mic`, `/dev/hakios-haptic`), `qua_mi2s` GPIO 137–140, physical TAS2562 speaker verified; TAS2564 earpiece + WCD934x mic (`0014`) & `play_test` compiled |
| **Bluetooth (WCN3998)** | Compiled & Staged | QUPv3 SE3 UART (`7.3728 MHz` RCG in `shim/loader.c`), `vayu-bt` reaches step 9/9; `bluetool_stub` (`com.apple.BlueTool` XPC stub) compiled & staged at `/usr/sbin/BlueTool` |
| **IOReportHub** | Compiled | `SweetIOReport.cpp` (`0015`, ported from `hakios-xnu-kernel` `aae6e8b`) to stop `analyticsd` crashes and enable `powerd`/`thermalmonitord`/`wifid` reports |
| **Cellular (MPSS + IPA + QMux)** | Experimental / Compiled | Unified `vayu_cell27=1` defaults (`0014`) + `xnu/vayu/soc-sm8150.args`; requires `/fw/ipa_fws.*` and `CommCenter`; upstream IPA downlink filter (`wds rx_ok=0`) still incomplete |
| **Camera (IMX582 + S5K3T2)** | Experimental / Compiled | `AppleCamera` (`0013`) + `ISP.mediacapture` + `vayu_cam27=1` (`0014`) + `tools/camtab.py`; requires packed `/fw/camera-*.tab` from vendor sensor modules |

---

## Repository Layout

- `xnu/vayu/` — POCO X3 Pro kernel overlay files (`vayu_mmio_ufs.c`, `SweetCamera.cpp`, `SweetIOReport.cpp`), contiguous patches (`0001`–`0015`), and `soc-sm8150.args`.
- `shim/` — ARM64 boot shim (`loader.c` with `vayu` QUP SPI/BT/MI2S pinmux & clocks, built with `BOARD=vayu bash shim/build.sh`).
- `userland/` — Native iOS 27 `arm64` (no-PAC) plugins and tools:
  - `userland/metal2/` & `userland/turnip/` — `HakiosMetal.bundle` (`SweetMetal2` + `metal2vulkan` Rust bridge + Adreno 640 Turnip Vulkan).
  - `userland/audio/` — `HakiosAudio.driver` AudioServerPlugIn + `play_test.m`.
  - `userland/bt/` — `bluetool_stub.c`, `xpc_min.h`, `com.apple.BlueTool.plist`.
  - `userland/camera/` — `ISP.mediacapture` FigCaptureDevice plugin.
  - `userland/jb/` — `ls_rebuild.m` + entitlements and device diagnostics.
- `tools/` — Host scripts and Rust `vayutool`:
  - `tools/pack-vayu-boot.py` — reproducible `fastboot boot` image packer with 607-byte cmdline enforcement & SHA-256 verification.
  - `tools/validate-repo.py` — automated health check for patches, Python/shell syntax, XML plists, and `soc-sm8150.args`.
  - `tools/mkadt.py`, `tools/mkpayload.py`, `tools/mkguacboot.py`, `tools/camtab.py`, `tools/pull-vayu-firmware.sh`.
- `.github/workflows/` — Automated CI:
  - `ci-validate.yml` — fast repo integrity, boot-profile, and `vayutool` Rust tests on every push/PR.
  - `xnu-ios27-vayu.yml` — builds `mach.development.vayu`.
  - `metal-ios27-vayu.yml` — builds `HakiosMetal.bundle` (Turnip + `metal2vulkan` + `SweetMetal2`).
  - `hal-ios27-vayu.yml` — builds `HakiosAudio.driver`, `ISP.mediacapture`, `bluetool_stub`, `play_test`, `ls_rebuild`, and `vayu-stage-hal`.

---

## Building & Booting

1. **Validate the repository:**
   ```bash
   python3 tools/validate-repo.py --verbose
   python3 tools/pack-vayu-boot.py --dry-run --profile full
   ```
2. **Build the ARM64 shim (Linux / WSL2 with `aarch64-linux-gnu-gcc`):**
   ```bash
   BOARD=vayu bash shim/build.sh
   ```
3. **Pull vendor firmware (never commit `fw-vayu/`):**
   ```bash
   bash tools/pull-vayu-firmware.sh
   ```
4. **Pack a verified temporary boot image:**
   ```bash
   python3 tools/pack-vayu-boot.py \
     --profile full \
     --kernel dumps/xnu-ios27-vayu-p5/mach.development.vayu \
     --adt dumps/adt-vayu-p3.bin \
     --output dumps/vayu-ios27-p5-hakios-boot.img
   ```
5. **Boot temporarily via Fastboot (never run `adb reboot bootloader` from OrangeFox Recovery on `vayu`; always use the recovery UI *Reboot → Bootloader*):**
   ```bash
   fastboot boot dumps/vayu-ios27-p5-hakios-boot.img
   ```

---

## Credits

Built on Apple's open-source XNU, [oosexgang/hakios-xnu-kernel](https://github.com/oosexgang/hakios-xnu-kernel), [nomorecoolnicknames/hakios-sm8150](https://github.com/nomorecoolnicknames/hakios-sm8150), [nomorecoolnicknames/hackios-xnu-kernel-vayu](https://github.com/nomorecoolnicknames/hackios-xnu-kernel-vayu), [Scion-Project/xnu](https://github.com/Scion-Project/xnu), [Mesa Turnip](https://mesa3d.org), [coreycusick/ios-guacamole](https://github.com/coreycusick/ios-guacamole), and [akshaynexus/iOSPlus10](https://github.com/akshaynexus/iOSPlus10). Apple iOS binaries and Qualcomm vendor firmware are not distributed in this repository.
