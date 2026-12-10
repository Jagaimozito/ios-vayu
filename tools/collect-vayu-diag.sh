#!/bin/sh
# Read-only on-device diagnostic collector for ios-vayu (POCO X3 Pro, iOS 27.2.1).
# Writes ONLY to /tmp/vayu-diag/ (RAM/tmpfs). Performs ZERO writes to system partitions.
# Usage (on device via SSH as root):
#   sh /tmp/collect-vayu-diag.sh [OUT_DIR]
set -u

OUT="${1:-/tmp/vayu-diag}"
mkdir -p "$OUT"

redact() {
    sed -E 's/(passphrase|psk|password|secret|token)([:=][^[:space:]]+)/\1=<REDACTED>/Ig'
}

# 1. Kernel log (full)
if [ -r /private/var/log/klog.txt ]; then
    redact < /private/var/log/klog.txt > "$OUT/klog.txt"
elif [ -r /var/log/klog.txt ]; then
    redact < /var/log/klog.txt > "$OUT/klog.txt"
else
    dmesg 2>/dev/null | redact > "$OUT/klog.txt" || true
fi

# 2. Relevant launchctl getenv (JSC_useJIT experiment state)
{
    for k in JSC_useJIT JSC_useDFGJIT JSC_useFTLJIT; do
        printf '%s=%s\n' "$k" "$(launchctl getenv "$k" 2>/dev/null || true)"
    done
} > "$OUT/launchctl_env.txt"

# 3. Wi-Fi (wifid / apple80211)
{
    echo "=== klog: apple80211 / vayu-wifi ==="
    grep -E 'apple80211|vayu-wifi|WCN3990|RSN_IE|AUTH_TYPE' "$OUT/klog.txt" 2>/dev/null | tail -n 200 || true
    echo "=== ifconfig en0 ==="
    ifconfig en0 2>/dev/null || true
    echo "=== ps wifid ==="
    ps aux 2>/dev/null | grep -iE 'wifid|sharingd' | grep -v grep || true
} > "$OUT/wifi_diag.txt"

# 4. Bluetooth (bluetoothd / bluetool_stub)
{
    echo "=== klog: vayu-bt / bluetooth ==="
    grep -iE 'vayu-bt|bluetooth|bluetool|cu\.bluetooth' "$OUT/klog.txt" 2>/dev/null | tail -n 200 || true
    echo "=== /var/log/bluetool_stub.log ==="
    if [ -r /var/log/bluetool_stub.log ]; then
        tail -n 200 /var/log/bluetool_stub.log
    else
        echo "(not present)"
    fi
    echo "=== /dev/cu.bluetooth & /usr/sbin/BlueTool ==="
    ls -la /dev/cu.bluetooth /usr/sbin/BlueTool /usr/libexec/bluetool_stub 2>/dev/null || true
    echo "=== ps bluetooth ==="
    ps aux 2>/dev/null | grep -iE 'blue' | grep -v grep || true
} > "$OUT/bt_diag.txt"

# 5. Audio & Microphone (vayu-audio / vayu-jack / vayu-mic / mediaserverd)
{
    echo "=== klog: vayu-audio / vayu-jack / vayu-mic ==="
    grep -iE 'vayu-audio|vayu-jack|vayu-mic|hakios-audio|hakios-mic|HakiosAudio' "$OUT/klog.txt" 2>/dev/null | tail -n 250 || true
    echo "=== /dev/hakios-* & Audio HAL ==="
    ls -la /dev/hakios-* /System/Library/Audio/Plug-Ins/HAL/HakiosAudio.driver 2>/dev/null || true
    echo "=== ps audio ==="
    ps aux 2>/dev/null | grep -iE 'mediaserverd|coreaudiod|audiomxd' | grep -v grep || true
} > "$OUT/audio_diag.txt"

# 6. Camera, Flash & MobileGestalt state
{
    echo "=== klog: vayu-camera / AppleCamera ==="
    grep -iE 'vayu-camera|AppleCamera|mediacapture|camtab' "$OUT/klog.txt" 2>/dev/null | tail -n 200 || true
    echo "=== /dev/hakios-camera & /fw/camera-*.tab & ISP.mediacapture ==="
    ls -la /dev/hakios-camera /fw/camera-*.tab /System/Library/MediaCapture/ISP.mediacapture 2>/dev/null || true
    echo "=== ioreg AppleCamera ==="
    ioreg -r -c AppleCamera 2>/dev/null | head -n 80 || true
    echo "=== MobileGestalt plist path ==="
    ls -la /private/var/containers/Shared/SystemGroup/*/Library/Caches/com.apple.MobileGestalt.plist 2>/dev/null || true
} > "$OUT/camera_mg_diag.txt"

# 7. /Applications listing & LaunchServices (read-only --check)
{
    echo "=== /Applications ==="
    ls -la /Applications 2>/dev/null | grep -iE 'Camera|Magnifier|Safari|Photos|VoiceMemos|Phone|Messages' || true
    echo "=== LaunchServices (--check read-only) ==="
    if [ -x /usr/local/bin/ls_rebuild ]; then
        /usr/local/bin/ls_rebuild --check 2>&1 || true
    else
        echo "(/usr/local/bin/ls_rebuild not installed)"
    fi
} > "$OUT/apps_ls_diag.txt"

ls -lh "$OUT"
echo "collect-vayu-diag.sh: read-only snapshot saved to $OUT"
