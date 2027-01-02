#!/usr/bin/env python3
"""JW Library on Linux: its web front end in a native browser window, its Tauri back end running (unseen) under Wine.

Running this starts both, and closing the window ends both. The browser uses this program as its HTTP proxy: pages and
images are fetched by the page inside Wine (over the DevTools protocol); a small shim in the browser stands in for
Tauri and relays every command to the real one. Only the browser started here may use the proxy.
"""
import base64, fcntl, getpass, json, os, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.realpath(__file__))
OWN = os.environ.get('JWLIB_HOME') or os.path.join(
    os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share'), 'jw-library-linux')
PREFIX = os.path.join(OWN, 'prefix')        # a plain Wine prefix of its own
APPDIR = os.path.join(OWN, 'app')           # the files of the app's Store package (put there by install.py)
PORT_FILE = os.path.join(PREFIX, 'drive_c/users', getpass.getuser(),
                         'AppData/Local/org.jw.jwlibrary/EBWebView/DevToolsActivePort')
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


def runtime_folder():
    """Windows path of the WebView2 runtime installed in the prefix"""
    base = os.path.join(PREFIX, 'drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application')
    found = [d for d in (os.listdir(base) if os.path.isdir(base) else [])
             if os.path.isfile(os.path.join(base, d, 'msedgewebview2.exe'))]
    if not found:
        return ''
    newest = max(found, key=lambda v: [int(n) for n in v.split('.')])
    return 'C:\\Program Files (x86)\\Microsoft\\EdgeWebView\\Application\\' + newest


# also set in the prefix's registry, which is what the app's web engine obeys
ARGS = ('--remote-debugging-port=0 --disable-gpu --disable-background-timer-throttling '
        '--disable-renderer-backgrounding --disable-backgrounding-occluded-windows')
ENV = dict(os.environ, WINEPREFIX=PREFIX, WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree,mshtml=d;winedbg.exe=d;winemenubuilder.exe=d;ole32=n,b',
           WEBVIEW2_BROWSER_EXECUTABLE_FOLDER=runtime_folder(), WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=ARGS)
# files opened from Linux wait here, as copies, until the window asks for them (the app may delete what it is given)
OPEN = os.path.join(PREFIX, 'drive_c/jw-open')
CDP = 0         # chosen by the browser in Wine at each start
browser = None  # the only process tree allowed to use the proxy
APP = 'http://tauri.localhost'
LOG = os.environ.get('JW_BRIDGE_LOG') == '1'


class Wine:
    """one DevTools connection to the page in Wine; calls may overlap"""

    def __init__(self):
        self.lost = lambda: None
        page = [p for p in json.load(urllib.request.urlopen(f'http://127.0.0.1:{CDP}/json', timeout=5))
                if p['type'] == 'page' and p['url'].startswith(APP)][0]
        path = page['webSocketDebuggerUrl'].split(str(CDP), 1)[1]
        self.sock = socket.create_connection(('127.0.0.1', CDP), timeout=None)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(f'GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{CDP}\r\nUpgrade: websocket\r\n'
                          f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
        self.file = self.sock.makefile('rb')
        assert b'101' in self.file.readline()
        while self.file.readline() not in (b'\r\n', b''):
            pass
        self.lock, self.next, self.waiting = threading.Lock(), 0, {}
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            self._messages()
        except (OSError, ValueError):
            self.lost()

    def _messages(self):
        buf = b''
        while True:
            b0, b1 = self.file.read(2)
            n = b1 & 127
            if n == 126:
                n = struct.unpack('>H', self.file.read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self.file.read(8))[0]
            buf += self.file.read(n)
            if b0 & 0x80:
                msg, buf = json.loads(buf), b''
                slot = self.waiting.pop(msg.get('id'), None)
                if slot:
                    slot[1] = msg
                    slot[0].set()

    def eval(self, expr, timeout=120):
        result = self.call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': True}, timeout)
        if 'exceptionDetails' in result:
            raise RuntimeError(result['exceptionDetails'].get('exception', {}).get('description', 'error'))
        return result.get('result', {}).get('value')

    def call(self, method, params, timeout=120):
        slot = [threading.Event(), None]
        with self.lock:
            self.next += 1
            ident = self.next
            self.waiting[ident] = slot
            data = json.dumps({'id': ident, 'method': method, 'params': params}).encode()
            n = len(data)
            head = b'\x81' + (bytes([0x80 | n]) if n < 126 else
                              bytes([0x80 | 126]) + struct.pack('>H', n) if n < 65536 else
                              bytes([0x80 | 127]) + struct.pack('>Q', n))
            mask = os.urandom(4)
            key = int.from_bytes((mask * (n // 4 + 1))[:n], 'big')
            self.sock.sendall(head + mask + (int.from_bytes(data, 'big') ^ key).to_bytes(n, 'big'))
        if not slot[0].wait(timeout):
            raise TimeoutError('the app under Wine did not answer')
        return slot[1].get('result', {})


# helpers installed in the page inside Wine
WINE_SIDE = r'''(()=>{ if(window.__br) return true; const T=window.__TAURI_INTERNALS__;
const b64=u=>{let s='';for(let i=0;i<u.length;i+=32768)s+=String.fromCharCode.apply(null,u.subarray(i,i+32768));return btoa(s)};
const unb64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const boxes=new Map(); const box=c=>{ if(!boxes.has(c)) boxes.set(c,{q:[],wake:null}); return boxes.get(c) }; const ids=new Map();
const relay=(remote,c)=>{ if(!ids.has(remote)) ids.set(remote,T.transformCallback(p=>{const b=box(c); b.q.push({id:remote,payload:enc(p)}); if(b.wake){b.wake();b.wake=null}})); return ids.get(remote) };
const enc=v=>v instanceof ArrayBuffer?{__bin:b64(new Uint8Array(v))}:ArrayBuffer.isView(v)?{__bin:b64(new Uint8Array(v.buffer,v.byteOffset,v.byteLength))}:v;
const dec=(v,c)=>{ if(typeof v==='string'&&v.startsWith('__CHANNEL__:')) return '__CHANNEL__:'+relay(+v.slice(12),c);
  if(Array.isArray(v)) return v.map(x=>dec(x,c));
  if(v&&typeof v==='object'){ if('__bin' in v) return unb64(v.__bin); const o={}; for(const k in v) o[k]=dec(v[k],c); return o } return v };
window.__br={
 async invoke(cmd,args,opts,c){ let a=dec(args,c); if(cmd==='plugin:event|listen') a.handler=relay(a.handler,c);
   try{ return {ok:enc(await T.invoke(cmd,a,opts))} }catch(e){ return {err:e instanceof Error?String(e):e} } },
 async events(c){ const b=box(c); if(!b.q.length) await new Promise(r=>{b.wake=r; setTimeout(r,5000)}); return b.q.splice(0) },
 async fetch(url,method,headers,body){ const r=await fetch(url,{method,headers,body:body?unb64(body):undefined});
   return {status:r.status, headers:[...r.headers], body:b64(new Uint8Array(await r.arrayBuffer()))} },
};
return true })()'''

# the stand-in for Tauri in the native browser
SHIM = r'''(()=>{ const info=__INFO__;
const b64=u=>{let s='';for(let i=0;i<u.length;i+=32768)s+=String.fromCharCode.apply(null,u.subarray(i,i+32768));return btoa(s)};
const unb64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const callbacks=new Map();
const openers=new Set();
const client=crypto.randomUUID();
const label=window.name||'main';
if(label!=='main') info.metadata={currentWindow:{label},currentWebview:{label,windowLabel:label}};
// a second window is a browser window: the one under Wine is hidden and must not be touched by it
function local(cmd,args){
  if(label==='main'&&cmd==='plugin:event|listen'&&args.event==='file-opened') openers.add(args.handler);
  if(cmd==='plugin:webview|create_webview_window'){ const o=args.options||{};
    window.open(new URL(o.url||'/',location.origin).href, o.label||'w'+Date.now(), 'popup,width='+Math.round(o.width||1000)+',height='+Math.round(o.height||750));
    return {value:null} }
  if(label==='main') return null;
  if(cmd==='plugin:window|close'||cmd==='plugin:window|destroy'||cmd==='plugin:webview|webview_close'){ window.close(); return {value:null} }
  if(cmd==='plugin:window|set_title'){ document.title=args.value; return {value:null} }
  if(args&&args.label===label) args.label='main';
  if(cmd==='plugin:event|listen') args.target={kind:'Any'};
  return null }
function transformCallback(cb,once){ const id=crypto.getRandomValues(new Uint32Array(1))[0];
  callbacks.set(id,p=>{ if(once) callbacks.delete(id); cb&&cb(p) }); return id }
function plain(v){ if(v instanceof ArrayBuffer) return {__bin:b64(new Uint8Array(v))};
  if(ArrayBuffer.isView(v)) return {__bin:b64(new Uint8Array(v.buffer,v.byteOffset,v.byteLength))};
  if(v&&typeof v==='object'){ if(typeof v.__TAURI_TO_IPC_KEY__==='function') return plain(v.__TAURI_TO_IPC_KEY__());
    if(typeof v.toJSON==='function') return plain(v.toJSON());
    if(v instanceof Map) v=Object.fromEntries(v);
    if(Array.isArray(v)) return v.map(plain); const o={}; for(const k in v) o[k]=plain(v[k]); return o } return v }
const back=v=>v&&typeof v==='object'&&'__bin' in v?unb64(v.__bin).buffer:v;
async function invoke(cmd,args={},opts){ const here=local(cmd,args); if(here) return here.value;
  const r=await (await fetch('/__bridge/invoke',{method:'POST',
    body:JSON.stringify({client,cmd,args:plain(args),opts:opts?{headers:opts.headers?Object.fromEntries(new Headers(opts.headers)):undefined}:undefined})})).json();
  if('err' in r) throw r.err; return back(r.ok) }
Object.defineProperty(window,'__TAURI_INTERNALS__',{value:{plugins:info.plugins,metadata:info.metadata,invoke,transformCallback,
  unregisterCallback:id=>callbacks.delete(id), runCallback:(id,p)=>{const f=callbacks.get(id); f&&f(p)},
  convertFileSrc:(path,protocol='asset')=>'http://'+protocol+'.localhost/'+encodeURIComponent(path), ipc:()=>{}}});
window.__TAURI_EVENT_PLUGIN_INTERNALS__={unregisterListener:(e,id)=>callbacks.delete(id)};
if(info.os) window.__TAURI_OS_PLUGIN_INTERNALS__=info.os;
window.isTauri=true;
(async()=>{ for(;;){ try{ for(const ev of await (await fetch('/__bridge/events?c='+client)).json()){ if(ev.open){ for(const id of openers){ const g=callbacks.get(id); g&&g({event:'file-opened',id:0,payload:null}) } continue }
      const f=callbacks.get(ev.id); f&&f(back(ev.payload)) } }
  catch(e){ await new Promise(r=>setTimeout(r,1000)) } } })();
})();'''

wine = None
info = None


def prepare():
    global info
    # The page under Wine must not run the app as well: two front ends act on the same events and, for one, both
    # install each download, which fails. It is sent to a plain file of the app's own origin, where Tauri is still
    # reachable but nothing else runs. The page's policy would forbid fetching the app's files from there.
    wine.call('Page.enable', {})
    wine.call('Page.setBypassCSP', {'enabled': True})
    wine.call('Page.navigate', {'url': APP + '/favicon.ico'})
    for _ in range(60):
        time.sleep(0.5)
        try:
            if wine.eval('location.pathname === "/favicon.ico" && document.readyState === "complete" '
                         '&& !!window.__TAURI_INTERNALS__'):
                break
        except Exception:
            pass
    else:
        raise RuntimeError('could not prepare the page under Wine')
    wine.eval(WINE_SIDE)
    # Tauri defines some of these as non-enumerable (the path separator among them), which a plain copy drops
    info = wine.eval('(()=>{const all=o=>o&&typeof o==="object"&&!Array.isArray(o)?'
                     'Object.fromEntries(Object.getOwnPropertyNames(o).map(k=>[k,all(o[k])])):o;'
                     'return {plugins:all(window.__TAURI_INTERNALS__.plugins),'
                     'metadata:all(window.__TAURI_INTERNALS__.metadata),'
                     'os:all(window.__TAURI_OS_PLUGIN_INTERNALS__)||null}})()')
    if LOG:
        print('info', json.dumps(info), flush=True)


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

    def handle_any(self):
        length = int(self.headers.get('Content-Length') or 0)
        data = self.rfile.read(length) if length else b''
        url = urllib.parse.urlsplit(self.path)
        if not self.allowed:
            print('refused', self.path[:80], flush=True)
            return self.reply(403, [], b'')
        try:
            if url.hostname == 'tauri.localhost' and url.path == '/__bridge/icon.png':
                # the window's icon: the logo that comes with this copy of the app
                with open(os.path.join(APPDIR, 'resources/icons/icon.png'), 'rb') as f:
                    return self.reply(200, [('Content-Type', 'image/png')], f.read())
            if url.hostname == 'tauri.localhost' and url.path == '/__bridge/ready':
                return self.reply(200, [('Content-Type', 'application/json')], json.dumps({'ready': ready.is_set(), 'message': progress_note[0]}).encode())
            if not ready.is_set() and not url.path.startswith('/__bridge/'):
                if url.hostname != 'tauri.localhost' or url.path != '/':
                    return self.reply(503, [], b'')
                return self.reply(200, [('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')], SPLASH)
            if url.hostname == 'tauri.localhost' and url.path == '/__bridge/invoke':
                req = json.loads(data)
                if req['cmd'] == 'open_url_in_browser_command':     # Wine has no browser to offer: use Linux's
                    out = open_link((req.get('args') or {}).get('url'))
                elif req['cmd'] in PICKERS:
                    out = choose_files(req['cmd'], req.get('args') or {})
                elif req['cmd'] in ('export_backup_command', 'save_staged_backup_command'):
                    out = save_backup(req.get('args') or {}, str(req.get('client')))
                elif req['cmd'] == 'take_pending_opened_files_command':
                    out = {'ok': take_files()}
                else:
                    out = wine.eval('window.__br.invoke(%s,%s,%s,%s)' % (
                        json.dumps(req['cmd']), json.dumps(req.get('args') or {}), json.dumps(req.get('opts') or {}),
                        json.dumps(str(req.get('client')))))
                if LOG or 'err' in (out or {}):
                    print('invoke', req['cmd'], 'ERR %s' % out['err'] if 'err' in out else '', flush=True)
                if LOG and any(w in req['cmd'] for w in ('http', 'download', 'install', 'path', 'dir', 'fs', 'package')):
                    print('  args', json.dumps(req.get('args'))[:300], '\n  ->', json.dumps(out)[:300], flush=True)
                return self.reply(200, [('Content-Type', 'application/json')], json.dumps(out).encode())
            if url.hostname == 'tauri.localhost' and url.path == '/__bridge/events':
                return self.reply(200, [('Content-Type', 'application/json')],
                                  json.dumps(wine.eval('window.__br.events(%s)' % json.dumps(url.query[2:])) + announce()).encode())
            if not (url.hostname or '').endswith('.localhost'):
                return self.reply(403, [], b'')     # only the app's own origins are relayed
            wanted = {k: v for k, v in self.headers.items() if k.lower() in ('content-type', 'range', 'accept')}
            r = wine.eval('window.__br.fetch(%s,%s,%s,%s)' % (
                json.dumps(self.path), json.dumps(self.command), json.dumps(wanted),
                json.dumps(base64.b64encode(data).decode() if data else None)))
            body = base64.b64decode(r['body'])
            kind = dict(r['headers']).get('content-type', '')
            if kind.startswith('text/html'):
                shim = '<link rel="icon" type="image/png" href="/__bridge/icon.png"><script>' + SHIM.replace('__INFO__', json.dumps(info)) + '</script>'
                body = body.replace(b'<head>', b'<head>' + shim.encode(), 1)
            if LOG:
                print(r['status'], self.command, self.path[:120], len(body), flush=True)
            self.reply(r['status'], r['headers'], body)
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


def save_backup(args, client):
    """let the app build the backup, then put it where the person says"""
    staged = args.get('stagedPath')
    if not staged:
        made = wine.eval('window.__br.invoke("stage_backup_share_file_command",{},{},%s)' % json.dumps(client))
        if 'err' in made:
            return made
        staged = made['ok']
    source = linux_path(staged)
    title = str(args.get('filterName') or 'JW Library')
    chosen = dialog(title, '*.jwlibrary', save_as=os.path.basename(source))
    if not chosen:
        return {'ok': None}
    target = chosen[0] if chosen[0].lower().endswith('.jwlibrary') else chosen[0] + '.jwlibrary'
    shutil.copyfile(source, target)
    return {'ok': target}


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


def start_engine(again=True):
    """run the app under Wine and wait for its page"""
    global CDP
    stop_engine(None)       # leftovers of a crash
    if os.path.exists(PORT_FILE):
        os.remove(PORT_FILE)
    with open(os.path.join(OWN, 'wine.log'), 'w') as log:       # the last start only, for when one fails
        engine = subprocess.Popen([WINE, 'jw-library.exe'], cwd=APPDIR, start_new_session=True,
                                  env=dict(ENV, WINEDEBUG='err+all,fixme-all'), stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=subprocess.STDOUT)
    time.sleep(2)
    quiet([WINE, os.path.join(HERE, 'hide.exe')])
    for _ in range(45):
        time.sleep(1)
        if browser is not None and browser.poll() is not None:
            return engine               # the window was closed: nothing left to start for
        if engine.poll() is not None:
            break
        try:
            with open(PORT_FILE) as f:
                CDP = int(f.readline())
            if any(p['type'] == 'page' and p['url'].startswith(APP)
                   for p in json.load(urllib.request.urlopen(f'http://127.0.0.1:{CDP}/json', timeout=5))):
                time.sleep(1)
                if engine.poll() is None:
                    return engine
        except (OSError, ValueError):
            pass
    stop_engine(engine)
    if again:
        print('retrying', flush=True)
        return start_engine(again=False)
    raise RuntimeError('the app under Wine did not start')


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


def main():
    global wine, browser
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
    engine = None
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
                '--proxy-bypass-list=<-loopback>;127.0.0.1', f'--app={APP}/']
        if os.environ.get('JW_CHROME_DEBUG'):      # only for testing: lets local programs drive the window
            args += ['--remote-debugging-port=' + os.environ['JW_CHROME_DEBUG'], '--remote-allow-origins=*']
        with open(os.path.join(OWN, 'browser.log'), 'w') as log:
            browser = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
        opened = time.time()

        # the window is already up, showing that it is loading; now the app behind it
        if update:
            updater.apply(this, update, lambda words: progress_note.__setitem__(0, words))
            progress_note[0] = ''
        patch_ole32()
        try:
            engine = start_engine()
        except RuntimeError:
            if not updater.failed_start(this):
                raise
            engine = start_engine()
        if browser.poll() is None:
            wine = Wine()
            prepare()

        def lost():
            notify('The engine under Wine closed. Open the app again.')
            browser.terminate()
        if wine:
            wine.lost = lost
        ready.set()
        updater.started(this)
        print('ready', flush=True)
        status = browser.wait()
        if wine:
            wine.lost = lambda: None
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
            stop_engine(engine)


if __name__ == '__main__':
    main()
