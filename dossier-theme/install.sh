#!/usr/bin/env bash
# Run on the handheld (Desktop Mode terminal or over SSH) from this folder or next to Dossier.zip.
# Copies the theme to ~/homebrew/themes/Dossier. Then: Quick Access → CSS Loader → ⟳ Refresh,
# and enable "Dossier".
set -euo pipefail
cd "$(dirname "$0")"
DEST="$HOME/homebrew/themes"
[ -d "$DEST" ] || { echo "No $DEST — is Decky + CSS Loader installed?"; exit 1; }
if [ -f Dossier.zip ]; then
  rm -rf "$DEST/Dossier" && unzip -q -o Dossier.zip -d "$DEST"
else
  rm -rf "$DEST/Dossier" && cp -r Dossier "$DEST/"
fi
echo "Installed to $DEST/Dossier — refresh CSS Loader and enable Dossier."
