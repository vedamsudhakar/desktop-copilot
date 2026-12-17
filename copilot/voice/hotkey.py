"""Step 4.1: global hotkeys with pynput (format like "<ctrl>+<alt>+<space>")."""
from __future__ import annotations

from typing import Callable


class Hotkeys:
    def __init__(self, bindings: dict[str, Callable[[], None]]) -> None:
        from pynput import keyboard

        self.listener = keyboard.GlobalHotKeys(bindings)

    def start(self) -> "Hotkeys":
        self.listener.start()
        return self

    def stop(self) -> None:
        self.listener.stop()
