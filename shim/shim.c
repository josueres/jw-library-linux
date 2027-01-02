/* A stand-in for WebView2 that draws nothing. The app thinks it is talking to its web view; in fact every request
 * and script goes over a local connection to the bridge, which shows the interface in a Linux browser. */
#define COBJMACROS
#include <winsock2.h>
#include <windows.h>
#include <shlwapi.h>
#include <objbase.h>
#include <stdio.h>
#include <stdint.h>

struct method { const char *name; unsigned char out[8]; const char *obj[8]; };
struct iface { const char *name; GUID iid; const struct method *methods; int count; };
#include "table.h"
struct obj { void **vtbl; const struct iface *iface; struct req *req; IStream *stream; long extra; LONG refs; int view; };
/* one request from the browser, alive while any object handed to the app points at it */
struct req { LONG refs; UINT32 id, view; WCHAR *method, *url; int count; WCHAR **name, **value; BYTE *body; UINT32 size; };
typedef uintptr_t U;


static int logging;
static void logf_(const char *fmt, ...)
{
    FILE *f;
    va_list ap;
    if (!logging || !(f = fopen("C:\\shim.log", "a"))) return;
    va_start(ap, fmt);
    vfprintf(f, fmt, ap);
    va_end(ap);
    fputc('\n', f);
    fclose(f);
}

static struct obj *make(const char *name);

/* ---- the line to the bridge on Linux ------------------------------------- */
static SOCKET line = INVALID_SOCKET;
static CRITICAL_SECTION sending;
static HWND pump;
#define VIEWS 32
static void *on_request[VIEWS];         /* one web view per window of the app's */
static struct obj *views[VIEWS];
static LONG last_view;

static int put(const void *data, UINT32 size)
{
    const char *p = data;
    while (size)
    {
        int n = send(line, p, size, 0);
        if (n <= 0) return 0;
        p += n; size -= n;
    }
    return 1;
}
static int take(void *data, UINT32 size)
{
    char *p = data;
    while (size)
    {
        int n = recv(line, p, size, 0);
        if (n <= 0) return 0;
        p += n; size -= n;
    }
    return 1;
}
/* to the bridge: type, id, status, then two blocks of bytes */
static void tell(char type, UINT32 id, UINT32 status, const void *a, UINT32 alen, const void *b, UINT32 blen)
{
    UINT32 h[3] = {id, status, alen};
    EnterCriticalSection(&sending);
    if (line != INVALID_SOCKET)
    {
        put(&type, 1); put(h, sizeof(h)); put(a, alen); put(&blen, 4); put(b, blen);
    }
    LeaveCriticalSection(&sending);
}
static char *utf8(const WCHAR *s, UINT32 *len)
{
    int n = WideCharToMultiByte(CP_UTF8, 0, s ? s : L"", -1, NULL, 0, NULL, NULL);
    char *u = malloc(n);
    WideCharToMultiByte(CP_UTF8, 0, s ? s : L"", -1, u, n, NULL, NULL);
    *len = n - 1;
    return u;
}
static void tell_text(char type, int view, const WCHAR *text)
{
    UINT32 n;
    char *u = utf8(text, &n);
    tell(type, 0, view, u, n, NULL, 0);
    free(u);
}
static WCHAR *wide(const char *s, int n)
{
    int w = MultiByteToWideChar(CP_UTF8, 0, s, n, NULL, 0);
    WCHAR *r = calloc(w + 1, sizeof(WCHAR));
    MultiByteToWideChar(CP_UTF8, 0, s, n, r, w);
    return r;
}
static char *take_block(UINT32 *size)
{
    char *p;
    if (!take(size, 4)) return NULL;
    p = calloc(*size + 1, 1);
    if (!take(p, *size)) { free(p); return NULL; }
    return p;
}

static void req_release(struct req *r)
{
    int i;
    if (!r || InterlockedDecrement(&r->refs)) return;
    for (i = 0; i < r->count; i++) { free(r->name[i]); free(r->value[i]); }
    free(r->name); free(r->value); free(r->method); free(r->url); free(r->body); free(r);
}

/* requests arrive on this thread and are handed to the app on its own */
static DWORD WINAPI listen_thread(void *unused)
{
    for (;;)
    {
        struct req *r = calloc(1, sizeof(*r));
        UINT32 n, hn;
        char *m, *u, *h, *at, *end;
        if (!take(&r->id, 4) || !take(&r->view, 4) || !(m = take_block(&n))) break;
        r->method = wide(m, -1); free(m);
        if (!(u = take_block(&n))) break;
        r->url = wide(u, -1); free(u);
        if (!(h = take_block(&hn))) break;
        for (at = h; (end = strchr(at, '\n')); at = end + 1)
        {
            char *sep = strstr(at, ": ");
            *end = 0;
            if (!sep) continue;
            *sep = 0;
            r->name = realloc(r->name, (r->count + 1) * sizeof(WCHAR *));
            r->value = realloc(r->value, (r->count + 1) * sizeof(WCHAR *));
            r->name[r->count] = wide(at, -1);
            r->value[r->count++] = wide(sep + 2, -1);
        }
        free(h);
        if (!(r->body = (BYTE *)take_block(&r->size))) break;
        r->refs = 1;
        PostMessageW(pump, WM_APP + 1, 0, (LPARAM)r);
    }
    ExitProcess(0);     /* the bridge is gone: nothing can reach the app any more */
    return 0;
}

/* completion handlers are called from the message loop, as the real one does */
struct later { void *handler; HRESULT hr; void *result; };
static LRESULT CALLBACK pump_proc(HWND w, UINT msg, WPARAM wp, LPARAM lp)
{
    if (msg == WM_APP)
    {
        struct later *l = (struct later *)lp;
        void **vt = *(void ***)l->handler;
        ((HRESULT (WINAPI *)(void *, HRESULT, void *))vt[3])(l->handler, l->hr, l->result);
        ((ULONG (WINAPI *)(void *))vt[2])(l->handler);
        free(l);
        return 0;
    }
    if (msg == WM_APP + 1)
    {
        struct req *r = (struct req *)lp;
        UINT32 v = r->view < VIEWS && on_request[r->view] ? r->view : 1;
        if (on_request[v])
        {
            struct obj *args = make("ICoreWebView2WebResourceRequestedEventArgs");
            args->req = r;      /* takes over the reference */
            ((HRESULT (WINAPI *)(void *, void *, void *))(*(void ***)on_request[v])[3])(on_request[v], views[v], args);
            ((ULONG (WINAPI *)(void *))(*(void ***)args)[2])(args);
        }
        else { tell('R', r->id, 503, NULL, 0, NULL, 0); req_release(r); }
        return 0;
    }
    return DefWindowProcW(w, msg, wp, lp);
}
static void complete(void *handler, HRESULT hr, void *result)
{
    struct later *l = malloc(sizeof(*l));
    l->handler = handler; l->hr = hr; l->result = result;
    ((ULONG (WINAPI *)(void *))(*(void ***)handler)[1])(handler);
    PostMessageW(pump, WM_APP, 0, (LPARAM)l);
}

static void open_line(void)
{
    WCHAR spec[128], *sep;
    char token[96];
    UINT32 n;
    char *t;
    WSADATA wsa;
    struct sockaddr_in to = {0};
    WNDCLASSW wc = {0};

    if (pump) return;
    logging = GetEnvironmentVariableW(L"JW_SHIM_LOG", NULL, 0) != 0;
    InitializeCriticalSection(&sending);
    wc.lpfnWndProc = pump_proc; wc.lpszClassName = L"jwshim"; wc.hInstance = GetModuleHandleW(NULL);
    RegisterClassW(&wc);
    pump = CreateWindowExW(0, L"jwshim", NULL, 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, wc.hInstance, NULL);

    /* JW_SHIM=port:secret; we call the bridge, nothing listens here */
    if (!GetEnvironmentVariableW(L"JW_SHIM", spec, 128) || !(sep = wcschr(spec, L':'))) return;
    *sep = 0;
    WSAStartup(MAKEWORD(2, 2), &wsa);
    line = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    to.sin_family = AF_INET;
    to.sin_port = htons((unsigned short)_wtoi(spec));
    to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(line, (struct sockaddr *)&to, sizeof(to))) { closesocket(line); line = INVALID_SOCKET; return; }
    t = utf8(sep + 1, &n);
    snprintf(token, sizeof(token), "%s\n", t);
    put(token, strlen(token));
    free(t);
    CloseHandle(CreateThread(NULL, 0, listen_thread, NULL, 0, NULL));
}

static WCHAR *dup_co(const WCHAR *s)
{
    WCHAR *r = CoTaskMemAlloc((wcslen(s) + 1) * sizeof(WCHAR));
    wcscpy(r, s);
    return r;
}
static struct obj *with(struct obj *o, struct req *r)
{
    if (r) { InterlockedIncrement(&r->refs); o->req = r; }
    return o;
}
static int find(struct req *r, const WCHAR *name)
{
    int i;
    for (i = 0; r && i < r->count; i++) if (!_wcsicmp(r->name[i], name)) return i;
    return -1;
}
static void respond(struct obj *args, struct obj *response)
{
    BYTE *data = NULL;
    ULONG got = 0;
    char *headers = NULL;
    UINT32 hlen = 0;
    if (!args->req) return;
    if (response && response->stream)
    {
        STATSTG st = {0};
        LARGE_INTEGER zero = {{0}};
        ULONG total, n;
        IStream_Stat(response->stream, &st, STATFLAG_NONAME);
        total = (ULONG)st.cbSize.QuadPart;
        data = malloc(total ? total : 1);
        IStream_Seek(response->stream, zero, STREAM_SEEK_SET, NULL);
        while (got < total && SUCCEEDED(IStream_Read(response->stream, data + got, total - got, &n)) && n) got += n;
    }
    if (response && response->req) headers = utf8(response->req->url, &hlen);
    tell('R', args->req->id, response ? response->extra : 500, headers, hlen, data, got);
    free(headers); free(data);
}

/* the methods that must do something; the rest say "done" and hand out empty things */
static int special(struct obj *o, const char *m, U a, U b, U c, U d, U e, HRESULT *hr)
{
    struct req *r = o->req;
    *hr = S_OK;
    if (!strcmp(m, "CreateCoreWebView2Controller") || !strcmp(m, "CreateCoreWebView2ControllerWithOptions"))
    {
        struct obj *controller = make("ICoreWebView2Controller");
        controller->view = InterlockedIncrement(&last_view);
        complete((void *)(strstr(m, "WithOptions") ? c : b), S_OK, controller);
        return 1;
    }
    if (!strcmp(m, "get_BrowserVersionString")) { *(WCHAR **)a = dup_co(L"159.0.4402.78"); return 1; }
    if (!strcmp(m, "get_UserAgent")) { *(WCHAR **)a = dup_co(L"Mozilla/5.0 Edg/159.0.0.0"); return 1; }
    if (!strcmp(m, "get_Source")) { *(WCHAR **)a = dup_co(L"http://tauri.localhost/"); return 1; }
    if (!strcmp(m, "Navigate")) { tell_text('N', o->view, (WCHAR *)a); return 1; }
    if (!strcmp(m, "Close") && o->view)
    {
        tell('C', 0, o->view, NULL, 0, NULL, 0);
        if (o->view < VIEWS) on_request[o->view] = NULL;
        return 1;
    }
    if (!strcmp(m, "ExecuteScript"))
    {
        tell_text('S', o->view, (WCHAR *)a);
        if (b) complete((void *)b, S_OK, (void *)L"null");
        return 1;
    }
    if (!strcmp(m, "ExecuteScriptWithResult"))          /* how the app's events arrive */
    {
        tell_text('S', o->view, (WCHAR *)a);
        if (b) complete((void *)b, S_OK, make("ICoreWebView2ExecuteScriptResult"));
        return 1;
    }
    if (!strcmp(m, "get_Succeeded")) { *(BOOL *)a = TRUE; return 1; }
    if (!strcmp(m, "get_ResultAsJson")) { *(WCHAR **)a = dup_co(L"null"); return 1; }
    if (!strcmp(m, "AddScriptToExecuteOnDocumentCreated"))
    {
        tell_text('I', o->view, (WCHAR *)a);
        if (b) complete((void *)b, S_OK, (void *)L"1");
        return 1;
    }
    if (!strcmp(m, "add_WebResourceRequested"))
    {
        if (o->view < VIEWS) { on_request[o->view] = (void *)a; views[o->view] = o; }
        InterlockedIncrement(&o->refs);
        ((ULONG (WINAPI *)(void *))(*(void ***)a)[1])((void *)a);
        return 1;
    }
    if (!strcmp(m, "get_Request") && r) { *(void **)a = with(make("ICoreWebView2WebResourceRequest"), r); return 1; }
    if (!strcmp(m, "get_ResourceContext")) { *(int *)a = 0; return 1; }
    if (!strcmp(m, "get_Uri") && r) { *(WCHAR **)a = dup_co(r->url); return 1; }
    if (!strcmp(m, "get_Method") && r) { *(WCHAR **)a = dup_co(r->method); return 1; }
    if (!strcmp(m, "get_Content") && r) { *(void **)a = SHCreateMemStream(r->body, r->size); return 1; }
    if (!strcmp(m, "get_Headers") && r) { *(void **)a = with(make("ICoreWebView2HttpRequestHeaders"), r); return 1; }
    if (!strcmp(m, "GetIterator") && r) { *(void **)a = with(make("ICoreWebView2HttpHeadersCollectionIterator"), r); return 1; }
    if (!strcmp(m, "get_HasCurrentHeader")) { *(BOOL *)a = r && o->extra < r->count; return 1; }
    if (!strcmp(m, "GetCurrentHeader"))
    {
        if (!r || o->extra >= r->count) { *hr = E_BOUNDS; return 1; }
        *(WCHAR **)a = dup_co(r->name[o->extra]); *(WCHAR **)b = dup_co(r->value[o->extra]);
        return 1;
    }
    if (!strcmp(m, "MoveNext")) { o->extra++; if (a) *(BOOL *)a = r && o->extra < r->count; return 1; }
    if (!strcmp(m, "GetHeader"))
    {
        int i = find(r, (WCHAR *)a);
        if (i < 0) { *hr = E_INVALIDARG; return 1; }
        *(WCHAR **)b = dup_co(r->value[i]);
        return 1;
    }
    if (!strcmp(m, "Contains")) { *(BOOL *)b = find(r, (WCHAR *)a) >= 0; return 1; }
    if (!strcmp(m, "CreateWebResourceResponse"))         /* content, status, reason, headers, out */
    {
        struct obj *made = make("ICoreWebView2WebResourceResponse");
        struct req *head = calloc(1, sizeof(*head));
        head->refs = 1; head->url = _wcsdup(d ? (WCHAR *)d : L"");      /* the headers, kept as text */
        made->req = head; made->extra = (long)b;
        if ((made->stream = (IStream *)a)) IStream_AddRef(made->stream);
        *(void **)e = made;
        return 1;
    }
    if (!strcmp(m, "put_Response")) { respond(o, (struct obj *)a); return 1; }
    return 0;
}

static HRESULT dispatch(struct obj *o, int slot, U a, U b, U c, U d, U e, U f, U g, U h)
{
    const struct method *m = slot < o->iface->count ? &o->iface->methods[slot] : NULL;
    U args[8] = {a, b, c, d, e, f, g, h};
    HRESULT hr;
    int i;

    if (!m) return E_NOTIMPL;
    logf_("%s.%s", o->iface->name, m->name);
    for (i = 0; i < 8; i++)
        if (m->out[i] && args[i]) memset((void *)args[i], 0, m->out[i]);
    if (special(o, m->name, a, b, c, d, e, &hr)) return hr;
    for (i = 0; i < 8; i++)        /* whatever else it hands out: an object of that kind, or an empty string */
        if (m->obj[i] && args[i])
        {
            if (!m->obj[i][0]) *(void **)args[i] = dup_co(L"");
            else
            {
                struct obj *made = make(m->obj[i]);
                if (made) made->view = o->view;         /* what a view hands out belongs to it */
                *(void **)args[i] = made;
            }
        }
    return S_OK;
}

static HRESULT WINAPI q(struct obj *o, REFIID iid, void **out)
{
    unsigned i;
    if (IsEqualGUID(iid, &IID_IUnknown)) { InterlockedIncrement(&o->refs); *out = o; return S_OK; }
    for (i = 0; i < ARRAYSIZE(IFACES); i++)
        if (IsEqualGUID(iid, &IFACES[i].iid))
        {
            struct obj *n = with(make(IFACES[i].name), o->req);
            n->extra = o->extra;
            n->view = o->view;
            *out = n;
            return S_OK;
        }
    logf_("QueryInterface %s: unknown {%08lx}", o->iface->name, iid->Data1);
    *out = NULL;
    return E_NOINTERFACE;
}
static ULONG WINAPI add_ref(struct obj *o) { return InterlockedIncrement(&o->refs); }
static ULONG WINAPI release(struct obj *o)
{
    LONG left = InterlockedDecrement(&o->refs);
    if (!left)
    {
        if (o->stream) IStream_Release(o->stream);
        req_release(o->req);
        free(o->vtbl); free(o);
    }
    return left;
}

#define STUB(n) static HRESULT WINAPI s##n(struct obj *o, U a, U b, U c, U d, U e, U f, U g, U h) \
    { return dispatch(o, n, a, b, c, d, e, f, g, h); }
#include "stubs.h"

static struct obj *make(const char *name)
{
    unsigned i;
    int s;
    for (i = 0; i < ARRAYSIZE(IFACES); i++)
        if (!strcmp(IFACES[i].name, name))
        {
            struct obj *o = calloc(1, sizeof(*o));
            o->iface = &IFACES[i];
            o->refs = 1;
            o->vtbl = malloc(SLOTS * sizeof(void *));
            for (s = 0; s < SLOTS; s++) o->vtbl[s] = STUBTABLE[s];
            o->vtbl[0] = q; o->vtbl[1] = add_ref; o->vtbl[2] = release;
            return o;
        }
    return NULL;
}

__declspec(dllexport) HRESULT WINAPI DllCanUnloadNow(void) { return S_FALSE; }
__declspec(dllexport) HRESULT WINAPI CreateWebViewEnvironmentWithOptionsInternal(BOOL running, int kind,
        const WCHAR *user_data, IUnknown *options, void *handler)
{
    HMODULE self;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN | GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                       (LPCWSTR)DllCanUnloadNow, &self);     /* the loader would unload us while objects live */
    open_line();
    complete(handler, S_OK, make("ICoreWebView2Environment"));
    return S_OK;
}
