/* Disposable, local-only target for Windows checks and timing.
 * No file, network, clipboard, or shell operations. Exits when closed or idle. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>

static HWND editor;
static HFONT font;
static BOOL ok = FALSE, exact = FALSE, changed = FALSE;
static const WCHAR expected[] = L"OfflineOK";
static BOOL scroll_test, stroke_test, drawing, resized;
static POINT ink_start, ink_end;
static unsigned moves, chords;
static HWND resize_button;
static unsigned page = 0, painted = 0;
static BOOL interrupted = FALSE;
static const WCHAR *headings[] = {
    L"Voice scroll test", L"Project overview", L"Weekly activities", L"Team calendar",
    L"Review notes", L"Open tasks", L"Upcoming meetings", L"Release checklist"
};

static LRESULT CALLBACK handler(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
        case WM_CREATE: {
            if (stroke_test) {
                resize_button = CreateWindowW(L"BUTTON", L"Resize", WS_CHILD|WS_VISIBLE|BS_PUSHBUTTON,
                    16,8,92,28,hwnd,(HMENU)12,NULL,NULL);
                if (!resize_button) return -1;
                SetTimer(hwnd,1,75000,NULL);
                return 0;
            }
            if (scroll_test) {
                font = CreateFontW(-20,0,0,0,FW_NORMAL,FALSE,FALSE,FALSE,DEFAULT_CHARSET,0,0,0,0,L"Segoe UI");
                SetTimer(hwnd,1,120000,NULL);
                return 0;
            }
            HWND label = CreateWindowW(L"STATIC", L"Nova will type a short sample into this box.\r\nPlease leave the test window open until it closes.",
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
        case WM_LBUTTONDOWN:
            if (stroke_test) {
                drawing=TRUE;
                ink_start=(POINT){(SHORT)LOWORD(lp),(SHORT)HIWORD(lp)};
                return 0;
            }
            break;
        case WM_MOUSEMOVE:
            if (stroke_test && drawing && (wp & MK_LBUTTON)) {
                ++moves;
                ink_end=(POINT){(SHORT)LOWORD(lp),(SHORT)HIWORD(lp)};
                InvalidateRect(hwnd,NULL,FALSE);
                UpdateWindow(hwnd);
                return 0;
            }
            break;
        case WM_LBUTTONUP:
            drawing=FALSE;
            break;
        case WM_KEYDOWN:
            if(stroke_test && wp=='Z' && (GetKeyState(VK_CONTROL)&0x8000)) {
                ++chords;
                return 0;
            }
            break;
        case WM_APP+74:
            if(stroke_test && !drawing && moves && ink_start.x<100 && ink_end.x>220) {
                HDC dc=GetDC(hwnd);
                COLORREF sample=GetPixel(dc,(ink_start.x+ink_end.x)/2,(ink_start.y+ink_end.y)/2);
                ReleaseDC(hwnd,dc);
                if (sample==RGB(0,0,0)) return moves;
            }
            return 0;
        case WM_APP+75: return chords;
        case WM_APP+76: return resized;
        case WM_MOUSEWHEEL:
            if (scroll_test) {
                // The test uses synthetic coordinates to identify each trial.
                // An unrelated wheel or a replay cannot advance the counter.
                if (interrupted || page >= 1000 || GET_WHEEL_DELTA_WPARAM(wp) != -WHEEL_DELTA ||
                    LOWORD(wp) != 0 || lp != (LPARAM)(0x4E560000u + page + 1)) {
                    interrupted = TRUE;
                    return 0;
                }
                ++page;
                SetTimer(hwnd,1,120000,NULL);
                InvalidateRect(hwnd, NULL, FALSE);
                UpdateWindow(hwnd);
                return 0;
            }
            break;
        case WM_PAINT:
            if(stroke_test && moves) {
                PAINTSTRUCT ps;
                HDC dc=BeginPaint(hwnd,&ps);
                HPEN ink=CreatePen(PS_SOLID,5,RGB(0,0,0));
                HPEN previous=SelectObject(dc,ink);
                MoveToEx(dc,ink_start.x,ink_start.y,NULL);
                LineTo(dc,ink_end.x,ink_end.y);
                SelectObject(dc,previous);
                DeleteObject(ink);
                EndPaint(hwnd,&ps);
                GdiFlush();
                return 0;
            }
            if (scroll_test) {
                PAINTSTRUCT ps;
                RECT r;
                HDC dc = BeginPaint(hwnd,&ps);
                GetClientRect(hwnd,&r);
                HBRUSH background=CreateSolidBrush(RGB(21,26,34));
                FillRect(dc,&r,background);
                DeleteObject(background);
                HFONT old=SelectObject(dc,font);
                SetBkMode(dc,TRANSPARENT);
                BOOL drawn=TRUE;
                for(unsigned i=0; i<4; i++){
                    const WCHAR *text=headings[(page+i)%8];
                    SetTextColor(dc, i==0 ? RGB(158,199,255) : RGB(187,197,212));
                    drawn = TextOutW(dc,26,15+33*i,text,(int)wcslen(text)) && drawn;
                }
                SelectObject(dc,old);
                EndPaint(hwnd,&ps);
                if (drawn && GdiFlush()) painted=page;
                return 0;
            }
            break;
        case WM_APP + 73:
            // Read-only acknowledgement of this window's completed GDI paints.
            return scroll_test && !interrupted ? painted+1 : 0;
        case WM_SETFOCUS:
            if(editor) SetFocus(editor);
            return 0;
        case WM_COMMAND:
            if(stroke_test && (HWND)lp==resize_button && HIWORD(wp)==BN_CLICKED) {
                resized=TRUE;
                HWND popup=CreateWindowW(L"STATIC",L"Nova resize dialog",WS_POPUP|WS_CAPTION|WS_VISIBLE,
                    60,50,220,110,hwnd,NULL,NULL,NULL);
                if(popup) UpdateWindow(popup);
                return 0;
            }
            if (LOWORD(wp)==2 && HIWORD(wp)==EN_CHANGE) {
                WCHAR buf[65] = {0};
                int n = GetWindowTextW(editor,buf,65);
                // A correct prefix followed by extra input is a failed test,
                // even if later edits restore the expected text.
                if (wcsncmp(buf,expected,n) || (exact && wcscmp(buf,expected))) changed=TRUE;
                if (!changed && !exact && !wcscmp(buf,expected)) {
                    exact=TRUE;
                    SetTimer(hwnd,2,2500,NULL);
                }
            }
            return 0;
        case WM_TIMER:
            if (wp==2 && editor && exact && !changed) {
                WCHAR buf[65] = {0};
                ok = GetWindowTextW(editor,buf,65)>0 && !wcscmp(buf,expected);
            }
            DestroyWindow(hwnd);
            return 0;
        case WM_DESTROY:
            PostQuitMessage((ok || stroke_test || (scroll_test && !interrupted && painted>0)) ? 0 : 7);
            return 0;
        default:
            return DefWindowProcW(hwnd,msg,wp,lp);
    }
    return DefWindowProcW(hwnd,msg,wp,lp);
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    scroll_test = wcscmp(args,L"--scroll-test")==0;
    stroke_test = wcscmp(args,L"--stroke-test")==0;
    if (!scroll_test && !stroke_test && wcscmp(args,L"--check-window")!=0) return 2;
    HANDLE unique = CreateMutexW(NULL,TRUE,L"Local\\FreefallOnPremTestPad");
    if (!unique || GetLastError()==ERROR_ALREADY_EXISTS) return 3;
    WNDCLASSW wc = {0};
    wc.lpfnWndProc = handler;
    wc.hInstance = inst;
    wc.hCursor = LoadCursorW(NULL,IDC_ARROW);
    wc.hbrBackground = (HBRUSH)(COLOR_WINDOW+1);
    wc.lpszClassName = stroke_test ? L"NovaTestCanvas" : scroll_test ? L"NovaBenchScroll" : L"FreefallTestWindow";
    if (!RegisterClassW(&wc)) return 4;
    HWND window = CreateWindowW(wc.lpszClassName,stroke_test ? L"Nova  |  Sample canvas" : scroll_test ? L"Nova  |  Voice benchmark" : L"Freefall desktop check", WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU,
                                 CW_USEDEFAULT,CW_USEDEFAULT,475,193,NULL,NULL,inst,NULL);
    if (!window) return 5;
    ShowWindow(window, scroll_test ? SW_SHOWNOACTIVATE : SW_SHOWNORMAL);
    UpdateWindow(window);
    if (editor) SetFocus(editor);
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
