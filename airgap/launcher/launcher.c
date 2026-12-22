/* Tiny Unicode Windows entry point. No shell, network APIs, installer or registry changes. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>
#include <stdio.h>

static int problem(const wchar_t *text) {
    MessageBoxW(NULL, text, L"Freefall On-Prem", MB_OK | MB_ICONERROR);
    return 1;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    wchar_t dir[1024], script[1100], python[1100], cmd[2500];
    STARTUPINFOW si = {0};
    PROCESS_INFORMATION pi = {0};
    DWORD code = 1;
    int test = wcscmp(args, L"--self-test") == 0;
    DWORD size = GetModuleFileNameW(NULL, dir, 1024);
    if (!size || size >= 1024 || !wcsrchr(dir, L'\\')) return 1;
    *wcsrchr(dir, L'\\') = 0;
    if (wcslen(dir) > 148 || !wcsncmp(dir,L"\\\\",2)) {
        if (test) return 2;
        return problem(L"Extract the ZIP to a shorter folder on a local drive, such as Freefall inside your user folder.");
    }
    if (*args && !test) return 2;
    wcscat(dir,L"\\runtime");
    swprintf(python,1100,L"%ls\\%ls",dir,test ? L"python.exe" : L"pythonw.exe");
    swprintf(script,1100,L"%ls\\start.py",dir);
    if (GetFileAttributesW(script)==INVALID_FILE_ATTRIBUTES ||
        GetFileAttributesW(python)==INVALID_FILE_ATTRIBUTES) {
        if (test) return 3;
        return problem(L"Freefall needs its runtime folder. Right-click the ZIP, select Extract All, then open Freefall.exe from the extracted folder.");
    }
    swprintf(cmd,2500,L"\"%ls\" -I -B -u -X utf8 \"%ls\"%ls",python,script,test ? L" --self-test" : L"");
    if (test) AttachConsole(ATTACH_PARENT_PROCESS);
    si.cb = sizeof(si);
    if (!CreateProcessW(python,cmd,NULL,NULL,FALSE,0,NULL,dir,&si,&pi)) {
        if (test) return 4;
        return problem(L"Windows could not start the bundled runtime. Extract all files to a local folder and check your organization's application policy.");
    }
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess,INFINITE);
    GetExitCodeProcess(pi.hProcess,&code);
    CloseHandle(pi.hProcess);
    if (!test && code && code != 18)
        return problem(L"Freefall closed unexpectedly. Run Check offline from the extracted folder to verify the files.");
    return (int)code;
}
