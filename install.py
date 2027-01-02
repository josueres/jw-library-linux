#!/usr/bin/env python3
"""Set up JW Library on Linux: a Wine prefix, Microsoft's WebView2 runtime, your copy of the app and a menu entry.

    python3 install.py [PACKAGE]

Without PACKAGE, the app is downloaded from Microsoft's servers (see download.py). PACKAGE can be a .msixbundle, a
.msix, or an already extracted folder containing jw-library.exe. Nothing from the app is part of this repository.
"""
import argparse, glob, io, os, shutil, subprocess, sys, tarfile, urllib.parse, urllib.request, zipfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import download
import jwlib

WEBVIEW2 = 'https://go.microsoft.com/fwlink/p/?LinkId=2124701'      # Evergreen standalone installer, x64
DESKTOP = 'chrome-tauri.localhost__-Default.desktop'               # must match the browser window's identifier
DATA_HOME = os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share')


APPIMAGE = os.environ.get('APPIMAGE')             # set when running as an AppImage
PREBUILT = os.path.join(HERE, 'hide.exe')
CHROME = 'https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb'


def step(text):
    print('==>', text, flush=True)


def check():
    needed = ['wine', 'wineserver']
    if not os.path.isfile(PREBUILT):
        needed.append('x86_64-w64-mingw32-gcc')
    missing = [n for n in needed if not shutil.which(n)]
    if not APPIMAGE and not any(map(shutil.which, jwlib.BROWSERS)):
        missing.append('google-chrome or chromium')
    if missing:
        sys.exit('Install these first: ' + ', '.join(missing))


def extract(package, into):
    """unpack an .msix, reading the x64 one out of a bundle"""
    with zipfile.ZipFile(package) as z:
        inner = [n for n in z.namelist() if n.lower().endswith('.msix') and 'x64' in n.lower()]
        if inner:
            return extract(io.BytesIO(z.read(inner[0])), into)
        root = os.path.realpath(into)
        for item in z.infolist():
            if item.is_dir():
                continue
            # names inside a package are percent-encoded
            target = os.path.realpath(os.path.join(root, urllib.parse.unquote(item.filename)))
            if not target.startswith(root + os.sep):
                sys.exit('The package contains an unsafe file name.')
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(item) as src, open(target, 'wb') as dst:
                shutil.copyfileobj(src, dst)


def install_app(package):
    step('Copying the app')
    new = jwlib.APPDIR + '.new'
    shutil.rmtree(new, ignore_errors=True)
    if os.path.isdir(package):
        shutil.copytree(package, new)
    else:
        os.makedirs(new)
        extract(package, new)
    if not os.path.isfile(os.path.join(new, 'jw-library.exe')):
        sys.exit('jw-library.exe is not in that package (version 26 or later, x64, is needed).')
    shutil.rmtree(jwlib.APPDIR, ignore_errors=True)
    os.rename(new, jwlib.APPDIR)


def wine(*args, check=True):
    env = dict(jwlib.ENV, WINEDLLOVERRIDES='mscoree,mshtml=d;winedbg.exe=d;winemenubuilder.exe=d')
    subprocess.run([jwlib.WINE, *args], env=env, check=check, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)


def wait():
    subprocess.run([jwlib.WINESERVER, '-w'], env=jwlib.ENV, timeout=900)


def setup_prefix():
    step('Creating the Wine prefix')
    wine('wineboot', '-i')
    wait()
    if not jwlib.runtime_folder():
        step('Downloading the WebView2 runtime from Microsoft (about 200 MB)')
        installer = os.path.join(jwlib.OWN, 'webview2-setup.exe')
        urllib.request.urlretrieve(WEBVIEW2, installer)
        step('Installing the WebView2 runtime (a few minutes)')
        wine(installer, '/silent', '/install', check=False)
        subprocess.run([jwlib.WINESERVER, '-k'], env=jwlib.ENV)
        wait()
        os.remove(installer)
        if not jwlib.runtime_folder():
            sys.exit('The WebView2 runtime did not install.')
    step('Applying the two settings the web view needs')
    # it crashes on start unless it believes it is on Windows 7 (only this program is told so)
    wine('reg', 'add', r'HKCU\Software\Wine\AppDefaults\msedgewebview2.exe', '/v', 'Version', '/d', 'win7', '/f')
    # the app passes its own browser options, so ours (above all the DevTools port) go in as a policy
    for hive in ('HKCU', 'HKLM'):
        wine('reg', 'add', hive + r'\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments',
             '/v', 'jw-library.exe', '/d', jwlib.ARGS, '/f')
    wait()
    # this Microsoft sign-in library crashes the runtime under Wine
    for dll in glob.glob(os.path.join(jwlib.PREFIX, 'drive_c/Program Files (x86)/Microsoft/Edge*/**/oneauth.dll'),
                         recursive=True):
        os.replace(dll, dll + '.disabled')


def get_chrome():
    """unpack Google's own package into our folder, for systems that have no browser we can use"""
    if jwlib.system_browser() or any(shutil.which(b) for b in jwlib.BROWSERS if b.startswith(jwlib.OWN)):
        return
    step('Downloading Google Chrome from Google (about 120 MB)')
    package = os.path.join(jwlib.OWN, 'chrome.deb')
    urllib.request.urlretrieve(CHROME, package)
    step('Unpacking Google Chrome')
    new = os.path.join(jwlib.OWN, 'chrome.new')
    shutil.rmtree(new, ignore_errors=True)
    with open(package, 'rb') as f:              # a .deb is an "ar" archive holding data.tar.*
        if f.read(8) != b'!<arch>\n':
            sys.exit('The Chrome download is not a Debian package.')
        while header := f.read(60):
            name, size = header[:16].decode().strip().rstrip('/'), int(header[48:58])
            if name.startswith('data.tar'):
                with tarfile.open(fileobj=io.BytesIO(f.read(size))) as tar:
                    # only the browser itself: the rest is for installing it system-wide
                    tar.extractall(new, filter='data',
                                   members=(m for m in tar if m.name.removeprefix('./').startswith('opt/')))
                break
            f.seek(size + size % 2, 1)
    os.remove(package)
    shutil.rmtree(os.path.join(jwlib.OWN, 'chrome'), ignore_errors=True)
    os.rename(new, os.path.join(jwlib.OWN, 'chrome'))
    if not any(map(shutil.which, jwlib.BROWSERS)):
        sys.exit('Google Chrome could not be unpacked.')


def build_helper():
    if os.path.isfile(PREBUILT):
        return
    for name in ('updater.py', 'download.py', 'install.py'):        # what updating later needs
        shutil.copy(os.path.join(HERE, name), os.path.join(jwlib.OWN, name))
    step('Building the helper that keeps the Wine window out of sight')
    subprocess.run(['x86_64-w64-mingw32-gcc', '-O2', '-mwindows', '-o', os.path.join(jwlib.OWN, 'hide.exe'),
                    os.path.join(HERE, 'hide.c')], check=True)
    shutil.copy(os.path.join(HERE, 'jwlib.py'), os.path.join(jwlib.OWN, 'jwlib.py'))


def ours(entry):
    try:
        with open(entry) as f:
            content = f.read()
    except OSError:
        return False
    # the second test recognizes entries written by earlier versions
    return 'X-JWLibraryLinux=true' in content or 'JW-Library-Linux' in content or 'jw-library-linux/jwlib.py' in content


def menu_entry():
    step('Adding the menu entry and the .jwpub file type')
    # named by its full path: desktops do not all pick up a new name in the icon folders
    icon = os.path.join(jwlib.OWN, 'icon.png')
    logo = os.path.join(jwlib.APPDIR, 'resources/icons/icon.png')
    if os.path.isfile(logo):        # taken from your own copy of the app
        shutil.copy(logo, icon)
    apps = os.path.join(DATA_HOME, 'applications')
    os.makedirs(apps, exist_ok=True)
    # A menu entry for JW Library that this did not make is left alone. The window is matched to that file name,
    # so ours goes under another one, marked to tell them apart.
    target = os.path.join(apps, DESKTOP)
    name = 'JW Library'
    if os.path.exists(target) and not ours(target):
        print('    There is already a "JW Library" menu entry; it is kept, and this one is added beside it.')
        target, name = os.path.join(apps, 'jw-library-linux.desktop'), 'JW Library (Linux launcher)'
    taken = os.path.basename(target) != DESKTOP
    with open(target, 'w') as f:
        command = f'"{APPIMAGE}"' if APPIMAGE else f'python3 -I "{os.path.join(jwlib.OWN, "jwlib.py")}"'
        f.write(f'''[Desktop Entry]
Type=Application
Name={name}
Exec={command} %F
Icon={icon}
Categories=Education;
Terminal=false
StartupWMClass=chrome-tauri.localhost__-Default
MimeType=application/x-jwpub;
X-JWLibraryLinux=true
Actions=update;rollback;remove;

[Desktop Action update]
Name=Check for updates
Name[es]=Buscar actualizaciones
Exec={command} --check-updates

[Desktop Action rollback]
Name=Go back to the previous version
Name[es]=Volver a la versión anterior
Exec={command} --rollback

[Desktop Action remove]
Name=Delete the previous version
Name[es]=Borrar la versión anterior
Exec={command} --remove-previous
''')
    mime = os.path.join(DATA_HOME, 'mime/packages')
    os.makedirs(mime, exist_ok=True)
    with open(os.path.join(mime, 'jw-library-linux.xml'), 'w') as f:
        f.write('''<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-jwpub">
    <comment>JW Library publication</comment>
    <glob pattern="*.jwpub" weight="80"/>
  </mime-type>
</mime-info>
''')
    for command in (['update-mime-database', os.path.dirname(mime)],
                    *([] if taken else [['xdg-mime', 'default', DESKTOP, 'application/x-jwpub']]), ['kbuildsycoca6'],
                    ['update-desktop-database', apps]):
        if shutil.which(command[0]):
            subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('package', nargs='?', help='.msixbundle, .msix or extracted folder (default: download it)')
    parser.add_argument('--no-menu', action='store_true', help='do not add a menu entry or file association')
    options = parser.parse_args()
    if options.package and not os.path.exists(options.package):
        sys.exit('Not found: ' + options.package)
    check()
    os.makedirs(jwlib.OWN, mode=0o700, exist_ok=True)
    fetched = None if options.package else os.path.join(jwlib.OWN, 'download')
    if fetched:
        step('Getting the app from Microsoft')
        shutil.rmtree(fetched, ignore_errors=True)
        try:
            package = download.download(fetched)
        except Exception as e:
            sys.exit(f'Download failed: {e}\nYou can also give the package yourself: python3 install.py PACKAGE')
    if APPIMAGE:
        get_chrome()
    install_app(options.package or package)
    if fetched:
        shutil.rmtree(fetched)
    setup_prefix()
    build_helper()
    if not options.no_menu:
        menu_entry()
    with open(os.path.join(jwlib.OWN, 'installed'), 'w') as f:      # only a finished installation counts
        f.write('ok\n')
    print('Done. Start "JW Library" from your menu, or run:',
          APPIMAGE or f'python3 -I {os.path.join(jwlib.OWN, "jwlib.py")}')


if __name__ == '__main__':
    main()
