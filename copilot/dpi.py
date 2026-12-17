"""Per-monitor DPI awareness and coordinate helpers. Import this first in every Windows process."""
from __future__ import annotations

import sys

PROCESS_PER_MONITOR_DPI_AWARE = 2


def make_dpi_aware() -> bool:
    """Ask Windows for physical-pixel coordinates. Returns False off Windows or if already set."""
    if sys.platform != "win32":
        return False
    import ctypes

    try:
        return ctypes.windll.shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE) == 0
    except (AttributeError, OSError):
        return bool(ctypes.windll.user32.SetProcessDPIAware())


def scale_for_window(hwnd: int) -> float:
    """DPI scale of the monitor showing a window (1.0 = 96 dpi)."""
    if sys.platform != "win32":
        return 1.0
    import ctypes

    try:
        return ctypes.windll.user32.GetDpiForWindow(hwnd) / 96.0
    except (AttributeError, OSError):
        return 1.0


def to_canvas(x: float, y: float, rect: tuple[int, int, int, int], margin: float = 0.05) -> tuple[int, int]:
    """Map 0-1000 drawing coordinates into a rect (physical px), keeping aspect ratio and a margin."""
    left, top, right, bottom = rect
    w, h = right - left, bottom - top
    side = min(w, h) * (1 - 2 * margin)
    ox = left + (w - side) / 2
    oy = top + (h - side) / 2
    return round(ox + x / 1000 * side), round(oy + y / 1000 * side)


make_dpi_aware()
