"""Small Win32 helpers (ctypes only). Every function returns a safe default off Windows."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

IS_WIN = sys.platform == "win32"

if IS_WIN:
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.GetForegroundWindow.restype = wt.HWND
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsIconic.argtypes = [wt.HWND]
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
    user32.GetWindow.restype = wt.HWND
    user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.BringWindowToTop.argtypes = [wt.HWND]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]

GA_ROOT = 2
GW_OWNER = 4
SW_RESTORE = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True)
class WinInfo:
    hwnd: int
    pid: int
    process: str
    title: str
    class_name: str
    rect: tuple[int, int, int, int]
    minimized: bool


def foreground() -> int:
    return int(user32.GetForegroundWindow() or 0) if IS_WIN else 0


def root(hwnd: int) -> int:
    return int(user32.GetAncestor(hwnd, GA_ROOT) or hwnd) if IS_WIN and hwnd else hwnd


def title(hwnd: int) -> str:
    if not IS_WIN or not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def class_name(hwnd: int) -> str:
    if not IS_WIN or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def pid_of(hwnd: int) -> int:
    if not IS_WIN or not hwnd:
        return 0
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


_proc_cache: dict[int, str] = {}


def process_name(pid: int) -> str:
    if not IS_WIN or not pid:
        return ""
    if pid in _proc_cache:
        return _proc_cache[pid]
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    name = ""
    if h:
        try:
            size = wt.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
    if len(_proc_cache) > 2000:
        _proc_cache.clear()
    _proc_cache[pid] = name
    return name


def rect(hwnd: int) -> tuple[int, int, int, int]:
    if not IS_WIN or not hwnd:
        return (0, 0, 0, 0)
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def info(hwnd: int) -> WinInfo:
    pid = pid_of(hwnd)
    return WinInfo(hwnd, pid, process_name(pid), title(hwnd), class_name(hwnd), rect(hwnd),
                   bool(IS_WIN and hwnd and user32.IsIconic(hwnd)))


def is_app_window(hwnd: int) -> bool:
    """Visible, titled, unowned top-level window: what a person would call 'a window'."""
    if not IS_WIN or not hwnd or not user32.IsWindowVisible(hwnd):
        return False
    if user32.GetWindow(hwnd, GW_OWNER):
        return False
    return bool(title(hwnd))


def app_windows() -> list[WinInfo]:
    out: list[WinInfo] = []
    if not IS_WIN:
        return out

    def cb(hwnd: int, _: int) -> bool:
        if is_app_window(hwnd):
            out.append(info(hwnd))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def bring_to_front(hwnd: int) -> bool:
    """SetForegroundWindow with the Alt-key trick Windows needs from a background process."""
    if not IS_WIN or not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    VK_MENU, KEYUP = 0x12, 0x0002
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYUP, 0)
    user32.BringWindowToTop(hwnd)
    return bool(user32.SetForegroundWindow(hwnd))


def cursor_pos() -> tuple[int, int]:
    if not IS_WIN:
        return (0, 0)
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return (p.x, p.y)
