#!/usr/bin/env bash
# Builds a Decky-installable zip: Spotify Panel/{dist,main.py,plugin.json,py_modules,bin/go-librespot,...}
# bin/go-librespot is the upstream release binary of go-librespot, unmodified and hash-checked
# (GPL-3.0; source: https://github.com/devgianlu/go-librespot/tree/v$GLR_VERSION).
set -euo pipefail
cd "$(dirname "$0")"
NAME="Spotify Panel"
GLR_VERSION="0.10.7"
GLR_TGZ_SHA256="0712061edc269e935492c109c215c83d2998a240775789cb77d2a803f05fd816"
GLR_LICENSE_SHA256="0f54dfc78e7aafc99567986887d738750466d96bb0af297eafba4be8e7543342"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

curl -fsSL --retry 4 -o "$WORK/glr.tgz" \
  "https://github.com/devgianlu/go-librespot/releases/download/v$GLR_VERSION/go-librespot_linux_x86_64.tar.gz"
curl -fsSL --retry 4 -o "$WORK/LICENSE" \
  "https://raw.githubusercontent.com/devgianlu/go-librespot/v$GLR_VERSION/LICENSE"
echo "$GLR_TGZ_SHA256  $WORK/glr.tgz" | sha256sum -c -
echo "$GLR_LICENSE_SHA256  $WORK/LICENSE" | sha256sum -c -
mkdir -p "$WORK/x" && tar -xzf "$WORK/glr.tgz" -C "$WORK/x" go-librespot

rm -rf out && mkdir -p "out/$NAME/bin" "out/$NAME/py_modules"
cp -r dist main.py plugin.json package.json LICENSE README.md THIRD_PARTY.md "out/$NAME/"
cp -r py_modules/spotpanel "out/$NAME/py_modules/"
install -m 0755 "$WORK/x/go-librespot" "out/$NAME/bin/go-librespot"
cp "$WORK/LICENSE" "out/$NAME/bin/LICENSE.go-librespot"
rm -f "out/$NAME/dist/"*.map
find "out/$NAME" -name __pycache__ -prune -exec rm -rf {} +
(cd out && zip -qr Spotify-Panel.zip "$NAME")
echo "out/Spotify-Panel.zip"
