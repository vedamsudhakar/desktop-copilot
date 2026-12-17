"""Step 3.1: keyboard and mouse through SendInput, in physical pixels. parse_combo() is pure and tested."""
from __future__ import annotations

import sys
import time

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

VK: dict[str, int] = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11, "control": 0x11,
    "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "pageup": 0x21,
    "pagedown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E, "del": 0x2E, "win": 0x5B, "windows": 0x5B, "apps": 0x5D,
    "menu": 0x5D, "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE,
}
VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
VK.update({chr(c): c for c in range(ord("0"), ord("9") + 1)})
VK.update({chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)})
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5D}
MODIFIERS = {0x10, 0x11, 0x12, 0x5B}


def parse_combo(keys: str) -> list[int]:
    """'ctrl+shift+s' -> [VK_CONTROL, VK_SHIFT, 'S']. Raises ValueError on unknown names."""
    parts = [p.strip().lower() for p in keys.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("no keys given")
    out = []
    for p in parts:
        if p not in VK:
            raise ValueError(f"unknown key {p!r}; use names like ctrl, alt, shift, win, enter, f5, a")
        out.append(VK[p])
    return out


if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes as wt

    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("u", _U)]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]

    def _send(*inputs: "INPUT") -> None:
        arr = (INPUT * len(inputs))(*inputs)
        if _user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
            raise OSError(f"SendInput blocked (error {ctypes.get_last_error()}); is the target app running as admin?")

    def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> "INPUT":
        if vk in EXTENDED:
            flags |= KEYEVENTF_EXTENDEDKEY
        return INPUT(type=1, u=_U(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))

    def _mouse(flags: int, data: int = 0) -> "INPUT":
        return INPUT(type=0, u=_U(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


class UserTookOver(InterruptedError):
    """The person moved the mouse while the copilot was drawing or dragging."""


def _cursor() -> tuple[int, int]:
    import ctypes.wintypes as wt
    p = wt.POINT()
    _user32.GetCursorPos(ctypes.byref(p))
    return (p.x, p.y)


def _need_windows() -> None:
    if sys.platform != "win32":
        raise RuntimeError("input actions need Windows")


def key_combo(keys: str) -> None:
    vks = parse_combo(keys)
    _need_windows()
    _send(*[_key(v) for v in vks], *[_key(v, flags=KEYEVENTF_KEYUP) for v in reversed(vks)])


def release_all() -> None:
    """Kill switch: let go of every modifier and mouse button."""
    if sys.platform != "win32":
        return
    _send(*[_key(v, flags=KEYEVENTF_KEYUP) for v in MODIFIERS],
          _mouse(MOUSEEVENTF_LEFTUP), _mouse(MOUSEEVENTF_RIGHTUP), _mouse(MOUSEEVENTF_MIDDLEUP))


def utf16_units(text: str) -> list[int]:
    data = text.encode("utf-16-le")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


def type_unicode(text: str, delay_s: float = 0.005, should_stop: "callable | None" = None) -> None:
    """Type any text (any language, emoji) as Unicode key events. Newlines become Enter."""
    _need_windows()
    for ch in text:
        if should_stop and should_stop():
            raise InterruptedError("stopped")
        if ch == "\n":
            _send(_key(0x0D), _key(0x0D, flags=KEYEVENTF_KEYUP))
        else:
            units = utf16_units(ch)
            _send(*[_key(scan=u, flags=KEYEVENTF_UNICODE) for u in units],
                  *[_key(scan=u, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP) for u in units])
        time.sleep(delay_s)


def move(x: int, y: int) -> None:
    _need_windows()
    _user32.SetCursorPos(int(x), int(y))


_BUTTONS = {"left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP), "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)}


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    down, up = _BUTTONS[button]
    move(x, y)
    time.sleep(0.03)
    for _ in range(2 if double else 1):
        _send(_mouse(down), _mouse(up))
        time.sleep(0.05)


def drag(points: list[tuple[int, int]], step_px: int = 4, step_ms: int = 6,
         should_stop: "callable | None" = None) -> None:
    """Press at the first point, move through the rest in small steps, release. Always releases."""
    _need_windows()
    if len(points) < 2:
        return
    move(*points[0])
    time.sleep(0.03)
    _send(_mouse(MOUSEEVENTF_LEFTDOWN))
    try:
        x0, y0 = points[0]
        for x1, y1 in points[1:]:
            n = max(1, int(max(abs(x1 - x0), abs(y1 - y0)) / step_px))
            for i in range(1, n + 1):
                if should_stop and should_stop():
                    raise InterruptedError("stopped")
                tx, ty = round(x0 + (x1 - x0) * i / n), round(y0 + (y1 - y0) * i / n)
                move(tx, ty)
                time.sleep(step_ms / 1000)
                cx, cy = _cursor()
                if abs(cx - tx) > 40 or abs(cy - ty) > 40:
                    raise UserTookOver("the user moved the mouse, so I stopped; ask whether to continue")
            x0, y0 = x1, y1
    finally:
        _send(_mouse(MOUSEEVENTF_LEFTUP))


def scroll(clicks: int, at: tuple[int, int] | None = None) -> None:
    """clicks > 0 scrolls down (the agent's convention); Windows uses negative wheel for down."""
    _need_windows()
    if at:
        move(*at)
    _send(_mouse(MOUSEEVENTF_WHEEL, -clicks * WHEEL_DELTA))
