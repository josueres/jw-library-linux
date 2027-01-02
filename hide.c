/* Keeps JW Library's window invisible while it only serves as the engine. Dialogs stay visible: one that this
 * program hid would leave the app waiting for an answer nobody can give. */
#include <windows.h>
#include <wchar.h>

static BOOL CALLBACK each(HWND w, LPARAM unused)
{
    WCHAR path[MAX_PATH], *name;
    DWORD pid, n = MAX_PATH;
    LONG ex;
    HANDLE p;

    WCHAR kind[16];

    if (!IsWindowVisible(w) || GetWindow(w, GW_OWNER)) return TRUE;
    if (GetClassNameW(w, kind, 16) && !wcscmp(kind, L"#32770")) return TRUE;     /* a dialog */
    ex = GetWindowLongW(w, GWL_EXSTYLE);
    if ((ex & WS_EX_TOOLWINDOW) && (ex & WS_EX_LAYERED)) return TRUE;
    GetWindowThreadProcessId(w, &pid);
    if (!(p = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid))) return TRUE;
    if (QueryFullProcessImageNameW(p, 0, path, &n) && (name = wcsrchr(path, '\\')) && !_wcsicmp(name + 1, L"jw-library.exe"))
    {
        SetWindowLongW(w, GWL_EXSTYLE, (ex & ~WS_EX_APPWINDOW) | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE);
        SetLayeredWindowAttributes(w, 0, 0, LWA_ALPHA);
        SetWindowPos(w, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED);
    }
    CloseHandle(p);
    return TRUE;
}

int main(void)
{
    for (;;)
    {
        EnumWindows(each, 0);
        Sleep(200);
    }
}
