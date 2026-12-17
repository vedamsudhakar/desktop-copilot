"""Fake Windows platform for desktop tests."""
from __future__ import annotations

from dataclasses import dataclass, field

from copilot.desktop.uia_reader import Node


@dataclass
class FakeWin:
    hwnd: int
    pid: int = 1
    process: str = "app.exe"
    title: str = ""
    class_name: str = "Win"
    rect: tuple = (0, 0, 800, 600)
    minimized: bool = False


def node(name: str, ctype: str = "Button", rect=(10, 10, 50, 30), patterns=None, value=None, depth=2,
         enabled=True, is_password=False) -> Node:
    return Node(name=name, control_type=ctype, automation_id="", class_name="", rect=rect, enabled=enabled,
                offscreen=False, is_password=is_password, value=value, patterns=patterns or [], depth=depth)


@dataclass
class FakePlatform:
    fg: int = 1
    windows: dict = field(default_factory=dict)
    trees: dict = field(default_factory=dict)
    focus: Node | None = None
    reads: int = 0

    def foreground(self) -> int:
        return self.fg

    def window_info(self, hwnd: int) -> FakeWin:
        return self.windows.get(hwnd, FakeWin(hwnd))

    def app_windows(self) -> list:
        return [w for w in self.windows.values() if w.title]

    def read_window(self, hwnd: int) -> list[Node]:
        self.reads += 1
        return list(self.trees.get(hwnd, []))

    read_window_quick = read_window

    def focused(self) -> Node | None:
        return self.focus

    def dpi_scale(self, hwnd: int) -> float:
        return 1.25

    def root(self, hwnd: int) -> int:
        return hwnd
