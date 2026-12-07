#!/bin/bash
# Adapted from https://github.com/nomorecoolnicknames/hakios-sm8150 (pull-firmware.sh)
# Pull POCO X3 Pro (vayu / bhima) vendor firmware into fw-vayu/ (gitignored).
# Run with the phone in Android (USB debugging on) or OrangeFox Recovery (with /vendor mounted).
set -uo pipefail

HERE=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
FW=$HERE/fw-vayu
pulled=0
missing=()

pull() { # SOURCE...
	local f
	for f in "$@"; do
		if adb pull "$f" "$FW/" >/dev/null 2>&1; then
			pulled=$((pulled + 1))
		else
			missing+=("$f")
		fi
	done
}

find_pull() { # NAME: wherever the phone keeps it under /vendor
	local p
	p=$(adb shell "find /vendor -name '$1' 2>/dev/null | head -1" | tr -d '\r')
	if [ -n "$p" ] && adb pull "$p" "$FW/" >/dev/null 2>&1; then
		pulled=$((pulled + 1))
	else
		missing+=("$1 (not under /vendor)")
	fi
}

mkdir -p "$FW"
adb get-state >/dev/null || { echo "pull-vayu-firmware.sh: no phone on adb" >&2; exit 1; }

# GPU (Adreno 640: vayu_adreno.c)
pull /vendor/firmware/a630_sqe.fw /vendor/firmware/a640_gmu.bin /vendor/firmware/a640_zap.mdt \
	$(for i in 00 01 02; do echo /vendor/firmware/a640_zap.b$i; done)

# Touch (Novatek NT36675: vayu_nvt.c)
pull /vendor/firmware/j20s_novatek_ts_fw01.bin /vendor/firmware/j20s_novatek_ts_fw02.bin

# Audio DSP, Modem MPSS, Sensors SLPI, and IPA (vayu_pas.c / vayu_audio.c / vayu_modem.c / vayu_ipa.c)
for n in adsp modem slpi_vy ipa_fws; do
	pull /vendor/firmware_mnt/image/$n.mdt $(for i in $(seq -w 0 40); do echo /vendor/firmware_mnt/image/$n.b$i; done)
done
pull /vendor/firmware/ipa_fws.mdt $(for i in 00 01 02 03 04; do echo /vendor/firmware/ipa_fws.b$i; done)
find_pull 'tas256x_reg.bin'

# Wi-Fi (WCN3990 on MPSS: vayu_wifi.c)
find_pull wlanmdsp.mbn
find_pull bdwlan.bin

# Bluetooth controller firmware (WCN3998: vayu_bt.c)
find_pull 'crbtfw*.tlv'
find_pull 'crnv*.bin'

# Camera sensor modules (pack into camera-imx582.tab / camera-s5k3t2.tab using tools/camtab.py)
find_pull 'com.qti.sensormodule.vayu_imx582*.bin'
find_pull 'com.qti.sensormodule.vayu_s5k3t2*.bin'
find_pull 'com.qti.sensormodule.vayu_ov8856*.bin'

echo "pull-vayu-firmware.sh: $FW: $pulled pulled, $(find "$FW" -maxdepth 1 -type f | wc -l | tr -d ' ') files present"
if [ ${#missing[@]} -gt 0 ]; then
	echo "pull-vayu-firmware.sh: ${#missing[@]} optional/missing files (first 6): $(printf '%s ' "${missing[@]:0:6}")"
fi
echo "pull-vayu-firmware.sh: build camera tables with: python3 tools/camtab.py --vayu <vendor_cam_dir> -o fw-vayu/"
