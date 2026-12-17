"""Desktop process: screen monitor + action engine. Run: python -m copilot.desktop"""
from __future__ import annotations

import concurrent.futures as cf
import queue
import sys
import threading
import time

from copilot import bus, dpi
from copilot.config import settings
from copilot.desktop import uia_reader, win32
from copilot.desktop.actions import input as inp
from copilot.desktop.pixels import PixelWatcher
from copilot.desktop.server import Handlers, serve
from copilot.desktop.state import ScreenStateStore
from copilot.desktop.uia_reader import Node
from copilot.desktop.winevents import WinEventThread
from copilot.log import get_logger
from copilot.schemas import Msg

log = get_logger("desktop")
M = settings.monitor


class WinPlatform:
    """Real Windows implementation of state.Platform. Methods that read UIA run on the UIA thread."""

    def foreground(self) -> int:
        return win32.root(win32.foreground())

    def window_info(self, hwnd: int) -> win32.WinInfo:
        return win32.info(hwnd)

    def app_windows(self) -> list[win32.WinInfo]:
        return win32.app_windows()

    def read_window(self, hwnd: int) -> list[Node]:
        nodes, complete = uia_reader.read_window(hwnd, M.uia_max_depth, M.uia_max_nodes, M.uia_timeout_s,
                                                 M.max_value_chars)
        if not complete:
            log.info("partial tree read", extra={"data": {"hwnd": hwnd, "nodes": len(nodes)}})
        return nodes

    def read_window_quick(self, hwnd: int) -> list[Node]:
        return uia_reader.read_window(hwnd, 5, 300, 0.5, M.max_value_chars)[0]

    def read_deep(self, hwnd: int) -> list[Node]:
        return uia_reader.read_window(hwnd, 14, 4000, 3.0, M.max_value_chars)[0]

    def focused(self) -> Node | None:
        return uia_reader.focused_node()

    def dpi_scale(self, hwnd: int) -> float:
        return dpi.scale_for_window(hwnd)

    def root(self, hwnd: int) -> int:
        return win32.root(hwnd)


def _uia_thread_init() -> None:
    import uiautomation as auto

    threading.current_thread().uia_init = auto.UIAutomationInitializerInThread()  # type: ignore[attr-defined]


def main() -> None:
    if sys.platform != "win32":
        sys.exit("The desktop process needs Windows.")
    stop = threading.Event()
    hard_stop = threading.Event()        # kill switch: interrupts typing and drawing
    pub = bus.pub(settings.ports.desktop_pub)
    pub_lock = threading.Lock()

    def publish(msg: Msg) -> None:
        with pub_lock:
            try:
                bus.send(pub, msg)
            except Exception:
                pass

    platform = WinPlatform()
    store = ScreenStateStore(platform, publish, M)
    uia = cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="uia", initializer=_uia_thread_init)
    events = WinEventThread().start()
    pixels = PixelWatcher(M, store.region_changed).start()
    hb = bus.Heartbeat("desktop", settings.ports.heartbeat_pull, settings.supervisor.heartbeat_interval_s).start()
    uia.submit(store.refresh)

    def monitor_loop() -> None:
        ctl = bus.sub(settings.ports.control_pub, ("ctl.",))
        pending: cf.Future | None = None
        last_bg = 0.0
        while not stop.is_set():
            try:
                ev = events.events.get(timeout=0.05)
                store.handle_raw(ev)
                while True:  # drain bursts quickly
                    store.handle_raw(events.events.get_nowait())
            except queue.Empty:
                pass
            if store.due() and (pending is None or pending.done()):
                pending = uia.submit(store.refresh)
            if store.watches and time.monotonic() - last_bg > 2.0 and (pending is None or pending.done()):
                last_bg = time.monotonic()
                pending = uia.submit(store.check_background)
            try:
                c = bus.recv(ctl, 0)
            except (bus.BusTimeout, bus.BadMessage):
                continue
            if c.type == "ctl.pause_watch":
                store.paused = True
                pixels.paused.set()
            elif c.type == "ctl.resume_watch":
                store.paused = False
                pixels.paused.clear()
                store.mark_dirty()
            elif c.type == "ctl.stop_all":
                hard_stop.set()
                inp.release_all()
                time.sleep(0.3)
                hard_stop.clear()
        ctl.close()

    threading.Thread(target=monitor_loop, name="monitor", daemon=True).start()
    handlers = Handlers(store, uia, M, dict(settings.agent.apps), platform.read_deep, hard_stop.is_set)
    log.info("desktop up")
    try:
        serve(handlers, settings.ports.desktop_rep, stop.is_set)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        hb.stop()
        pixels.stop()
        events.stop()
        uia.shutdown(wait=False, cancel_futures=True)
        pub.close()
        log.info("desktop down")


if __name__ == "__main__":
    main()
