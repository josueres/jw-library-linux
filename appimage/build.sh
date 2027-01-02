#!/usr/bin/env bash
# Build the AppImage. It bundles Wine, Python and these scripts; the app and (if missing) Chrome are
# downloaded by each user from their publishers on first start.
#   needs: curl, tar, xz, sha256sum, x86_64-w64-mingw32-gcc and -windres
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
dl=${DOWNLOADS:-$repo/appimage/dl}
out=${OUT:-$repo/appimage/out}
WINE_VERSION=11.23
wine_file=wine-$WINE_VERSION-staging-amd64-wow64.tar.xz
python_file=cpython-3.13.18+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz

fetch() { [ -f "$dl/$1" ] || curl -sSfL -o "$dl/$1" "$2"; }
mkdir -p "$dl" "$out"
fetch "$wine_file" "https://github.com/Kron4ek/Wine-Builds/releases/download/$WINE_VERSION/$wine_file"
fetch "$python_file" "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/$python_file"
fetch appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
chmod +x "$dl/appimagetool"
(cd "$dl" && sha256sum -c "$repo/appimage/checksums.txt")

dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
mkdir -p "$dir/wine" "$dir/app"
tar -xf "$dl/$wine_file" -C "$dir/wine" --strip-components=1
tar -xf "$dl/$python_file" -C "$dir"                               # unpacks to python/
rm -rf "$dir/wine/include" "$dir/wine/share/man"
cp "$repo"/{jwlib.py,install.py,download.py,updater.py,hide.c,LICENSE} "$repo/appimage/run.py" "$dir/app/"
x86_64-w64-mingw32-gcc -O2 -s -mwindows -o "$dir/app/hide.exe" "$repo/hide.c"
sh "$repo/shim/build.sh" "$dir/app/EmbeddedBrowserWebView.dll"
cp "$repo/shim/LICENSE-WebView2.txt" "$dir/"
cp "$repo/appimage/THIRD-PARTY.md" "$dir/"
install -m755 "$repo/appimage/AppRun" "$dir/AppRun"
cp "$repo"/appimage/jw-library-linux.{desktop,svg,png} "$dir/"
chmod 755 "$dir"; chmod -R a+rX "$dir"
ARCH=x86_64 "$dl/appimagetool" --appimage-extract-and-run "$dir" "$out/JW-Library-Linux-x86_64.AppImage"
