# JW Library on Linux

**[Cómo usar JW Library en Linux (en español)](#cómo-usar-jw-library-en-linux)**

Run **JW Library for Windows (version 26)** on Linux: the app's interface in a native browser window, its engine running unseen under plain Wine.

> **Unofficial.** This project is not affiliated with, endorsed by or supported by Watch Tower Bible and Tract Society of Pennsylvania. "JW Library" is their app. **This repository contains none of it**: the installer downloads it from Microsoft's servers onto your own computer.

## Status

Tested on Fedora 45, KDE Plasma (Wayland), Wine 11.23 Staging, Google Chrome, JW Library 26.12.1040.0, WebView2 159.

| Works | Does not work / not tested |
|---|---|
| Reading, Bible, search | Connection-status detection (fails; downloads still work) |
| Audio and video, streamed and downloaded | Choosing another download folder (Windows "libraries" are missing) |
| Downloading publications and videos | Dragging files onto the window |
| Notes | Other distributions, desktops and Chromium: **not tested** |
| Exporting and restoring backups, with your desktop's file windows | A real newer app version (there is none yet): updating was **tested by simulating an older one** |
| "Open in new window", external links | |
| Opening `.jwpub` files by double-click | |
| Updating the app, and going back to the previous version | |

## How it works

JW Library 26 is a [Tauri](https://tauri.app) app: a web front end (shown on Windows by Microsoft's WebView2) and a native back end written in Rust. Under Wine the back end runs well; drawing the web view is the weak part. So the two halves are split:

```
  Linux                                          Wine (window made invisible)
  +---------------------------+                  +-----------------------------+
  | Chrome / Chromium window  |                  | jw-library.exe              |
  |  - the app's web UI       |                  |  - Rust back end: database, |
  |  - a small Tauri stand-in |                  |    downloads                |
  +-------------+-------------+                  |  - WebView2, never seen     |
                | HTTP proxy                     +--------------+--------------+
                v                                               ^
             jwlib.py ------------- DevTools protocol ----------+
```

1. `jwlib.py` starts the app under Wine with a DevTools port open on its WebView2, and `hide.exe` makes its window invisible. The page inside Wine is then sent to a static file of the app, where Tauri is still reachable but the interface no longer runs (two running interfaces would each install every download, and fail).
2. It then starts the browser with `jwlib.py` as its HTTP proxy. Requests for `http://tauri.localhost` are answered with what the page inside Wine fetches; a short script is added to the HTML that provides `window.__TAURI_INTERNALS__`.
3. Every command the interface sends (`invoke`) is relayed to the real Tauri inside Wine, and events come back the same way. HTTPS traffic (streams, images) is simply tunnelled.
4. Closing the window ends Wine too.

A few things are handled on the Linux side: external links (`xdg-open`), new windows (browser windows) and opened `.jwpub` files.

### Workarounds for Wine

| Problem | Fix applied by these scripts |
|---|---|
| WebView2 crashes at start | `msedgewebview2.exe` alone is told it runs on Windows 7 |
| The app overrides browser options | The DevTools port is set through the WebView2 policy registry key |
| Sign-in library crashes the runtime | `oneauth.dll` is renamed to `oneauth.dll.disabled` |
| Random crash at start in `RevokeDragDrop` (window of another process) | The prefix gets a copy of Wine's `ole32.dll` in which that function does nothing, rebuilt from your installed Wine |
| A start that still fails | It is retried once |

Your system's Wine is never modified; everything lives in `~/.local/share/jw-library-linux/`.

## Easiest way: the AppImage

Download `JW-Library-Linux-x86_64.AppImage` from the [latest release](https://github.com/josueres/jw-library-linux/releases/latest), then:

```bash
chmod +x JW-Library-Linux-x86_64.AppImage
./JW-Library-Linux-x86_64.AppImage
```

It bundles Wine and Python, so there is nothing else to install. On the first start it downloads JW Library and WebView2 from Microsoft (and Google Chrome from Google if you have no browser it can use), which takes several minutes, and adds a menu entry. **Keep the file where it is**: the menu entry points to it. It needs FUSE, as AppImages usually do.

**Ubuntu: install Google Chrome first.** Ubuntu does not let a Chrome downloaded into your home folder run, so the AppImage asks for it before downloading anything:

```bash
wget https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
sudo apt install ./google-chrome-stable_current_amd64.deb
```

Tested on Fedora 45, and on Ubuntu with Chrome installed (starts and opens). To build the AppImage yourself, run `appimage/build.sh`.

## Installation from source

### 1. Requirements

Fedora:

```bash
sudo dnf install wine mingw64-gcc python3
```

and Google Chrome (or Chromium). On other distributions you need the equivalents (`gcc-mingw-w64-x86-64` on Debian/Ubuntu); if `ole32.dll` is not found, add your Wine's `x86_64-windows` folder to `WINE_DLLS` in `jwlib.py`.

### 2. Install

```bash
git clone https://github.com/josueres/jw-library-linux.git
cd jw-library-linux
python3 install.py
```

You do not need to get the app yourself: the installer:

1. downloads JW Library 26 (about 340 MB) from **Microsoft's own servers**, the same package the Microsoft Store installs ([product 9WZDNCRFJ3B4](https://apps.microsoft.com/detail/9wzdncrfj3b4)). No Microsoft account is needed; see `download.py`,
2. creates a dedicated Wine prefix,
3. downloads Microsoft's WebView2 runtime from Microsoft and installs it there,
4. applies the settings above,
5. compiles `hide.c`,
6. adds a "JW Library" menu entry and associates `.jwpub` files.

Allow some minutes and about 4 GB of free disk space.

If you already have the package, pass it instead: `python3 install.py FILE.msixbundle` (a `.msix` or an extracted folder also work). The offline installer on jw.org is the older 15.x app, a different kind of program that does **not** work here.

### 3. Use

Open **JW Library** from your menu; the first start takes about 15 seconds or more. Double-click a `.jwpub` file to install it.

## Updating the app

Once a day the launcher asks Microsoft whether there is a newer JW Library. If there is, the next time you open the app it asks whether to update, with a ticked box to back up your notes and highlights first. Publications, notes and highlights are not touched by an update; only the program is replaced.

Right-click the "JW Library" icon for:

- **Check for updates**
- **Go back to the previous version** (also offered if a new version does not open; you choose whether to keep your current notes or restore the backup)
- **Delete the previous version** (you are also asked once, a week after an update)

## Troubleshooting

- Messages from the launcher are shown as desktop notifications; run `python3 -I ~/.local/share/jw-library-linux/jwlib.py` in a terminal to see them.
- `~/.local/share/jw-library-linux/wine.log` holds Wine's output from the last start.
- `JW_BRIDGE_LOG=1` prints every command relayed. The log can contain what you do in the app, so check it before sharing it.
- A Wine update can break things. Please include your Wine version in bug reports.

## Security

- Only the browser started by `jwlib.py` may use its proxy (each connection is checked against that process tree).
- While the app is open, WebView2 listens on a random local DevTools port. Web pages are refused, but **another program running on your computer could find it and control the app**.
- `JW_CHROME_DEBUG=<port>` opens the browser window to local programs as well. Use it only for development.

## Uninstall

```bash
rm -rf ~/.local/share/jw-library-linux          # this also deletes your notes and downloads
rm ~/.local/share/applications/chrome-tauri.localhost__-Default.desktop
rm ~/.local/share/mime/packages/jw-library-linux.xml
```

## Cómo usar JW Library en Linux

Con estos scripts se puede usar **JW Library para Windows (versión 26) en Linux**: la interfaz se muestra en una ventana de Chrome y el resto de la app funciona oculto con Wine.

> **No es un proyecto oficial** y no tiene relación con Watch Tower Bible and Tract Society of Pennsylvania. Este repositorio no incluye la app: el instalador la descarga de los servidores de Microsoft.

**Probado solo en** Fedora 45 con KDE Plasma, Wine 11.23 y Google Chrome.

**Funciona:** lectura, Biblia y búsqueda; audio y video (en streaming y descargados); descarga de publicaciones y videos; notas; abrir archivos `.jwpub` con doble clic.

**Copias de seguridad:** exportar y restaurar funcionan, con las ventanas de archivos de tu escritorio.

**Actualizaciones:** la app avisa cuando hay versión nueva y permite volver a la anterior (probado simulando una versión vieja).

**Sin probar:** otras distribuciones.

### La forma más fácil: el AppImage

Descarga `JW-Library-Linux-x86_64.AppImage` desde la [última versión publicada](https://github.com/josueres/jw-library-linux/releases/latest) y ejecuta:

```bash
chmod +x JW-Library-Linux-x86_64.AppImage
./JW-Library-Linux-x86_64.AppImage
```

En Fedora no hay que instalar nada más. **En Ubuntu instala antes Google Chrome** (ver los comandos [arriba](#easiest-way-the-appimage)). El primer arranque tarda varios minutos porque descarga la app y sus componentes. **No muevas el archivo** después: el icono del menú apunta a él. Probado en Fedora y, con Chrome instalado, en Ubuntu.

### Instalación desde el código

1. Instala los requisitos (en Fedora) y Google Chrome:
   ```bash
   sudo dnf install wine mingw64-gcc python3 git
   ```
2. Descarga e instala:
   ```bash
   git clone https://github.com/josueres/jw-library-linux.git
   cd jw-library-linux
   python3 install.py
   ```
3. Abre **JW Library** desde el menú de aplicaciones.

Necesitas unos 4 GB libres. Para actualizar la app, haz clic derecho en el icono y elige "Buscar actualizaciones" (ver [Updating the app](#updating-the-app)).

Lee también la sección [Security](#security): mientras la app está abierta, otro programa de tu equipo podría llegar a controlarla.

## License

[MIT](LICENSE), for the scripts in this repository only. JW Library, Wine and the WebView2 runtime have their own terms.
