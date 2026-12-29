#!/usr/bin/env bash
# Strips every non-arm64 slice from an app's embedded frameworks, then checks the whole bundle is arm64 only.
# VideoLAN's MobileVLCKit still ships armv7/armv7s: 65 MB of dead weight that some sideloading installers refuse.
# Run before signing: rewriting a binary invalidates its signature.
# usage: thin-frameworks.sh <Payload/Orfeo.app>
set -euo pipefail
APP="$1"

for fw in "$APP"/Frameworks/*.framework; do
  [ -d "$fw" ] || continue
  bin="$fw/$(basename "$fw" .framework)"
  archs=$(lipo -archs "$bin")
  [ "$archs" = "arm64" ] && continue
  lipo "$bin" -thin arm64 -output "$bin.arm64"
  chmod 755 "$bin.arm64"
  mv "$bin.arm64" "$bin"
  echo "$(basename "$fw"): $archs -> $(lipo -archs "$bin")"
done

bad=0
while IFS= read -r -d '' f; do
  # Anything lipo can't read isn't a binary (assets, plists…).
  archs=$(lipo -archs "$f" 2>/dev/null) || continue
  if [ "$archs" != "arm64" ]; then
    echo "error: $f contains $archs, expected arm64 only"
    bad=1
  fi
done < <(find "$APP" -type f -print0)
[ "$bad" = 0 ] || exit 1
echo "ARM64 ONLY OK"
