#!/bin/sh
set -eu

cd "$(dirname "$0")"
python=${PYTHON:-python3}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

PYINSTALLER_CONFIG_DIR="$work/cache" "$python" -m PyInstaller \
    --noconfirm --onefile --name cmd --distpath "$work/out" \
    --workpath "$work/build" --specpath "$work" --paths "$PWD" cmd

"$work/out/cmd" /c ver
install -m 644 cmd.desktop README.md "$work/out/"
mkdir -p dist
archive="cmd4linux-linux-$(uname -m).tar.gz"
tar -czf "$work/$archive" -C "$work/out" cmd cmd.desktop README.md
install -m 755 "$work/out/cmd" dist/cmd
install -m 644 "$work/$archive" "dist/$archive"
(cd dist && sha256sum cmd "$archive" > SHA256SUMS)
