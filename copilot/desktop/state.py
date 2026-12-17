"""Step 2.3 + 2.7: turns raw window events into event.* messages and keeps the ScreenState.

Platform calls are injected (Platform protocol), so all logic here is unit-tested off Windows.
"""
from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from copilot.desktop import winevents as we
from copilot.desktop.uia_reader import Node
from copilot.schemas import (Condition, Element, FocusedRef, Foreground, Msg, RecentEvent, ScreenState,
                             WindowInfo)

TOAST_CLASS = "Windows.UI.Core.CoreWindow"
TOAST_PROCESS = "ShellExperienceHost.exe"


class Platform(Protocol):
    def foreground(self) -> int: ...
    def window_info(self, hwnd: int) -> Any: ...            # -> win32.WinInfo
    def app_windows(self) -> list[Any]: ...                 # -> list[win32.WinInfo]
    def read_window(self, hwnd: int) -> list[Node]: ...
    def focused(self) -> Node | None: ...
    def dpi_scale(self, hwnd: int) -> float: ...
    def root(self, hwnd: int) -> int: ...
    def read_window_quick(self, hwnd: int) -> list[Node]: ...   # shallow read for background watches


@dataclass
class Watch:
    id: str
    condition: Condition
    message: str
    created: float = field(default_factory=time.time)


def rank(nodes: list[Node]) -> list[Node]:
    """Order nodes for the agent: interactive and enabled first, then named containers; drop noise."""
    def key(n: Node) -> tuple:
        return (not n.interactive, not n.enabled, not n.name, n.depth, -n.area)
    keep = [n for n in nodes if n.area > 0 and (n.interactive or n.name)]
    return sorted(keep, key=key)


def matches(cond: Condition, fg_title: str, fg_process: str, nodes: list[Node], extra_text: str = "") -> bool:
    """All given condition keys must match (case-insensitive substring)."""
    low = str.casefold
    if cond.window_title_contains and low(cond.window_title_contains) not in low(fg_title):
        return False
    if cond.process and low(cond.process) != low(fg_process):
        return False
    if cond.element_name and not any(low(cond.element_name) in low(n.name) for n in nodes):
        return False
    if cond.text_contains:
        needle = low(cond.text_contains)
        hay = [extra_text, fg_title] + [n.name for n in nodes] + [n.value or "" for n in nodes]
        if not any(needle in low(h) for h in hay):
            return False
    return True


class ScreenStateStore:
    def __init__(self, platform: Platform, publish: Callable[[Msg], None], cfg: Any) -> None:
        self.p = platform
        self.publish = publish
        self.cfg = cfg                       # settings.monitor
        self.lock = threading.RLock()
        self.recent: deque[RecentEvent] = deque()
        self.nodes: list[Node] = []          # full foreground tree from the last read
        self.top: list[Node] = []            # ranked, capped list shown to the agent
        self.ids: dict[str, Node] = {}       # element id -> node (valid until next snapshot)
        self.fg_hwnd = 0
        self.fg: Any = None
        self.focused: Node | None = None
        self.dirty_at: float | None = None
        self.watches: dict[str, Watch] = {}
        self._watch_ids = itertools.count(1)
        self._known_windows: set[int] = set()
        self.paused = False

    # ---- events ----
    def _emit(self, type_: str, **data: Any) -> None:
        ev = RecentEvent(type=type_, ts=time.time(), data=data)
        with self.lock:
            self.recent.append(ev)
            self._trim()
        self.publish(Msg(type=type_, ts=ev.ts, source="desktop", data=data))
        self._check_watches(extra_text=" ".join(str(v) for v in data.values()))

    def _trim(self) -> None:
        cutoff = time.time() - self.cfg.recent_events_s
        while self.recent and (self.recent[0].ts < cutoff or len(self.recent) > self.cfg.recent_events_max):
            self.recent.popleft()

    def handle_raw(self, ev: we.RawEvent) -> None:
        """Translate one raw WinEvent. Cheap: never reads UIA here, only marks the state dirty."""
        if self.paused:
            return
        e = ev.event
        if e == we.EVENT_SYSTEM_FOREGROUND:
            wi = self.p.window_info(ev.hwnd)
            self._emit("event.foreground_changed", hwnd=ev.hwnd, title=wi.title, process=wi.process)
        elif e == we.EVENT_OBJECT_SHOW:
            wi = self.p.window_info(ev.hwnd)
            if wi.class_name == TOAST_CLASS and wi.process == TOAST_PROCESS:
                self._emit("event.notification", title=wi.title, text="")
            elif ev.hwnd not in self._known_windows and wi.title:
                self._known_windows.add(ev.hwnd)
                self._emit("event.window_opened", hwnd=ev.hwnd, title=wi.title, process=wi.process)
        elif e == we.EVENT_OBJECT_DESTROY:
            if ev.hwnd in self._known_windows:
                self._known_windows.discard(ev.hwnd)
                self._emit("event.window_closed", hwnd=ev.hwnd)
        elif e == we.EVENT_OBJECT_FOCUS:
            self._emit_light("event.focus_changed", hwnd=ev.hwnd)
        elif e == we.EVENT_OBJECT_NAMECHANGE:
            self._emit_light("event.name_changed", hwnd=ev.hwnd)
        elif e == we.EVENT_OBJECT_VALUECHANGE:
            self._emit_light("event.value_changed", hwnd=ev.hwnd)
        self.mark_dirty()

    def _emit_light(self, type_: str, hwnd: int) -> None:
        """Focus/name/value changes fire constantly; only those in the foreground window are reported."""
        if self.fg_hwnd and self._same_root(hwnd):
            self._emit(type_, hwnd=hwnd)

    def _same_root(self, hwnd: int) -> bool:
        return self.p.root(hwnd) == self.fg_hwnd

    def region_changed(self, rect: tuple[int, int, int, int]) -> None:
        if not self.paused:
            self._emit("event.region_changed", rect=list(rect))

    def mark_dirty(self) -> None:
        with self.lock:
            if self.dirty_at is None:
                self.dirty_at = time.monotonic()
            else:
                self.dirty_at = time.monotonic()  # debounce: restart the quiet period

    def due(self) -> bool:
        with self.lock:
            return self.dirty_at is not None and time.monotonic() - self.dirty_at >= self.cfg.debounce_ms / 1000

    # ---- reading ----
    def refresh(self) -> None:
        """Re-read the foreground window. Call from the UIA thread only."""
        with self.lock:
            self.dirty_at = None
        hwnd = self.p.foreground()
        nodes = self.p.read_window(hwnd) if hwnd else []
        focused = self.p.focused()
        top = rank(nodes)[: self.cfg.max_elements]
        with self.lock:
            self.fg_hwnd = hwnd
            self.fg = self.p.window_info(hwnd) if hwnd else None
            self.nodes = nodes
            self.top = top
            self.ids = {f"e{i + 1}": n for i, n in enumerate(top)}
            self.focused = focused
        self._check_watches()

    def element(self, element_id: str) -> Node | None:
        with self.lock:
            return self.ids.get(element_id)

    def id_for(self, node: Node) -> str:
        """Give a node outside the top list (e.g. from find_elements) an id valid until next refresh."""
        with self.lock:
            for k, v in self.ids.items():
                if v is node:
                    return k
            k = f"e{len(self.ids) + 1}"
            while k in self.ids:
                k = f"e{int(k[1:]) + 1}"
            self.ids[k] = node
            return k

    def to_element(self, element_id: str, n: Node) -> Element:
        return Element(id=element_id, name=n.name, control_type=n.control_type, automation_id=n.automation_id,
                       rect=n.rect, enabled=n.enabled, value=n.value, patterns=n.patterns, is_password=n.is_password)

    def snapshot(self) -> ScreenState:
        with self.lock:
            self._trim()
            fg = self.fg
            focused = None
            if self.focused is not None:
                fid = next((k for k, v in self.ids.items() if v.name == self.focused.name
                            and v.rect == self.focused.rect), "")
                focused = FocusedRef(id=fid, name=self.focused.name, control_type=self.focused.control_type)
            return ScreenState(
                ts=time.time(),
                foreground=Foreground(hwnd=fg.hwnd, pid=fg.pid, process=fg.process, title=fg.title, rect=fg.rect)
                if fg else None,
                focused=focused,
                elements=[self.to_element(k, n) for k, n in list(self.ids.items())[: self.cfg.max_elements]],
                windows=[WindowInfo(hwnd=w.hwnd, process=w.process, title=w.title, minimized=w.minimized)
                         for w in self.p.app_windows()],
                recent_events=list(self.recent),
                dpi_scale=self.p.dpi_scale(self.fg_hwnd) if self.fg_hwnd else 1.0,
            )

    def fg_title(self) -> str:
        with self.lock:
            return self.fg.title if self.fg else ""

    def fg_process(self) -> str:
        with self.lock:
            return self.fg.process if self.fg else ""

    def condition_met(self, cond: Condition) -> bool:
        with self.lock:
            return matches(cond, self.fg_title(), self.fg_process(), self.nodes)

    # ---- watches (Step 2.7) ----
    def add_watch(self, cond: Condition, message: str) -> str:
        wid = f"w{next(self._watch_ids)}"
        with self.lock:
            self.watches[wid] = Watch(wid, cond, message)
        self._check_watches()
        return wid

    def remove_watch(self, wid: str) -> bool:
        with self.lock:
            return self.watches.pop(wid, None) is not None

    def check_background(self, max_windows: int = 5) -> None:
        """While watches exist, also look inside non-foreground windows (e.g. a download in Chrome)."""
        with self.lock:
            watches = list(self.watches.values())
        if not watches:
            return
        wanted = {w.condition.process.casefold() for w in watches if w.condition.process}
        wins = [w for w in self.p.app_windows() if w.hwnd != self.fg_hwnd
                and (not wanted or w.process.casefold() in wanted)][:max_windows]
        fired: list[Watch] = []
        for win in wins:
            nodes = self.p.read_window_quick(win.hwnd)
            with self.lock:
                for w in list(self.watches.values()):
                    c = w.condition
                    if matches(c, win.title, win.process, nodes):
                        del self.watches[w.id]
                        fired.append(w)
        for w in fired:
            self._emit("event.watch_fired", watch_id=w.id, message=w.message)

    def _check_watches(self, extra_text: str = "") -> None:
        with self.lock:
            if not self.watches:
                return
            fired = [w for w in self.watches.values()
                     if matches(w.condition, self.fg_title(), self.fg_process(), self.nodes, extra_text)]
            for w in fired:
                del self.watches[w.id]
        for w in fired:
            self._emit("event.watch_fired", watch_id=w.id, message=w.message)
