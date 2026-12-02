#!/usr/bin/env bash
# Builds out/Dossier.zip: one "Dossier" folder, ready to drop into ~/homebrew/themes/.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf out && mkdir -p out
python3 -m json.tool Dossier/theme.json > /dev/null
zip -qr -X out/Dossier.zip Dossier -x '*.DS_Store'
echo "out/Dossier.zip"
