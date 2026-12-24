"""Everything that touches Windows, and nothing else. It only imports on Windows.

The limits here are deliberate:
- A program is opened with PROCESS_QUERY_LIMITED_INFORMATION only, to ask for its path.
  Nothing reads a game's memory, injects code or simulates input.
- Windows is only asked how long ago the last input was, never which key or button.
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from .front import Window

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WM_CLOSE, WM_DESTROY, WM_ENDSESSION = 0x0010, 0x0002, 0x0016
CTRL_C, CTRL_BREAK = 0, 1
WINDOW_CLASS = "pc-watcher"
GOODBYE_SECONDS = 4  # Windows gives a program about 5 seconds when it shuts down

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
CTRL_HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


def _declare(function, result, *arguments):
    """Handles are 64-bit, and ctypes cuts them to 32 unless it's told."""
    function.restype, function.argtypes = result, arguments
    return function


GetForegroundWindow = _declare(user32.GetForegroundWindow, wintypes.HWND)
GetWindowThreadProcessId = _declare(user32.GetWindowThreadProcessId, wintypes.DWORD,
                                    wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
GetWindowTextLengthW = _declare(user32.GetWindowTextLengthW, ctypes.c_int, wintypes.HWND)
GetWindowTextW = _declare(user32.GetWindowTextW, ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
GetLastInputInfo = _declare(user32.GetLastInputInfo, wintypes.BOOL, ctypes.POINTER(LASTINPUTINFO))
FindWindowW = _declare(user32.FindWindowW, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
IsWindow = _declare(user32.IsWindow, wintypes.BOOL, wintypes.HWND)
PostMessageW = _declare(user32.PostMessageW, wintypes.BOOL, wintypes.HWND, wintypes.UINT,
                        wintypes.WPARAM, wintypes.LPARAM)
RegisterClassW = _declare(user32.RegisterClassW, wintypes.ATOM, ctypes.POINTER(WNDCLASSW))
CreateWindowExW = _declare(user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR,
                           wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                           ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
DefWindowProcW = _declare(user32.DefWindowProcW, LRESULT, wintypes.HWND, wintypes.UINT,
                          wintypes.WPARAM, wintypes.LPARAM)
GetMessageW = _declare(user32.GetMessageW, ctypes.c_int, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                       wintypes.UINT, wintypes.UINT)
DispatchMessageW = _declare(user32.DispatchMessageW, LRESULT, ctypes.POINTER(wintypes.MSG))
PostQuitMessage = _declare(user32.PostQuitMessage, None, ctypes.c_int)
GetModuleHandleW = _declare(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)
GetTickCount = _declare(kernel32.GetTickCount, wintypes.DWORD)
OpenProcess = _declare(kernel32.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
CloseHandle = _declare(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
QueryFullProcessImageNameW = _declare(kernel32.QueryFullProcessImageNameW, wintypes.BOOL, wintypes.HANDLE,
                                      wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
SetConsoleCtrlHandler = _declare(kernel32.SetConsoleCtrlHandler, wintypes.BOOL, CTRL_HANDLER, wintypes.BOOL)


class Desktop:
    def window_in_front(self) -> Window | None:
        window = GetForegroundWindow()
        if not window:
            return None  # locked, or between two windows
        process = wintypes.DWORD()
        GetWindowThreadProcessId(window, ctypes.byref(process))
        return Window(path=_program_path(process.value), read_title=lambda: _title(window))

    def idle_seconds(self) -> int:
        """Seconds since the last keyboard or mouse input of any kind."""
        last = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
        if not GetLastInputInfo(ctypes.byref(last)):
            return 0
        # Both clocks are 32-bit and start again at 0 after 49.7 days.
        return ((GetTickCount() - last.dwTime) & 0xFFFFFFFF) // 1000


def _program_path(process: int) -> str | None:
    handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, process)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        return path.value if QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) else None
    finally:
        CloseHandle(handle)


def _title(window) -> str:
    size = GetWindowTextLengthW(window) + 1
    title = ctypes.create_unicode_buffer(size)
    GetWindowTextW(window, title, size)
    return title.value


class Lifetime:
    """Hears about every way the watcher can be told to stop: Ctrl+C, a closed console,
    `python -m pc_watcher stop`, and Windows signing out or shutting down.

    The last two arrive as messages to a window, so this keeps one that is never shown.
    It also shows a second copy that the first one is running.
    """

    def __init__(self, stop: threading.Event):
        self._stop = stop
        self._finished = threading.Event()
        self._ready = threading.Event()
        self._window = None
        # Windows calls these later, so they must not be garbage collected.
        self._window_callback = WNDPROC(self._on_message)
        self._console_callback = CTRL_HANDLER(self._on_console)

    def start(self) -> None:
        SetConsoleCtrlHandler(self._console_callback, True)
        threading.Thread(target=self._pump, name="lifetime", daemon=True).start()
        self._ready.wait(10)
        if not self._window:
            raise OSError("Windows didn't let the watcher make its hidden window")

    def finished(self) -> None:
        """The goodbye has been sent, so Windows can go on."""
        self._finished.set()

    def _pump(self) -> None:
        try:
            module = GetModuleHandleW(None)
            RegisterClassW(ctypes.byref(WNDCLASSW(lpfnWndProc=self._window_callback, hInstance=module,
                                                  lpszClassName=WINDOW_CLASS)))
            self._window = CreateWindowExW(0, WINDOW_CLASS, WINDOW_CLASS, 0, 0, 0, 0, 0, None, None, module, None)
        finally:
            self._ready.set()
        message = wintypes.MSG()
        while self._window and GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            DispatchMessageW(ctypes.byref(message))

    def _on_message(self, window, message, wparam, lparam):
        if message == WM_CLOSE or (message == WM_ENDSESSION and wparam):
            self._stop.set()
            self._finished.wait(GOODBYE_SECONDS)
        elif message == WM_DESTROY:
            PostQuitMessage(0)
        return DefWindowProcW(window, message, wparam, lparam)

    def _on_console(self, event):
        self._stop.set()
        if event not in (CTRL_C, CTRL_BREAK):  # the console is closing, and takes the watcher with it
            self._finished.wait(GOODBYE_SECONDS)
        return True


def is_running() -> bool:
    return bool(FindWindowW(WINDOW_CLASS, None))


def stop_running() -> bool:
    """Ask the running watcher to stop. True once it has."""
    window = FindWindowW(WINDOW_CLASS, None)
    if not window:
        return True
    PostMessageW(window, WM_CLOSE, 0, 0)
    for _ in range(100):
        if not IsWindow(window):
            return True
        time.sleep(0.1)
    return False
