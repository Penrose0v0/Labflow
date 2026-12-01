#!/usr/bin/env bash
# Build the standalone labflow bundle for the current OS/CPU.
#
#   packaging/build.sh            # uses `python` on PATH (needs labflow + pyinstaller importable)
#   PYTHON=.venv/bin/python packaging/build.sh
#
# Output (in dist/):
#   labflow-<version>-<os>-<arch>.tar.gz          the bundle (labflow + _internal/)
#   labflow-<version>-<os>-<arch>.tar.gz.sha256   "<sha256>  <file>"
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python}"

version="$("$PYTHON" -c 'import labflow; print(labflow.__version__)')"
case "$(uname -s)" in
  Darwin) os=darwin ;;
  Linux) os=linux ;;
  *) echo "unsupported OS: $(uname -s)" >&2; exit 1 ;;
esac
case "$(uname -m)" in
  arm64 | aarch64) arch=arm64 ;;
  x86_64 | amd64) arch=x86_64 ;;
  *) echo "unsupported CPU: $(uname -m)" >&2; exit 1 ;;
esac
name="labflow-${version}-${os}-${arch}"

rm -rf build/pyinstaller "dist/$name" "dist/$name.tar.gz" "dist/$name.tar.gz.sha256"
"$PYTHON" -m PyInstaller packaging/entry.py \
  --name labflow --onedir --noconfirm --clean --log-level WARN \
  --distpath "build/pyinstaller/dist" --workpath "build/pyinstaller/work" --specpath "build/pyinstaller" \
  --exclude-module tkinter --exclude-module unittest --exclude-module pydoc_data

mkdir -p dist
mv build/pyinstaller/dist/labflow "dist/$name"
"dist/$name/labflow" --version >/dev/null   # fail the build if the bundle cannot start

tar -C dist -czf "dist/$name.tar.gz" "$name"
if command -v sha256sum >/dev/null 2>&1; then
  (cd dist && sha256sum "$name.tar.gz" > "$name.tar.gz.sha256")
else
  (cd dist && shasum -a 256 "$name.tar.gz" > "$name.tar.gz.sha256")
fi
echo "built dist/$name.tar.gz"
