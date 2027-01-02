# JW Library on Linux

**[Cómo usar JW Library en Linux (en español)](#cómo-usar-jw-library-en-linux)**

Run **JW Library for Windows (version 26)** on Linux: the app's interface in a native browser window, its engine running unseen under plain Wine.

> **Unofficial.** This project is not affiliated with, endorsed by or supported by Watch Tower Bible and Tract Society of Pennsylvania. "JW Library" is their app. **This repository contains none of it**: the installer downloads it from Microsoft's servers onto your own computer.

## Status

Tested on Fedora 45, KDE Plasma (Wayland), Wine 11.23 Staging, Google Chrome, JW Library 26.12.1040.0.

| Works | Does not work / not tested |
|---|---|
| Reading, Bible, search | Connection-status detection (fails; downloads still work) |
| Audio and video, streamed and downloaded | Choosing another download folder (Windows "libraries" are missing) |
| Downloading publications and videos | Dragging files onto the window |
| Notes | Other distributions, desktops and Chromium: **not tested** |
| Exporting and restoring backups, with your desktop's file windows | A real newer app version (there is none yet): updating was **tested by simulating an older one** |
| "Open in new window", external links | |
| Opening `.jwpub` files by double-click | |
| Playing on a second screen, with the controls in the main window | |
| Importing and exporting playlists | |
| Share: links go to the clipboard, files are saved with your desktop's window | |
| Updating the app, and going back to the previous version | |

## How it works

JW Library 26 is a [Tauri](https://tauri.app) app: a web interface (shown on Windows by Microsoft's WebView2) and a back end written in Rust. Under Wine the back end runs well; the web view is the heavy and fragile part. So it is not used at all:

```
  Linux                                              Wine (window made invisible)
  +---------------------------+                      +--------------------------------+
  | Chrome / Chromium window  |                      | jw-library.exe                 |
  |  - the app's web UI       |                      |  - Rust back end: database,    |
  +-------------+-------------+                      |    downloads, search           |
                | HTTP proxy                         |  - our stand-in for WebView2   |
                v               local connection     |    (shim/, draws nothing)      |
             jwlib.py <------------------------------+--------------------------------+
```

1. The app looks for its web view and finds `shim/` instead: a small library that implements the parts of the WebView2 interface the app uses. It draws nothing; it forwards.
2. The browser uses `jwlib.py` as its proxy. Every request for the app's own addresses is handed to the app, which answers as it would to WebView2. The scripts the app gives its web view (start-up code, events, progress) are run in the browser.
3. A second window of the app (the second screen) is a real window for it, paired with a browser window.
4. What only Linux can do is done on Linux: file windows (kdialog or zenity), external links, and minimizing or full screen, asked of the browser over a private pipe.

Compared with running WebView2 under Wine, Wine uses about 220 MB of memory instead of 900 MB to 1.4 GB, and the app starts in under two seconds once installed (measured on one computer).

The only workaround left for Wine: the prefix gets a copy of Wine's `ole32.dll` in which `RevokeDragDrop` does nothing, rebuilt from your installed Wine. Your system's Wine is never modified; everything lives in `~/.local/share/jw-library-linux/`.

A newer JW Library could ask the stand-in for something it does not do yet. "Go back to the previous version" exists for that.

## Easiest way: the AppImage

Download `JW-Library-Linux-x86_64.AppImage` from the [latest release](https://github.com/josueres/jw-library-linux/releases/latest), then:

```bash
chmod +x JW-Library-Linux-x86_64.AppImage
./JW-Library-Linux-x86_64.AppImage
```

It bundles Wine and Python, so there is nothing else to install. On the first start it downloads JW Library from Microsoft (and Google Chrome from Google if you have no browser it can use) and adds a menu entry. **Keep the file where it is**: the menu entry points to it. It needs FUSE, as AppImages usually do.

**Ubuntu: install Google Chrome first.** Ubuntu does not let a Chrome downloaded into your home folder run, so the AppImage asks for it before downloading anything:

```bash
wget https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
sudo apt install ./google-chrome-stable_current_amd64.deb
```

Tested on Fedora 45, and on Ubuntu with Chrome installed. To build the AppImage yourself, run `appimage/build.sh`.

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
3. builds the WebView2 stand-in and the window hider from their sources,
4. adds a "JW Library" menu entry and associates `.jwpub` files.

Allow some minutes and about 2 GB of free disk space.

If you already have the package, pass it instead: `python3 install.py FILE.msixbundle` (a `.msix` or an extracted folder also work). The offline installer on jw.org is the older 15.x app, a different kind of program that does **not** work here.

### 3. Use

Open **JW Library** from your menu. Double-click a `.jwpub` file to install it.

## Updating the app

Once a day the launcher asks Microsoft whether there is a newer JW Library. If there is, the next time you open the app it asks whether to update, with a ticked box to back up your notes and highlights first. Publications, notes and highlights are not touched by an update; only the program is replaced.

Right-click the "JW Library" icon for:

- **Check for updates**
- **Go back to the previous version** (also offered if a new version does not open; you choose whether to keep your current notes or restore the backup)
- **Delete the previous version** (you are also asked once, a week after an update)

## Troubleshooting

- Messages from the launcher are shown as desktop notifications; run `python3 -I ~/.local/share/jw-library-linux/jwlib.py` in a terminal to see them.
- `~/.local/share/jw-library-linux/wine.log` holds Wine's output from the last start.
- `JW_BRIDGE_LOG=1` prints every request relayed. The log can contain what you do in the app, so check it before sharing it.
- A Wine update can break things. Please include your Wine version in bug reports.

## Security

- Only the browser started by `jwlib.py` may use its proxy (each connection is checked against that process tree).
- The app under Wine connects to `jwlib.py` with a secret made for each start; no DevTools port is opened.
- `JW_CHROME_DEBUG=<port>` opens the browser window to local programs. Use it only for development.

## Upgrading from 1.x

Replace the AppImage (or run `install.py` again). Your publications and notes stay. The WebView2 runtime installed by earlier versions is no longer used; to free its space you can delete `~/.local/share/jw-library-linux/prefix/drive_c/Program Files (x86)/Microsoft`, but then version 1.x cannot be used on that installation again.

## Uninstall

```bash
rm -rf ~/.local/share/jw-library-linux          # this also deletes your notes and downloads
rm ~/.local/share/applications/chrome-tauri.localhost__-Default.desktop
rm ~/.local/share/mime/packages/jw-library-linux.xml
```

## Cómo usar JW Library en Linux

Con estos scripts se puede usar **JW Library para Windows (versión 26) en Linux**: la interfaz se muestra en una ventana de Chrome y el resto de la app funciona oculto con Wine, sin WebView2.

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

En Fedora no hay que instalar nada más. **En Ubuntu instala antes Google Chrome** (ver los comandos [arriba](#easiest-way-the-appimage)). El primer arranque tarda unos minutos porque descarga la app. **No muevas el archivo** después: el icono del menú apunta a él. Probado en Fedora y, con Chrome instalado, en Ubuntu.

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

Necesitas unos 2 GB libres. Para actualizar la app, haz clic derecho en el icono y elige "Buscar actualizaciones" (ver [Updating the app](#updating-the-app)).

Lee también la sección [Security](#security).

## License

[MIT](LICENSE), for the scripts in this repository only. JW Library, Wine, Python and the WebView2 SDK have their own terms.
