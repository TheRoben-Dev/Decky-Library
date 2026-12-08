#!/usr/bin/env bash
# Run on the handheld (Desktop Mode terminal or over SSH) from this folder or next to Ryoku.zip.
# Copies the theme to ~/homebrew/themes/Ryoku. Then: Quick Access → CSS Loader → ⟳ Refresh,
# and enable "Ryoku".
set -euo pipefail
cd "$(dirname "$0")"
DEST="$HOME/homebrew/themes"
[ -d "$DEST" ] || { echo "No $DEST — is Decky + CSS Loader installed?"; exit 1; }
if [ -f Ryoku.zip ]; then
  rm -rf "$DEST/Ryoku" && unzip -q -o Ryoku.zip -d "$DEST"
else
  rm -rf "$DEST/Ryoku" && cp -r Ryoku "$DEST/"
fi
echo "Installed to $DEST/Ryoku — refresh CSS Loader and enable Ryoku."
