# What is inside this AppImage

- **Wine 11.23 Staging**, portable build from https://github.com/Kron4ek/Wine-Builds (release 11.23). Wine is free
  software under the GNU LGPL 2.1 or later; source: https://dl.winehq.org/wine/source/11.x/wine-11.23.tar.xz and
  https://github.com/wine-staging/wine-staging (tag v11.23). Licence text: https://www.gnu.org/licenses/lgpl-2.1.html
- **CPython 3.13**, from https://github.com/astral-sh/python-build-standalone (PSF licence; its licences are inside
  `python/`).
- This project's scripts and its WebView2 stand-in (MIT). The stand-in is built from declarations generated out of
  Microsoft's `WebView2.h` (Microsoft.Web.WebView2 SDK, BSD-style licence: see `LICENSE-WebView2.txt`).
  It contains no code of the WebView2 runtime.

Not included, and downloaded by you from their publishers: JW Library, Google Chrome.
