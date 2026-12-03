#!/usr/bin/env bash
# Build dist/GooberSwarm-x86_64.AppImage: a launcher that carries this repo's scripts (no VM images; the VM is built
# on the user's machine on first run). Usage: scripts/build_appimage.sh [version]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-$(git -C "$ROOT" describe --tags --always --dirty 2>/dev/null || echo dev)}"
TOOLS="$ROOT/.tools" APPDIR="$ROOT/dist/AppDir" OUT="$ROOT/dist/GooberSwarm-x86_64.AppImage"
TOOL="$TOOLS/appimagetool-x86_64.AppImage"
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"

mkdir -p "$TOOLS"
if [[ ! -x "$TOOL" ]]; then
  echo "[*] Downloading appimagetool..."
  curl -fsSL -o "$TOOL" "$TOOL_URL"
  chmod +x "$TOOL"
fi

echo "[*] Assembling AppDir ($VERSION)..."
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/share/goober-swarm"
# Only files tracked by git (never images/, .env or other local state); the website and docs are not needed.
git -C "$ROOT" ls-files -z -- vm.sh orchestrator packer scripts README.md LICENSE \
  | (cd "$ROOT" && xargs -0 tar cf -) | tar xf - -C "$APPDIR/usr/share/goober-swarm"
echo "$VERSION" > "$APPDIR/usr/share/goober-swarm/VERSION"
cp "$ROOT/scripts/appimage/goober-swarm.svg" "$APPDIR/usr/share/goober-swarm/"
cp "$ROOT/scripts/appimage/AppRun" "$APPDIR/AppRun"
cp "$ROOT/scripts/appimage/goober-swarm.desktop" "$APPDIR/goober-swarm.desktop"
cp "$ROOT/scripts/appimage/goober-swarm.svg" "$APPDIR/goober-swarm.svg"
ln -s goober-swarm.svg "$APPDIR/.DirIcon"
chmod +x "$APPDIR/AppRun"

echo "[*] Packing..."
rm -f "$OUT"
APPIMAGE_EXTRACT_AND_RUN=1 ARCH=x86_64 "$TOOL" --no-appstream "$APPDIR" "$OUT" >/dev/null
rm -rf "$APPDIR"
echo "[+] $OUT ($(du -h "$OUT" | cut -f1))"
