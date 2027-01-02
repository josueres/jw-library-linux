#!/bin/sh
# builds the stand-in for WebView2:  build.sh OUTPUT.dll
set -e
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
x86_64-w64-mingw32-windres "$here/v.rc" "$tmp/v.o"
x86_64-w64-mingw32-gcc -O1 -s -shared -o "$1" "$here/shim.c" "$tmp/v.o" -I "$here" \
    -lole32 -luser32 -luuid -lshlwapi -lws2_32 -Wl,--kill-at
