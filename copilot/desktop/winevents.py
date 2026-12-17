"""Step 2.1: SetWinEventHook thread that puts raw window events on a queue. No UIA work here."""
from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_DESTROY = 0x8001
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_FOCUS = 0x8005
EVENT_OBJECT_NAMECHANGE = 0x800C
EVENT_OBJECT_VALUECHANGE = 0x800E
WATCHED = (EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_CREATE, EVENT_OBJECT_DESTROY, EVENT_OBJECT_SHOW,
           EVENT_OBJECT_FOCUS, EVENT_OBJECT_NAMECHANGE, EVENT_OBJECT_VALUECHANGE)
OBJID_WINDOW = 0
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
WM_QUIT = 0x0012


@dataclass(frozen=True)
class RawEvent:
    event: int
    hwnd: int
    id_object: int
    id_child: int
    ts: float


class WinEventThread:
    """Runs the hooks and a message loop on its own thread. Call start(), read .events, call stop()."""

    def __init__(self, maxsize: int = 10000) -> None:
        self.events: queue.Queue[RawEvent] = queue.Queue(maxsize=maxsize)
        self._thread = threading.Thread(target=self._run, name="winevents", daemon=True)
        self._tid = 0
        self._ready = threading.Event()
        self.dropped = 0

    def start(self) -> "WinEventThread":
        if sys.platform != "win32":
            raise RuntimeError("WinEventThread needs Windows")
        self._thread.start()
        self._ready.wait(5)
        return self

    def stop(self) -> None:
        if self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        self._thread.join(3)

    def _push(self, ev: RawEvent) -> None:
        try:
            self.events.put_nowait(ev)
        except queue.Full:
            self.dropped += 1

    def _run(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        proc_type = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
        user32.SetWinEventHook.restype = wt.HANDLE
        user32.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, proc_type, wt.DWORD, wt.DWORD, wt.DWORD]

        def callback(hook: int, event: int, hwnd: int, id_object: int, id_child: int, thread: int, ms: int) -> None:
            if not hwnd:
                return
            # Window-level create/destroy/show only; focus/name/value for any object.
            if event in (EVENT_OBJECT_CREATE, EVENT_OBJECT_DESTROY, EVENT_OBJECT_SHOW) and id_object != OBJID_WINDOW:
                return
            self._push(RawEvent(event, int(hwnd), int(id_object), int(id_child), time.time()))

        self._proc = proc_type(callback)  # keep a reference or Windows calls freed memory
        self._tid = kernel32.GetCurrentThreadId()
        hooks = [user32.SetWinEventHook(e, e, None, self._proc, 0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
                 for e in WATCHED]
        self._ready.set()
        msg = wt.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            for h in hooks:
                if h:
                    user32.UnhookWinEvent(h)


if __name__ == "__main__":  # Step 2.1 check: prints a line per event
    t = WinEventThread().start()
    names = {v: k for k, v in globals().items() if k.startswith("EVENT_")}
    try:
        while True:
            e = t.events.get()
            print(f"{time.strftime('%H:%M:%S')} {names.get(e.event, hex(e.event))} hwnd={e.hwnd}")
    except KeyboardInterrupt:
        t.stop()
