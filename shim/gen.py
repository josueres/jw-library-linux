# from WebView2.h: every interface's method names, and which parameters are outputs (to be zeroed)
# Only needed to regenerate table.h and stubs.h for a newer WebView2:
#     python3 gen.py path/to/WebView2.h      (from the Microsoft.Web.WebView2 NuGet package)
import re, sys
h = open(sys.argv[1], encoding='utf-8', errors='replace').read()
ifaces = {}
for m in re.finditer(r'typedef struct (ICoreWebView2\w*)Vtbl\s*\{(.*?)\}\s*\1Vtbl;', h, re.S):
    name, body = m.group(1), m.group(2)
    methods = []
    for f in re.finditer(r'\(\s*STDMETHODCALLTYPE\s*\*(\w+)\s*\)\s*\((.*?)\);', body, re.S):
        params = [re.sub(r'/\*.*?\*/', '', p).strip() for p in f.group(2).split(',')][1:]
        outs = []; objs = []
        for p in params:
            t = p.rsplit(' ', 1)[0].replace('const ', 'C').strip()
            star = p.count('*')
            kind = 0
            if not p.startswith('const') and star and not re.search(r'\bLPCWSTR\b', p):
                if star >= 2 or 'LPWSTR *' in p or 'HWND *' in p: kind = 8
                elif re.search(r'\b(EventRegistrationToken|UINT64|double)\b', p): kind = 8
                elif re.search(r'\b(BOOL|INT|UINT|UINT32|int|HRESULT|COREWEBVIEW2_\w+)\b', p): kind = 4
            made = re.match(r'(ICoreWebView2\w*)\s*\*\s*\*', p)
            if made: objs.append('"%s"' % made.group(1))
            elif re.match(r'LPWSTR\s*\*(?!\s*\*)', p): objs.append('""')
            else: objs.append('0')
            outs.append(kind)
        methods.append((f.group(1), outs, objs))
    ifaces[name] = methods
iids = {n: g for g, n in re.findall(r'MIDL_INTERFACE\("([0-9a-fA-F-]{36})"\)\s*(ICoreWebView2\w*)', h)}
with open('table.h', 'w') as out:
    longest = max(len(v) for v in ifaces.values())
    out.write(f'#define SLOTS {longest}\n')
    for n, ms in ifaces.items():
        out.write(f'static const struct method m_{n}[] = {{' + ','.join(
            '{"%s",{%s},{%s}}' % (mn, ','.join(map(str, (o + [0] * 8)[:8])), ','.join((b + ['0'] * 8)[:8])) for mn, o, b in ms) + '};\n')
    out.write('static const struct iface IFACES[] = {\n')
    for n, ms in ifaces.items():
        g = iids.get(n, '00000000-0000-0000-0000-000000000000')
        b = g.replace('-', '')
        guid = '{0x%s,0x%s,0x%s,{%s}}' % (b[:8], b[8:12], b[12:16], ','.join('0x' + b[i:i + 2] for i in range(16, 32, 2)))
        out.write(f'  {{"{n}",{guid},m_{n},{len(ms)}}},\n')
    out.write('};\n')
with open('stubs.h', 'w') as out:
    for i in range(longest):
        out.write(f'STUB({i})\n')
    out.write('static void *const STUBTABLE[] = {' + ','.join(f's{i}' for i in range(longest)) + '};\n')
print(len(ifaces), 'interfaces,', longest, 'slots max,', len(iids), 'IIDs')
