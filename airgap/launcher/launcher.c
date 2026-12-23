/* Tiny Unicode Windows entry point. No shell, network APIs, installer or registry changes. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>
#include <stdio.h>

static int problem(const wchar_t *text) {
    MessageBoxW(NULL, text, L"Nova", MB_OK | MB_ICONERROR);
    return 1;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    wchar_t dir[1024], script[1100], python[1100], cmd[2500];
    STARTUPINFOW si = {0};
    PROCESS_INFORMATION pi = {0};
    DWORD code = 1;
    int test = !wcscmp(args,L"--self-test") || !wcscmp(args,L"--help") ||
        !wcscmp(args,L"--version") || !wcscmp(args,L"--benchmark") ||
        !wcscmp(args,L"--benchmark-commands") || !wcscmp(args,L"--benchmark-english") ||
        !wcscmp(args,L"--benchmark-direct") || !wcscmp(args,L"--benchmark-hebrew") ||
        !wcscmp(args,L"--self-test-model") || !wcscmp(args,L"--benchmark-model") ||
        !wcscmp(args,L"--check-settings") || !wcscmp(args,L"--check-model");
    DWORD size = GetModuleFileNameW(NULL, dir, 1024);
    if (!size || size >= 1024 || !wcsrchr(dir, L'\\')) return 1;
    *wcsrchr(dir, L'\\') = 0;
    if (wcslen(dir) > 148 || !wcsncmp(dir,L"\\\\",2)) {
        if (test) return 2;
        return problem(L"Extract the ZIP to a shorter folder on a local drive, such as Nova inside your user folder.");
    }
    if (*args && !test) return 2;
    wcscat(dir,L"\\runtime");
    swprintf(python,1100,L"%ls\\%ls",dir,test ? L"python.exe" : L"pythonw.exe");
    swprintf(script,1100,L"%ls\\start.py",dir);
    if (GetFileAttributesW(script)==INVALID_FILE_ATTRIBUTES ||
        GetFileAttributesW(python)==INVALID_FILE_ATTRIBUTES) {
        if (test) return 5;
        return problem(L"Nova needs its runtime folder. Right-click the ZIP, select Extract All, then open Nova.exe from the extracted folder.");
    }
    swprintf(cmd,2500,L"\"%ls\" -I -B -u -X utf8 \"%ls\" %ls",python,script,test ? args : L"");
    si.cb = sizeof(si);
    if (test) {
        // Preserve redirection from a PowerShell pipeline or CI test harness.
        HANDLE out=GetStdHandle(STD_OUTPUT_HANDLE);
        HANDLE err=GetStdHandle(STD_ERROR_HANDLE);
        HANDLE in=GetStdHandle(STD_INPUT_HANDLE);
        BOOL redirected=(GetFileType(out)==FILE_TYPE_DISK || GetFileType(out)==FILE_TYPE_PIPE);
        AttachConsole(ATTACH_PARENT_PROCESS);
        if(redirected) {
            si.dwFlags=STARTF_USESTDHANDLES;
            si.hStdInput=in;
            si.hStdOutput=out;
            si.hStdError=err;
            SetHandleInformation(out,HANDLE_FLAG_INHERIT,HANDLE_FLAG_INHERIT);
            SetHandleInformation(err,HANDLE_FLAG_INHERIT,HANDLE_FLAG_INHERIT);
            SetHandleInformation(in,HANDLE_FLAG_INHERIT,HANDLE_FLAG_INHERIT);
        }
    }
    if (!CreateProcessW(python,cmd,NULL,NULL,test ? TRUE : FALSE,0,NULL,dir,&si,&pi)) {
        if (test) return 4;
        return problem(L"Windows could not start the bundled runtime. Extract all files to a local folder and check your organization's application policy.");
    }
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess,INFINITE);
    GetExitCodeProcess(pi.hProcess,&code);
    CloseHandle(pi.hProcess);
    if (!test && code && code != 18)
        return problem(L"Nova closed unexpectedly. Run Check offline from the extracted folder to verify the files.");
    return (int)code;
}
