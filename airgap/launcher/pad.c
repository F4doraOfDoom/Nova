/* Disposable, local-only target for the opt-in Windows desktop check.
 * No file, network, clipboard, or shell operations. Exits on success or after 75 seconds. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>

static HWND editor;
static HFONT font;
static BOOL ok = FALSE;

static LRESULT CALLBACK handler(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
        case WM_CREATE: {
            HWND label = CreateWindowW(L"STATIC", L"Freefall will type a short sample into this box.\r\nPlease leave the test window open until it closes.",
                     WS_CHILD | WS_VISIBLE, 24, 17, 420, 52, hwnd, (HMENU)1, NULL, NULL);
            editor = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
                                     24, 81, 408, 33, hwnd, (HMENU)2, NULL, NULL);
            if (!label || !editor) return -1;
            font = CreateFontW(-17,0,0,0,FW_NORMAL,FALSE,FALSE,FALSE,DEFAULT_CHARSET,0,0,0,0,L"Segoe UI");
            SendMessageW(label,WM_SETFONT,(WPARAM)font,TRUE);
            SendMessageW(editor,WM_SETFONT,(WPARAM)font,TRUE);
            SendMessageW(editor,EM_SETLIMITTEXT,64,0);
            SetTimer(hwnd,1,75000,NULL);
            return 0;
        }
        case WM_SETFOCUS:
            if(editor) SetFocus(editor);
            return 0;
        case WM_COMMAND:
            if (LOWORD(wp)==2 && HIWORD(wp)==EN_CHANGE) {
                WCHAR buf[65] = {0};
                GetWindowTextW(editor,buf,65);
                if (!wcscmp(buf,L"OfflineOK")) {
                    ok=TRUE;
                    SetTimer(hwnd,1,2500,NULL);
                }
            }
            return 0;
        case WM_TIMER:
            DestroyWindow(hwnd);
            return 0;
        case WM_DESTROY:
            PostQuitMessage(ok ? 0 : 7);
            return 0;
        default:
            return DefWindowProcW(hwnd,msg,wp,lp);
    }
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    if (wcscmp(args,L"--check-window")!=0) return 2;
    HANDLE unique = CreateMutexW(NULL,TRUE,L"Local\\FreefallOnPremTestPad");
    if (!unique || GetLastError()==ERROR_ALREADY_EXISTS) return 3;
    WNDCLASSW wc = {0};
    wc.lpfnWndProc = handler;
    wc.hInstance = inst;
    wc.hCursor = LoadCursorW(NULL,IDC_ARROW);
    wc.hbrBackground = (HBRUSH)(COLOR_WINDOW+1);
    wc.lpszClassName = L"FreefallTestWindow";
    if (!RegisterClassW(&wc)) return 4;
    HWND window = CreateWindowW(wc.lpszClassName,L"Freefall desktop check", WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU,
                                 CW_USEDEFAULT,CW_USEDEFAULT,475,193,NULL,NULL,inst,NULL);
    if (!window) return 5;
    ShowWindow(window, SW_SHOWNORMAL);
    UpdateWindow(window);
    SetFocus(editor);
    MSG message;
    int status;
    while ((status=GetMessageW(&message,NULL,0,0))>0) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    DeleteObject(font);
    ReleaseMutex(unique);
    CloseHandle(unique);
    return status==-1 ? 6 : (int)message.wParam;
}
