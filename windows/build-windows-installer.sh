#!/usr/bin/env bash
# Build the Windows installer (.exe) from the staged package folder.
# Run build-windows-package.sh first; this reuses its staged output.
set -euo pipefail

cd "$(dirname "$0")"
VERSION="${VERSION:-2026-12-21l}"
PKG_VERSION="${PKG_VERSION:-v31}"
STAGED="$HOME/workspace/xiaopingguo-windows-build/x-mailbox-windows"
OUT="${OUT:-$HOME/workspace/your_files/x-mailbox-windows-setup-${PKG_VERSION}.exe}"
MAKENSIS="${MAKENSIS:-$HOME/workspace/nsis/extracted/usr/bin/makensis}"
export LANG=C.UTF-8 LC_ALL=C.UTF-8
export NSISDIR="${NSISDIR:-$HOME/workspace/nsis/extracted/usr/share/nsis}"

if [ ! -d "$STAGED/app" ]; then
  echo "staged package not found: $STAGED (run build-windows-package.sh first)" >&2
  exit 1
fi

# Stage without user data; the installer creates/preserves data itself.
rm -rf build-staging
mkdir -p build-staging
rsync -a --exclude data --exclude __pycache__ --exclude '*.pyc' "$STAGED"/ build-staging/
cp installer.ico build-staging/installer.ico

"$MAKENSIS" -DVERSION="$VERSION" -DOUTFILE="$OUT" -DSTAGING="build-staging" installer.nsi
rm -rf build-staging
ls -lh "$OUT"
sha256sum "$OUT"
