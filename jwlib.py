#!/usr/bin/env python3
"""JW Library for Windows on Linux: its interface in a native browser window, its back end (unseen) under Wine.

The app is a Tauri program: a web interface shown by Microsoft's WebView2, and a Rust back end. Here a small library of
our own (shim/) takes WebView2's place under Wine: it draws nothing, and passes the back end's requests and scripts to
this program over a local connection. The browser uses this program as its proxy, and only the browser started here
may use it.
"""
import base64, fcntl, getpass, json, os, queue, re, secrets, shutil, signal, socket, struct, subprocess, sys
import tempfile, threading, time, urllib.parse, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.realpath(__file__))
OWN = os.environ.get('JWLIB_HOME') or os.path.join(
    os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share'), 'jw-library-linux')
PREFIX = os.path.join(OWN, 'prefix')        # a plain Wine prefix of its own
APPDIR = os.path.join(OWN, 'app')           # the files of the app's Store package (put there by install.py)
DATA = os.path.join(PREFIX, 'drive_c/users', getpass.getuser(), 'AppData/Local/org.jw.jwlibrary')
WINE = shutil.which('wine') or 'wine'
WINESERVER = shutil.which('wineserver') or 'wineserver'
# where distributions keep Wine's own Windows libraries
WINE_DLLS = ('/usr/lib64/wine-wow64/wine/x86_64-windows', '/usr/lib64/wine/x86_64-windows',
             '/usr/lib/wine/x86_64-windows', '/usr/lib/x86_64-linux-gnu/wine/x86_64-windows',
             '/opt/wine-staging/lib64/wine/x86_64-windows', '/opt/wine-staging/lib/wine/x86_64-windows')
# a Wine that is not the distribution's (the AppImage's) keeps them next to itself
WINE_DLLS = (os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(WINE))), 'lib/wine/x86_64-windows'),
             *WINE_DLLS)
BROWSERS = ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser',
            os.path.join(OWN, 'chrome/opt/google/chrome/google-chrome'))      # the AppImage's own download


# the stand-in for WebView2, put where the app looks for a "fixed version" runtime
WEBVIEW = '159.0.4402.78'
SHIM_DLL = os.path.join(HERE, 'EmbeddedBrowserWebView.dll')
SHIM_HOME = os.path.join(PREFIX, 'drive_c/jwshim', WEBVIEW, 'EBWebView/x64')
ENV = dict(os.environ, WINEPREFIX=PREFIX, WINEDEBUG='-all',
           WINEDLLOVERRIDES='mscoree,mshtml=d;winedbg.exe=d;winemenubuilder.exe=d;ole32=n,b',
           WEBVIEW2_BROWSER_EXECUTABLE_FOLDER=r'C:\jwshim' + '\\' + WEBVIEW)
OPEN = os.path.join(PREFIX, 'drive_c/jw-open')
browser = None  # the only process tree allowed to use the proxy
APP = 'http://tauri.localhost'
LOG = os.environ.get('JW_BRIDGE_LOG') == '1'


def descendants(root):
    parents = {}
    for d in os.listdir('/proc'):
        if d.isdigit():
            try:
                with open(f'/proc/{d}/stat') as f:
                    parents[int(d)] = int(f.read().rsplit(')', 1)[1].split()[1])
            except OSError:
                pass
    found, new = {root}, True
    while new:
        new = {p for p, q in parents.items() if q in found} - found
        found |= new
    return found


def from_browser(client, server):
    """is the other end of this local connection a socket held by the browser we started?"""
    if browser is None:
        return False
    inode = None
    with open('/proc/net/tcp') as f:
        for line in list(f)[1:]:
            v = line.split()
            if v[1] == '0100007F:%04X' % client and v[2] == '0100007F:%04X' % server:
                inode = v[9]
    if not inode:
        return False
    want = f'socket:[{inode}]'
    for _ in range(3):
        for pid in descendants(browser.pid):
            try:
                fds = os.listdir(f'/proc/{pid}/fd')
            except OSError:
                continue
            for fd in fds:
                try:        # each on its own: the browser closes files while we look
                    if os.readlink(f'/proc/{pid}/fd/{fd}') == want:
                        return True
                except OSError:
                    pass
        time.sleep(0.05)
    return False


def open_link(url):
    """web addresses only: anything else (files, other schemes) is refused"""
    if not isinstance(url, str) or urllib.parse.urlsplit(url).scheme not in ('http', 'https'):
        return {'err': 'address not allowed'}
    subprocess.Popen(['xdg-open', url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return {'ok': None}


def stage_files(paths):
    """copy publications named on the command line to where the app can read them"""
    os.makedirs(os.path.join(OPEN, 'new'), exist_ok=True)
    for path in paths:
        if not (path.lower().endswith('.jwpub') and os.path.isfile(path)):
            notify(f'Not a .jwpub file: {os.path.basename(path)}')
            continue
        name = os.path.basename(path)
        part = os.path.join(OPEN, name + '.part')
        shutil.copyfile(path, part)
        os.replace(part, os.path.join(OPEN, 'new', name))


announced = set()


def waiting():
    try:
        return sorted(os.listdir(os.path.join(OPEN, 'new')))
    except OSError:
        return []


def announce():
    """one notice to the window for each newly arrived file"""
    fresh = set(waiting()) - announced
    announced.update(fresh)
    return [{'open': True}] if fresh else []


def take_files():
    batch = []
    for name in waiting():
        spot = uuid.uuid4().hex
        os.makedirs(os.path.join(OPEN, 'taken', spot))
        os.replace(os.path.join(OPEN, 'new', name), os.path.join(OPEN, 'taken', spot, name))
        announced.discard(name)
        batch.append({'location': f'C:\\jw-open\\taken\\{spot}\\{name}', 'fileName': name})
    return [batch] if batch else []


# The app's own file windows would open under Wine, attached to a hidden window, and die there; the desktop's are
# shown instead. Titles come from the app, already in its language.
PICKERS = {     # command: (several files?, patterns, answer for "cancelled")
    'pick_backup_file_command': (False, '*.jwlibrary', None),
    'pick_importable_files_command': (True, '*.jwpub *.jwlplaylist *.jwlibrary *.mp4 *.m4v *.mp3 *.jpg *.jpeg *.png', []),
    'pick_importable_videos_command': (True, '*.mp4 *.m4v', []),
    'pick_importable_media_command': (False, '*.mp4 *.m4v *.mp3 *.jpg *.jpeg *.png', None),
    'pick_playlist_files_command': (True, '*.jwlplaylist', []),
    'pick_upgrade_package_command': (False, '*', None),
}

# command: (the command that builds the file without asking where to put it, its arguments, the file's extension)
SAVERS = {
    'export_backup_command': ('stage_backup_share_file_command', (), '.jwlibrary'),
    'save_staged_backup_command': (None, (), '.jwlibrary'),
    'export_playlist_command': ('stage_playlist_share_file_command', ('playlistId',), '.jwlplaylist'),
    'save_staged_playlist_command': (None, (), '.jwlplaylist'),
}


def dialog(title, patterns, several=False, save_as=None):
    """the desktop's own file window; the chosen paths, or [] if cancelled"""
    folder = os.path.expanduser('~')
    try:
        folder = subprocess.run(['xdg-user-dir', 'DOCUMENTS' if save_as else 'DOWNLOAD'], capture_output=True,
                                text=True).stdout.strip() or folder
    except OSError:
        pass
    start = os.path.join(folder, save_as) if save_as else folder + os.sep
    tools = ['kdialog', 'zenity']
    if 'KDE' not in os.environ.get('XDG_CURRENT_DESKTOP', '').upper():
        tools.reverse()
    tool = next((t for t in tools if shutil.which(t)), None)
    if tool == 'kdialog':
        command = ['kdialog', '--title', title, '--getsavefilename' if save_as else '--getopenfilename', start,
                   f'{title} ({patterns})']
        if several:
            command += ['--multiple', '--separate-output']
    elif tool == 'zenity':
        command = ['zenity', '--file-selection', '--title=' + title, '--filename=' + start,
                   f'--file-filter={title} | {patterns}']
        command += ['--save'] if save_as else ['--multiple', '--separator=\n'] if several else []
    else:
        notify('Install kdialog or zenity to choose files.')
        return []
    done = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return [line for line in done.stdout.split('\n') if line] if done.returncode == 0 else []


def lend(path):
    """a copy the app may read, and delete when it is done with it"""
    spot, name = uuid.uuid4().hex, os.path.basename(path)
    os.makedirs(os.path.join(OPEN, 'taken', spot))
    shutil.copyfile(path, os.path.join(OPEN, 'taken', spot, name))
    return {'location': f'C:\\jw-open\\taken\\{spot}\\{name}', 'fileName': name}


def linux_path(windows):
    windows = windows.removeprefix('\\\\?\\')
    if not windows.upper().startswith('C:\\'):
        raise ValueError('unexpected path ' + windows)
    return os.path.join(PREFIX, 'drive_c', *windows[3:].split('\\'))


def choose_files(command, args):
    several, patterns, nothing = PICKERS[command]
    names = args.get('filterName') or args.get('filterNames') or 'JW Library'
    title = next(iter(names.values()), 'JW Library') if isinstance(names, dict) else str(names)
    chosen = [lend(p) for p in dialog(title, patterns, several)]
    return {'ok': (chosen if several else chosen[0]) if chosen else nothing}


ready = threading.Event()       # set once the app under Wine can be talked to
progress_note = ['']            # what the loading page says meanwhile

SPLASH = r'''<!doctype html><meta charset="utf-8"><title>JW Library</title>
<link rel="icon" type="image/png" href="/__bridge/icon.png">
<style>
 body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:28px;
      background:#121212;color:#bbb;font:16px system-ui,sans-serif}
 img{width:96px;height:96px;border-radius:18px}
 i{width:34px;height:34px;border:3px solid #333;border-top-color:#8d6bc4;border-radius:50%;animation:turn .9s linear infinite}
 @keyframes turn{to{transform:rotate(360deg)}}
</style>
<img src="/__bridge/icon.png" alt=""><i></i><p id="t"></p>
<script>
 document.getElementById('t').textContent = navigator.language.startsWith('es') ? 'Abriendo…' : 'Starting…';
 (async function wait(){
   try{ const s=await (await fetch('/__bridge/ready',{cache:'no-store'})).json(); if(s.ready){ location.replace('/'); return }
        if(s.message) document.getElementById('t').textContent=s.message }catch(e){}
   setTimeout(wait,500) })();
</script>'''.encode()


def notify(text):
    try:
        subprocess.Popen(['notify-send', '-a', 'JW Library', '-i', 'jw-library-linux', 'JW Library', text])
    except OSError:
        pass


def quiet(args, **kw):
    return subprocess.Popen(args, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True, **kw)


def patch_ole32():
    """Give the prefix an ole32 whose RevokeDragDrop does nothing.

    The app revokes drag and drop on its web view's window, which belongs to another process; plain Wine then reads
    that process's pointer and crashes, on some starts and not others. Rebuilt from the installed Wine's own file, so
    a Wine update is followed.
    """
    source = next((p for p in (os.path.join(d, 'ole32.dll') for d in WINE_DLLS) if os.path.isfile(p)), None)
    if not source:
        raise RuntimeError("Wine's ole32.dll was not found; add its folder to WINE_DLLS")
    with open(source, 'rb') as f:
        dll = bytearray(f.read())
    u16 = lambda o: struct.unpack_from('<H', dll, o)[0]
    u32 = lambda o: struct.unpack_from('<I', dll, o)[0]
    pe = u32(0x3c)
    optional = pe + 24
    sections = [struct.unpack_from('<IIII', dll, optional + u16(pe + 20) + 40 * i + 8) for i in range(u16(pe + 6))]

    def at(rva):
        return next(raw + rva - start for size, start, _, raw in sections if start <= rva < start + size)

    exports = at(u32(optional + 112))
    names, ordinals, functions = (at(u32(exports + o)) for o in (32, 36, 28))
    for i in range(u32(exports + 24)):
        name = at(u32(names + 4 * i))
        if dll[name:dll.index(0, name)] == b'RevokeDragDrop':
            entry = at(u32(functions + 4 * u16(ordinals + 2 * i)))
            dll[entry:entry + 3] = b'\x31\xc0\xc3'      # return S_OK
            break
    else:
        raise RuntimeError("this Wine's ole32 does not have the expected function")
    dll = bytes(dll).replace(b'Wine builtin DLL', b'Wine private DLL')    # so the prefix's copy is the one loaded
    target = os.path.join(PREFIX, 'drive_c/windows/system32/ole32.dll')
    with open(target, 'rb') as f:
        if f.read() == dll:
            return
    with open(target + '.new', 'wb') as f:
        f.write(dll)
    os.replace(target + '.new', target)


def stop_engine(engine):
    """ends everything in this prefix, and only this one"""
    for option in ('-k', '-w'):     # and wait until it is really gone before anything is started again
        subprocess.run([WINESERVER, option], env=ENV, stderr=subprocess.DEVNULL, timeout=30)


DEB = 'https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb'
RPM = 'https://dl.google.com/linux/direct/google-chrome-stable_current_x86_64.rpm'


def distro():
    """'debian', 'fedora' or '' (anything else), from /etc/os-release"""
    words = []
    try:
        with open('/etc/os-release') as f:
            for line in f:
                key, _, value = line.strip().partition('=')
                if key in ('ID', 'ID_LIKE'):
                    words += value.strip('"\'').split()
    except OSError:
        pass
    if {'ubuntu', 'debian'} & set(words):
        return 'debian'
    return 'fedora' if {'fedora', 'rhel'} & set(words) else ''


# set by Ubuntu 23.10 and later: programs in a home folder may not create the sandbox a browser needs
RESTRICTION = '/proc/sys/kernel/apparmor_restrict_unprivileged_userns'


def is_snap(path):
    """a snap browser cannot keep its profile in our folder"""
    if path.startswith('/snap/') or os.path.realpath(path) == '/usr/bin/snap':
        return True
    try:
        with open(path, 'rb') as f:                 # Ubuntu's chromium-browser is a script that starts the snap
            head = f.read(4096)
    except OSError:
        return False
    return head.startswith(b'#!') and b'/snap/bin/' in head


def system_browser():
    return next((p for p in filter(None, map(shutil.which, BROWSERS))
                 if not p.startswith(OWN + os.sep) and not is_snap(p)), None)


def needs_browser_first():
    """True when no installed browser will do and a downloaded one would not be allowed to run"""
    if system_browser():
        return False
    try:
        with open(RESTRICTION) as f:
            return f.read().strip() == '1'
    except OSError:
        return False


def browser_help(family, spanish, log, before=False):
    """title, explanation and commands for a browser that does not start"""
    commands = {'debian': f'wget {DEB}\nsudo apt install ./{DEB.rsplit("/", 1)[1]}',
                'fedora': f'sudo dnf install {RPM}'}.get(family, '')
    if spanish:
        title = 'JW Library no se puede abrir'
        why = ('Lo más probable es que tu sistema no permita ejecutar un navegador guardado en tu carpeta personal '
               '(pasa en Ubuntu).' if family == 'debian' else 'El navegador se cerró al arrancar.')
        fix = ('Instala Google Chrome con estos comandos en una terminal y vuelve a abrir JW Library:' if commands else
               'Instala Google Chrome o Chromium desde el gestor de software de tu sistema y vuelve a abrir JW Library.')
        rest = f'No se pierde nada ni se vuelve a descargar la app.\nDetalle del error: {log}'
        if before:
            title = 'Primero instala Google Chrome'
            why = ('Tu sistema no permite ejecutar un navegador guardado en tu carpeta personal, así que JW Library '
                   'necesita un Google Chrome instalado en el sistema.')
            rest = 'Todavía no se ha descargado nada.'
    else:
        title = 'JW Library cannot open'
        why = ('Most likely your system does not let a browser stored in your home folder run (Ubuntu does this).'
               if family == 'debian' else 'The browser closed as soon as it started.')
        fix = ('Install Google Chrome with these commands in a terminal, then open JW Library again:' if commands else
               "Install Google Chrome or Chromium from your system's software manager, then open JW Library again.")
        rest = f'Nothing is lost and the app is not downloaded again.\nError details: {log}'
        if before:
            title = 'Install Google Chrome first'
            why = ('Your system does not let a browser stored in your home folder run, so JW Library needs Google '
                   'Chrome installed on the system.')
            rest = 'Nothing has been downloaded yet.'
    return title, f'{why}\n\n{fix}', commands, rest


def show_browser_help(before=False):
    language = os.environ.get('LC_ALL') or os.environ.get('LC_MESSAGES') or os.environ.get('LANG') or ''
    spanish = language.lower().startswith('es')
    title, text, commands, rest = browser_help(distro(), spanish, os.path.join(OWN, 'browser.log'), before)
    body = '\n\n'.join(part for part in (title, text, commands, rest) if part)
    print(body, flush=True)
    copier = next((c for c in (['wl-copy'], ['xclip', '-selection', 'clipboard'], ['xsel', '-ib'])
                   if commands and shutil.which(c[0])), None)
    if shutil.which('zenity'):          # the text can be selected and copied from the box
        command = ['zenity', '--text-info', '--title=' + title, '--width=760', '--height=420']
        if copier:
            command += ['--ok-label=' + ('Copiar comandos' if spanish else 'Copy commands'),
                        '--cancel-label=' + ('Cerrar' if spanish else 'Close')]
        if subprocess.run(command, input=body, text=True).returncode == 0 and copier:
            subprocess.run(copier, input=commands, text=True)
    elif shutil.which('kdialog'):
        with tempfile.NamedTemporaryFile('w', suffix='.txt') as f:
            f.write(body)
            f.flush()
            subprocess.run(['kdialog', '--title', title, '--textbox', f.name, '760', '420'])
    else:
        notify(f'{title}. ' + (commands or text))


def find_browser():
    # the system's own first; failing that, whatever there is, including our download
    found = system_browser() or next(filter(None, map(shutil.which, BROWSERS)), None)
    if not found:
        raise RuntimeError('Google Chrome or Chromium is required')
    return found


def browser_starts(browser_path):
    """a quick run without a window, to tell a browser the system will not let run"""
    with tempfile.TemporaryDirectory() as scratch, open(os.path.join(OWN, 'browser.log'), 'w') as log:
        try:
            return subprocess.run([browser_path, '--headless', '--disable-gpu', '--no-first-run',
                                   '--user-data-dir=' + scratch, '--dump-dom', 'about:blank'],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log,
                                  timeout=60).returncode == 0
        except subprocess.TimeoutExpired:
            return True                 # slow is not the same as broken
        except OSError as e:
            log.write(str(e))
            return False


def place_shim():
    """(re)put our library in the prefix: this also brings an installation made by an earlier version up to date"""
    if not os.path.isfile(SHIM_DLL):
        raise RuntimeError('EmbeddedBrowserWebView.dll is missing; run install.py again')
    os.makedirs(SHIM_HOME, exist_ok=True)
    target = os.path.join(SHIM_HOME, 'EmbeddedBrowserWebView.dll')
    shutil.copyfile(SHIM_DLL, target + '.new')
    os.replace(target + '.new', target)


class Engine:
    """the app under Wine, reached through the stand-in library that calls us"""

    def __init__(self):
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(4)
        self.secret = secrets.token_hex(24)
        self.lock, self.next, self.waiting = threading.Lock(), 0, {}
        self.sock = None
        self.ready = threading.Event()
        # by the number of the app's web view: its start-up scripts, its label, and scripts waiting for its window
        self.init, self.labels, self.queues, self.boxes = {}, {}, {}, threading.Lock()
        self.lost = lambda: None
        self.key = ''

    def start(self, abort):
        stop_engine(None)
        self.init.clear()
        self.labels.clear()
        self.queues.clear()
        self.ready.clear()
        env = dict(ENV, JW_SHIM=f'{self.listener.getsockname()[1]}:{self.secret}')
        with open(os.path.join(OWN, 'wine.log'), 'w') as log:
            self.process = subprocess.Popen([WINE, 'jw-library.exe'],
                                            cwd=APPDIR, env=dict(env, WINEDEBUG='err+all,fixme-all'),
                                            start_new_session=True, stdin=subprocess.DEVNULL, stdout=log,
                                            stderr=subprocess.STDOUT)
        time.sleep(1)
        subprocess.Popen([WINE, os.path.join(HERE, 'hide.exe')], env=ENV, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.listener.settimeout(1)
        end = time.time() + 60
        while time.time() < end and not abort() and self.process.poll() is None:
            try:
                sock, _ = self.listener.accept()
            except TimeoutError:
                continue
            sock.settimeout(10)
            stream = sock.makefile('rb')
            if not secrets.compare_digest(stream.readline(128).strip(), self.secret.encode()):
                sock.close()        # not our library
                continue
            sock.settimeout(None)
            self.sock = sock
            threading.Thread(target=self._read, args=(stream,), daemon=True).start()
            if self.ready.wait(60):
                return
            break
        raise RuntimeError('the app under Wine did not start')

    def _read(self, stream):
        try:
            while True:
                kind = stream.read(1)
                ident, status, alen = struct.unpack('<III', stream.read(12))
                a = stream.read(alen)
                blen, = struct.unpack('<I', stream.read(4))
                body = stream.read(blen)
                if kind == b'R':
                    slot = self.waiting.pop(ident, None)
                    if slot:
                        slot[1] = (status, a.decode('utf-8', 'replace'), body)
                        slot[0].set()
                elif kind == b'S':
                    self.script(status, a.decode('utf-8', 'replace'))
                elif kind == b'I':
                    text = a.decode('utf-8', 'replace')
                    self.init.setdefault(status, []).append(text)
                    label = re.search(r'currentWindow: \{ label: "([^"]+)"', text)
                    if label:
                        self.labels[status] = label.group(1)
                    found = re.search(r"__TAURI_INVOKE_KEY__ = JSON\.parse\('(\".*?\")'\)", text)
                    if found:
                        self.key = json.loads(found.group(1).replace("\\'", "'"))
                elif kind == b'N':
                    if status == 1:
                        self.ready.set()
                    else:                   # a further window of the app's: give it one of the browser's
                        url = urllib.parse.urlsplit(a.decode('utf-8', 'replace'))
                        address = APP + (url.path or '/') + '?jwview=%d' % status
                        self.script(1, 'window.open(%s,"jwview%d","popup,width=1000,height=750")'
                                    % (json.dumps(address), status))
                elif kind == b'C':
                    self.labels.pop(status, None)
                    self.script(status, 'window.close()')
        except (OSError, struct.error):
            for slot in list(self.waiting.values()):
                slot[0].set()
            self.lost()

    def request(self, method, url, headers, body=b'', timeout=900, view=1):
        """(status, [(header, value)], body), answered by the app"""
        slot = [threading.Event(), None]
        head = ''.join(f'{k}: {v}\n' for k, v in headers if '\n' not in k + v).encode()
        with self.lock:
            self.next += 1
            ident = self.next
            self.waiting[ident] = slot
            frame = struct.pack('<II', ident, view)
            for block in (method.encode(), url.encode(), head, body):
                frame += struct.pack('<I', len(block)) + block
            self.sock.sendall(frame)
        if not slot[0].wait(timeout) or not slot[1]:
            self.waiting.pop(ident, None)
            raise TimeoutError('the app under Wine did not answer')
        status, text, data = slot[1]
        pairs = [tuple(x.strip() for x in line.split(':', 1)) for line in text.splitlines() if ':' in line]
        return status, pairs, data

    def emit(self, event):
        """an event of the app's own, raised from our side"""
        self.request('POST', 'http://ipc.localhost/plugin%3Aevent%7Cemit',
                     [('Origin', APP), ('Content-Type', 'application/json'), ('Tauri-Callback', '1'),
                      ('Tauri-Error', '2'), ('Tauri-Invoke-Key', self.key)],
                     json.dumps({'event': event, 'payload': None}).encode(), 30)

    # scripts for the browser windows
    def queue(self, view):
        with self.boxes:
            return self.queues.setdefault(view, queue.Queue())

    def script(self, view, text):
        if LOG:
            print('script', view, text[:160].replace(chr(10), ' '), flush=True)
        self.queue(view).put(text)

    def events(self, view):
        box = self.queue(view)
        out = []
        try:
            out.append(box.get(timeout=5))
            while not box.empty():
                out.append(box.get_nowait())
        except queue.Empty:
            pass
        return out


class Control:
    """our own private line to the browser, to do what a web page cannot do to its window (minimize, full screen).

    It is a pair of pipes only the two processes hold; no port is opened.
    """

    def __init__(self):
        theirs_in, self.out = os.pipe()     # the browser reads commands on its descriptor 3
        self.in_, theirs_out = os.pipe()    # and answers on 4
        self.theirs = (theirs_in, theirs_out)
        self.lock, self.next, self.buffer = threading.Lock(), 0, b''

    def hand_over(self):
        """runs in the child, before it becomes the browser"""
        high = [fcntl.fcntl(fd, fcntl.F_DUPFD, 20) for fd in self.theirs]
        os.dup2(high[0], 3)
        os.dup2(high[1], 4)

    def started(self):
        for fd in self.theirs:
            os.close(fd)

    def _call(self, method, params, session=None):
        self.next += 1
        message = {'id': self.next, 'method': method, 'params': params}
        if session:
            message['sessionId'] = session
        os.write(self.out, json.dumps(message).encode() + b'\0')
        while True:
            while b'\0' not in self.buffer:
                chunk = os.read(self.in_, 65536)
                if not chunk:
                    raise OSError('the browser closed')
                self.buffer += chunk
            raw, self.buffer = self.buffer.split(b'\0', 1)
            answer = json.loads(raw)
            if answer.get('id') == self.next:
                if 'error' in answer:
                    raise OSError(answer['error'].get('message'))
                return answer.get('result', {})

    def window(self, label):
        """the browser's id and state for the app's window of that name"""
        for target in self._call('Target.getTargets', {})['targetInfos']:
            if target['type'] != 'page' or not target['url'].startswith(APP):
                continue
            session = self._call('Target.attachToTarget', {'targetId': target['targetId'], 'flatten': True})['sessionId']
            name = self._call('Runtime.evaluate', {'expression': 'window.__TAURI_INTERNALS__.metadata.currentWindow.label',
                                                   'returnByValue': True}, session)['result'].get('value')
            self._call('Target.detachFromTarget', {'sessionId': session})
            if name == label:
                found = self._call('Browser.getWindowForTarget', {'targetId': target['targetId']})
                return found['windowId'], found['bounds'].get('windowState', 'normal')
        return None, 'normal'

    def act(self, command, label, value):
        """a window command of the app's; returns what it expects back"""
        with self.lock:
            ident, state = self.window(label)
            if ident is None:
                return False if command.startswith('is_') else None
            def set_state(new):
                self._call('Browser.setWindowBounds', {'windowId': ident, 'bounds': {'windowState': new}})
            if command == 'is_fullscreen':
                return state == 'fullscreen'
            if command == 'is_maximized':
                return state == 'maximized'
            if command == 'is_minimized':
                return state == 'minimized'
            wanted = {'set_fullscreen': 'fullscreen' if value else 'normal',
                      'set_simple_fullscreen': 'fullscreen' if value else 'normal',
                      'minimize': 'minimized', 'unminimize': 'normal', 'maximize': 'maximized', 'unmaximize': 'normal',
                      'toggle_maximize': 'normal' if state == 'maximized' else 'maximized'}[command]
            if wanted != state:
                if state != 'normal' and wanted != 'normal':
                    set_state('normal')     # the browser only goes between states by way of this one
                    for _ in range(30):     # and the desktop takes a moment: a request made too soon is lost
                        time.sleep(0.1)
                        if self._call('Browser.getWindowBounds', {'windowId': ident})['bounds'].get('windowState') == 'normal':
                            break
                    time.sleep(0.4)
                set_state(wanted)
            return None


WINDOW_COMMANDS = {'set_fullscreen', 'set_simple_fullscreen', 'is_fullscreen', 'minimize', 'unminimize', 'is_minimized',
                   'maximize', 'unmaximize', 'toggle_maximize', 'is_maximized'}
control = None


# after the app's own scripts: fetch the ones it runs later
GLUE = r'''(()=>{ if(window.__jwGlue) return; window.__jwGlue=true;
  const view=__VIEW__;
  if(view>1){ const real=window.fetch.bind(window);       // the app must know which of its windows is asking
    window.fetch=(input,init={})=>{ if(String(input.url||input).startsWith('http://ipc.localhost/')){
        const headers=new Headers(init.headers||{}); headers.set('x-jw-view',view); init={...init,headers} }
      return real(input,init) };
    addEventListener('pagehide',()=>navigator.sendBeacon('/__bridge/closed?v='+view)) }
  window.chrome=window.chrome||{}; window.chrome.webview={postMessage:s=>console.warn('postMessage not relayed',String(s).slice(0,200)),
    addEventListener(){},removeEventListener(){}};
  (async()=>{ for(;;){ try{ for(const s of await (await fetch('/__bridge/events?v='+view)).json()){ try{ (0,eval)(s) }catch(e){ console.warn(e) } } }
    catch(e){ await new Promise(r=>setTimeout(r,1000)) } } })();
})();'''

engine = None
IPC_ANSWER = [('Access-Control-Allow-Origin', '*'), ('Access-Control-Expose-Headers', 'Tauri-Response'),
              ('Content-Type', 'application/json')]


def init_js(view):
    return ('\n;\n'.join(engine.init.get(view, [])) + '\n;\n' + GLUE.replace('__VIEW__', str(view))).encode()


def view_of(query, default=1):
    values = urllib.parse.parse_qs(query)
    found = values.get('jwview') or values.get('v')
    return int(found[0]) if found and found[0].isdigit() else default


def window_closed(view):
    """the person closed one of the further windows: tell the app, so that it forgets it too"""
    label = engine.labels.pop(view, None)
    if label:
        engine.request('POST', 'http://ipc.localhost/plugin%3Awindow%7Cdestroy',
                       [('Origin', APP), ('Content-Type', 'application/json'), ('Tauri-Callback', '1'),
                        ('Tauri-Error', '2'), ('Tauri-Invoke-Key', engine.key)],
                       json.dumps({'label': label}).encode(), 30)


def save_file(command, args, headers):
    """let the app build the file, then put it where the person says"""
    stage, needed, extension = SAVERS[command]
    staged = args.get('stagedPath')
    if not staged:
        status, pairs, data = engine.request('POST', 'http://ipc.localhost/' + stage, headers,
                                             json.dumps({k: args.get(k) for k in needed}).encode())
        if dict((k.lower(), v) for k, v in pairs).get('tauri-response') != 'ok':
            return {'err': data.decode('utf-8', 'replace')}
        staged = json.loads(data)
    source = linux_path(staged)
    title = str(args.get('filterName') or 'JW Library')
    chosen = dialog(title, '*' + extension, save_as=os.path.basename(source))
    if not chosen:
        return {'ok': None}
    target = chosen[0] if chosen[0].lower().endswith(extension) else chosen[0] + extension
    shutil.copyfile(source, target)
    return {'ok': target}


def share(options, view):
    """Linux has no share sheet: text and links go to the clipboard, files are saved wherever the person says"""
    language = os.environ.get('LC_ALL') or os.environ.get('LC_MESSAGES') or os.environ.get('LANG') or ''
    spanish = language.lower().startswith('es')
    paths = [linux_path(p) for p in options.get('filePaths') or []]
    files = [(os.path.basename(f.get('name') or 'file'), base64.b64decode(f['data']), None)
             for f in options.get('files') or []]
    files += [(os.path.basename(p), None, p) for p in paths]
    title = options.get('title') or ('Compartir' if spanish else 'Share')
    for name, data, source in files:
        extension = os.path.splitext(name)[1] or ''
        chosen = dialog(title, '*' + extension, save_as=name)
        if not chosen:
            break
        if source:
            shutil.copyfile(source, chosen[0])
        else:
            with open(chosen[0], 'wb') as f:
                f.write(data)
    words = '\n'.join(dict.fromkeys(w for w in (options.get('text'), options.get('url')) if w))
    if words and not files:
        # the window asking was just clicked, so it may write to the clipboard; if not, show the text to copy
        engine.script(view, 'navigator.clipboard.writeText(%s).catch(()=>prompt("",%s))' % (json.dumps(words), json.dumps(words)))
        notify('Copiado al portapapeles.' if spanish else 'Copied to the clipboard.')
    return {'ok': {'customAction': None}}


def handled_here(command, args, headers, view=1):
    """commands that must happen on the Linux side; None if the app should get it"""
    label = args.get('label') if isinstance(args, dict) else None
    if command == 'open_url_in_browser_command':
        return open_link(args.get('url'))
    if command in PICKERS:
        return choose_files(command, args)
    if command == 'plugin:vnidrop-share|can_share':
        return {'ok': {'value': True}}
    if command == 'plugin:vnidrop-share|share':
        return share(args.get('options') or {}, view)
    if command in SAVERS:
        return save_file(command, args, headers)
    if command == 'take_pending_opened_files_command':
        return {'ok': take_files()}
    plugin, _, action = command.partition('|')
    if plugin == 'plugin:window' and action in WINDOW_COMMANDS:     # the window is the browser's, not Wine's
        return {'ok': control.act(action, label or 'main', args.get('value'))}
    return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.allowed = from_browser(self.client_address[1], self.server.server_address[1])

    def log_message(self, *a):
        pass

    def reply(self, status, headers, body):
        try:
            self.respond(status, headers, body)
        except ConnectionError:         # the browser gave up on a connection it had opened in advance
            self.close_connection = True

    def respond(self, status, headers, body):
        self.send_response(status)
        for k, v in headers:
            if k.lower() not in ('content-length', 'content-encoding', 'transfer-encoding', 'connection',
                                 'content-security-policy'):
                self.send_header(k, v)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, value):
        return self.reply(200, [('Content-Type', 'application/json')], json.dumps(value).encode())

    def handle_any(self):
        length = int(self.headers.get('Content-Length') or 0)
        data = self.rfile.read(length) if length else b''
        url = urllib.parse.urlsplit(self.path)
        if not self.allowed:
            print('refused', self.path[:80], flush=True)
            return self.reply(403, [], b'')
        if not (url.hostname or '').endswith('.localhost'):
            return self.reply(403, [], b'')
        try:
            if url.hostname == 'tauri.localhost':
                if url.path == '/__bridge/ready':
                    return self.json({'ready': ready.is_set(), 'message': progress_note[0]})
                if url.path == '/__bridge/icon.png':
                    with open(os.path.join(APPDIR, 'resources/icons/icon.png'), 'rb') as f:
                        return self.reply(200, [('Content-Type', 'image/png')], f.read())
                if not ready.is_set():
                    if url.path != '/':
                        return self.reply(503, [], b'')
                    return self.reply(200, [('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')],
                                      SPLASH)
                if url.path == '/__bridge/init.js':
                    return self.reply(200, [('Content-Type', 'text/javascript'), ('Cache-Control', 'no-store')],
                                      init_js(view_of(url.query)))
                if url.path == '/__bridge/events':
                    return self.json(engine.events(view_of(url.query)))
                if url.path == '/__bridge/closed':
                    window_closed(view_of(url.query, 0))
                    return self.json(True)
            headers = [(k, v) for k, v in self.headers.items()
                       if k.lower() in ('origin', 'content-type', 'accept', 'range') or k.lower().startswith('tauri-')]
            command = urllib.parse.unquote(url.path[1:]) if url.hostname == 'ipc.localhost' else ''
            asked = self.headers.get('x-jw-view', '')
            view = int(asked) if asked.isdigit() else 1
            if command and self.command == 'POST':
                try:
                    args = json.loads(data or b'{}')
                except ValueError:
                    args = {}
                out = handled_here(command, args, headers, view)
                if out is not None:
                    ok = 'err' not in out
                    return self.reply(200, IPC_ANSWER + [('Tauri-Response', 'ok' if ok else 'error')],
                                      json.dumps(out.get('ok') if ok else out['err']).encode())
            status, pairs, body = engine.request(self.command, self.path, headers, data, view=view)
            kind = dict((k.lower(), v) for k, v in pairs)
            if url.hostname == 'tauri.localhost' and kind.get('content-type', '').startswith('text/html'):
                extra = (b'<link rel="icon" type="image/png" href="/__bridge/icon.png">'
                         b'<script src="/__bridge/init.js?v=%d"></script>' % view_of(url.query))
                body = body.replace(b'<head>', b'<head>' + extra, 1)
            if LOG:
                failed = command and kind.get('tauri-response') == 'error'
                print(status, self.command, (command or self.path)[:100], len(body),
                      body[:150] if failed else '', flush=True)
            self.reply(status, pairs, body)
        except Exception as e:
            print('error', self.path[:120], str(e)[:200], flush=True)
            self.reply(502, [], str(e).encode())

    do_GET = do_POST = do_PUT = do_HEAD = do_DELETE = do_OPTIONS = handle_any

    def do_CONNECT(self):
        # HTTPS to the internet (streams, images, the catalogue): a plain tunnel, nothing is looked at
        if not self.allowed:
            if LOG:
                print('refused', self.path[:80], flush=True)
            return self.reply(403, [], b'')
        host, _, port = self.path.rpartition(':')
        try:
            far = socket.create_connection((host, int(port)), timeout=30)
        except OSError:
            return self.reply(502, [], b'')
        self.send_response(200, 'Connection established')
        self.end_headers()
        self.close_connection = True
        near = self.connection
        far.settimeout(None)

        def pump(a, b):
            try:
                while True:
                    chunk = a.recv(65536)
                    if not chunk:
                        break
                    b.sendall(chunk)
            except OSError:
                pass
            finally:
                for s in (a, b):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        t = threading.Thread(target=pump, args=(far, near), daemon=True)
        t.start()
        pump(near, far)
        t.join()
        far.close()



def main():
    global engine, browser, control
    import updater
    this = sys.modules[__name__]
    mode = next((a for a in sys.argv[1:] if a.startswith('--')), '')
    files = [a for a in sys.argv[1:] if not a.startswith('--')]
    os.makedirs(OWN, mode=0o700, exist_ok=True)
    stage_files(files)
    lock = open(os.path.join(OWN, 'lock'), 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        if mode:
            updater.tell(this, updater.text('Cierra JW Library primero.', 'Close JW Library first.'))
        elif not files:             # otherwise the open window picks the files up by itself
            notify('Already open.')
        return
    shutil.rmtree(os.path.join(OPEN, 'taken'), ignore_errors=True)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *a: sys.exit(0))
    try:
        done, update = updater.before_start(this, mode)
        if done:
            return
        chrome = find_browser()
        # only the copy downloaded into our folder is in doubt: find out before starting anything else
        if chrome.startswith(OWN + os.sep) and not browser_starts(chrome):
            show_browser_help()
            return
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        args = [chrome, '--user-data-dir=' + os.path.join(OWN, 'profile'), '--no-first-run',
                '--no-default-browser-check', '--disable-background-mode', '--disable-popup-blocking', '--disable-features=Translate',
                '--password-store=basic', f'--proxy-server=http://127.0.0.1:{server.server_address[1]}',
                '--proxy-bypass-list=<-loopback>;127.0.0.1', '--remote-debugging-pipe', f'--app={APP}/']
        control = Control()
        if os.environ.get('JW_CHROME_DEBUG'):      # only for testing: lets local programs drive the window
            args += ['--remote-debugging-port=' + os.environ['JW_CHROME_DEBUG'], '--remote-allow-origins=*']
        with open(os.path.join(OWN, 'browser.log'), 'w') as log:
            browser = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log,
                                       preexec_fn=control.hand_over, close_fds=False)    # our files are not inherited
        control.started()
        opened = time.time()

        # the window is already up, showing that it is loading; now the app behind it
        if update:
            updater.apply(this, update, lambda words: progress_note.__setitem__(0, words))
            progress_note[0] = ''
        patch_ole32()
        place_shim()
        engine = Engine()

        def start():
            try:
                engine.start(lambda: browser.poll() is not None)
            except RuntimeError:
                if browser.poll() is not None:
                    raise
                engine.start(lambda: browser.poll() is not None)      # one more try

        try:
            start()
        except RuntimeError:
            if browser.poll() is not None:
                return                      # the window was closed while starting
            if not updater.failed_start(this):
                raise
            start()

        def lost():
            notify('The engine under Wine closed. Open the app again.')
            browser.terminate()
        engine.lost = lost
        ready.set()
        updater.started(this)
        print('ready', flush=True)

        def inbox():                        # files opened from Linux while the window is up
            while browser.poll() is None:
                if announce():
                    engine.emit('file-opened')
                time.sleep(1)
        threading.Thread(target=inbox, daemon=True).start()
        status = browser.wait()
        engine.lost = lambda: None
        if status and time.time() - opened < 15:      # any browser that dies on arrival
            show_browser_help()
    except Exception as e:
        import traceback
        traceback.print_exc()
        print('failed:', e, flush=True)
        notify(f'Could not start: {e}')
    finally:
        if browser and browser.poll() is None:
            browser.terminate()
        if engine:
            engine.lost = lambda: None
            stop_engine(engine)


if __name__ == '__main__':
    main()
