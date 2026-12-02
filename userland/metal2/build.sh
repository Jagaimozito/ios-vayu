#!/bin/sh
# Build SweetMetal2.bundle (metal2vulkan + Turnip) for iOS 16 arm64 into phone/metal2/out, signed ad hoc.
#   userland/metal2/build.sh        (first: tools/build-turnip-ios.sh, tools/build-m2v-bridge.sh)
# Also m2vtest (the bridge's self-test). From ios-flame phone/metal2 (MIT).
set -e
cd "$(dirname "$0")"
ROOT=$(cd ../.. && pwd)
W=${METAL_WORK:-$(dirname "$ROOT")/metal-work}
SDK=$(xcrun --sdk iphoneos --show-sdk-path)
CC="xcrun --sdk iphoneos clang -arch arm64 -mios-version-min=16.0 -isysroot $SDK"
BRIDGE=$W/m2v-bridge/ios/libnative_metal_bridge.a
TURNIP=$W/turnip/build-ios/src/freedreno/vulkan/libvulkan_freedreno.dylib
B=out/SweetMetal2.bundle
INC=$W/metal2-inc
rm -rf "$B" "$INC" && mkdir -p "$B" "$INC"
xcrun -sdk iphoneos metal -mios-version-min=16.0 -c TurnShaders.metal -o "$INC/turn.air"
xcrun -sdk iphoneos metallib "$INC/turn.air" -o "$INC/turn.metallib"
{ echo "static const unsigned char sweet_turn_metallib[] = {"; xxd -i < "$INC/turn.metallib"; echo "};"; } > "$INC/TurnShaders.inc"
xcrun -sdk iphoneos metal -mios-version-min=16.0 -c YCbCrProbe.metal -o "$INC/ycc-probe.air"
xcrun -sdk iphoneos metallib "$INC/ycc-probe.air" -o "$INC/ycc-probe.metallib"
{ echo "static const unsigned char sweet_ycc_probe_metallib[] = {"; xxd -i < "$INC/ycc-probe.metallib"; echo "};"; } > "$INC/YCbCrProbe.inc"
xcrun -sdk iphoneos metal -mios-version-min=16.0 -c FetchProbe.metal -o "$INC/fetch-probe.air"
xcrun -sdk iphoneos metallib "$INC/fetch-probe.air" -o "$INC/fetch-probe.metallib"
{ echo "static const unsigned char sweet_fetch_probe_metallib[] = {"; xxd -i < "$INC/fetch-probe.metallib"; echo "};"; } > "$INC/FetchProbe.inc"
$CC -x objective-c++ -std=c++17 -fobjc-arc -O2 -g -Wall -Wno-deprecated-declarations -Wno-unused-function -I"$INC" -bundle \
	-o "$B/SweetMetal2" SweetMetal2.mm NativeBridgeMetalFrontend.mm -x none "$BRIDGE" -Wl,-dead_strip -lc++ \
	-framework Foundation -framework Metal -framework QuartzCore -framework IOSurface -framework IOKit -framework CoreFoundation 2>&1 |
	grep -v "was built for newer 'iOS' version" || true
[ -f "$B/SweetMetal2" ] || exit 1
rm -rf out/SweetMetal2.dSYM; mv "$B/SweetMetal2.dSYM" out/ 2>/dev/null || dsymutil "$B/SweetMetal2" -o out/SweetMetal2.dSYM 2>/dev/null || true
strip -x "$B/SweetMetal2"
cp Info.plist "$B/Info.plist"
cp "$TURNIP" "$B/libvulkan_freedreno.dylib"
strip -x "$B/libvulkan_freedreno.dylib"
codesign -f -s - "$B/libvulkan_freedreno.dylib" 2>/dev/null
codesign -f -s - "$B" 2>/dev/null
$CC -O2 -Wall -o out/m2vtest m2vtest.c "$BRIDGE" -Wl,-dead_strip -lc++ 2>&1 | grep -v "was built for newer" || true
strip -x out/m2vtest && codesign -f -s - out/m2vtest 2>/dev/null
nm -m "$B/SweetMetal2" | grep "weak external" | grep -v "dynamically looked up" || true
ls -la "$B"
