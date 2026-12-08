#!/usr/bin/env bash
# Builds out/Ryoku.zip: one "Ryoku" folder, ready to drop into ~/homebrew/themes/.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf out && mkdir -p out
python3 -m json.tool Ryoku/theme.json > /dev/null
zip -qr -X out/Ryoku.zip Ryoku -x '*.DS_Store'
echo "out/Ryoku.zip"
