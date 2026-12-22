/* osintpeek.exe: starts the interface with the Python beside it, without a black console window.
   What the program prints goes to %LOCALAPPDATA%\osintpeek\last-start.log. */
#include <windows.h>
#include <wchar.h>

#define LONG_PATH 1024

/* base\osintpeek; or base\usertrace, the name until version 0.15, if only that one holds the user's files */
static BOOL own_folder(const wchar_t *variable, const wchar_t *mark, wchar_t *path) {
    wchar_t base[LONG_PATH], old[LONG_PATH + 40], new[LONG_PATH + 40];
    DWORD length = GetEnvironmentVariableW(variable, base, LONG_PATH - 60);
    if (!length || length >= LONG_PATH - 60) return FALSE;
    _snwprintf(old, LONG_PATH + 39, L"%ls\\usertrace\\%ls", base, mark);
    _snwprintf(new, LONG_PATH + 39, L"%ls\\osintpeek\\%ls", base, mark);
    BOOL keep = GetFileAttributesW(old) != INVALID_FILE_ATTRIBUTES && GetFileAttributesW(new) == INVALID_FILE_ATTRIBUTES;
    _snwprintf(path, LONG_PATH - 40, L"%ls\\%ls", base, keep ? L"usertrace" : L"osintpeek");
    CreateDirectoryW(path, NULL);
    return TRUE;
}

static void fail(const wchar_t *log) {
    wchar_t text[LONG_PATH + 200];
    _snwprintf(text, LONG_PATH + 199, L"OsintPeek could not start. Installing it again usually helps.\n\nDetails: %ls", log);
    text[LONG_PATH + 199] = 0;
    MessageBoxW(NULL, text, L"OsintPeek", MB_ICONERROR);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE none, PWSTR arguments, int show) {
    wchar_t here[LONG_PATH], python[LONG_PATH + 40], command[LONG_PATH + 100], work[LONG_PATH], log[LONG_PATH];
    DWORD length = GetModuleFileNameW(NULL, here, LONG_PATH);
    if (!length || length >= LONG_PATH) return 1;
    *wcsrchr(here, L'\\') = 0;
    _snwprintf(python, LONG_PATH + 39, L"%ls\\python\\python.exe", here);
    _snwprintf(command, LONG_PATH + 99, L"\"%ls\" -m osintpeek ui", python);

    if (!own_folder(L"USERPROFILE", L"results", work)) return 1; /* searches are kept here, as on Linux */
    if (!own_folder(L"LOCALAPPDATA", L"sites.d", log)) return 1;
    wcscat(log, L"\\last-start.log");

    /* Another Python on this computer must not mix with ours. */
    SetEnvironmentVariableW(L"PYTHONHOME", NULL);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONSAFEPATH", L"1"); /* files in the folder of the searches are not programs */
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");

    SECURITY_ATTRIBUTES inherit = {sizeof inherit, NULL, TRUE};
    HANDLE output = CreateFileW(log, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, &inherit,
                                CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    HANDLE input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &inherit, OPEN_EXISTING, 0, NULL);
    STARTUPINFOW start = {sizeof start};
    PROCESS_INFORMATION process;
    start.dwFlags = STARTF_USESTDHANDLES;
    start.hStdInput = input;
    start.hStdOutput = start.hStdError = output;
    if (!CreateProcessW(python, command, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, work, &start, &process)) {
        fail(log);
        return 1;
    }
    AllowSetForegroundWindow(ASFW_ANY); /* the window belongs to a program that this one starts */
    DWORD code = 1;
    WaitForSingleObject(process.hProcess, INFINITE);
    GetExitCodeProcess(process.hProcess, &code);
    if (code && code != 130) fail(log);
    return (int)code;
}
