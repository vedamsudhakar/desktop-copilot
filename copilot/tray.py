"""Step 6.2: tray icon (status colour, Pause/Resume/Quit) and the kill-switch hotkey. Runs in the supervisor."""
from __future__ import annotations

import threading
from typing import Callable

from copilot import bus
from copilot.log import get_logger

log = get_logger("supervisor", "tray")
COLOURS = {"idle": (120, 120, 130), "listening": (40, 160, 255), "thinking": (255, 190, 40),
           "acting": (255, 100, 140), "paused": (70, 70, 70)}


def icon_image(state: str):  # -> PIL.Image
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill=COLOURS.get(state, COLOURS["idle"]) + (255,))
    d.ellipse((22, 22, 42, 42), fill=(255, 255, 255, 230))
    return img


class Tray:
    def __init__(self, control: Callable[[str], None], quit_: Callable[[], None], status_port: int,
                 kill_hotkey: str) -> None:
        self.control, self.quit_ = control, quit_
        self.status_port, self.kill_hotkey = status_port, kill_hotkey
        self.paused = False
        self.wake_on = True
        self.bubble_on = True
        self.icon = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run_logged, name="tray", daemon=True)

    def kill(self) -> None:
        log.warning("kill switch pressed")
        self.control("ctl.stop_all")

    def _toggle_pause(self, *_: object) -> None:
        self.paused = not self.paused
        self.control("ctl.pause_watch" if self.paused else "ctl.resume_watch")
        self._set("paused" if self.paused else "idle")

    def _toggle_wake(self, *_: object) -> None:
        self.wake_on = not self.wake_on
        self.control("ctl.wake_on" if self.wake_on else "ctl.wake_off")
        self._set("paused" if self.paused else "idle")

    def _toggle_bubble(self, *_: object) -> None:
        self.bubble_on = not self.bubble_on
        self.control("ctl.bubble_on" if self.bubble_on else "ctl.bubble_off")

    def _set(self, state: str) -> None:
        if self.icon is not None:
            self.icon.icon = icon_image(state)
            hint = ' (say "Hey Veda")' if self.wake_on and state == "idle" else ""
            self.icon.title = f"Veda: {state}{hint}"

    def _status_loop(self) -> None:
        s = bus.sub(self.status_port, ("out.status",))
        while not self._stop.is_set():
            try:
                m = bus.recv(s, 0.5)
            except (bus.BusTimeout, bus.BadMessage):
                continue
            if not self.paused:
                self._set(m.data.get("state", "idle"))
        s.close()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Remove the icon and end the tray thread."""
        self._stop.set()
        if self.icon is not None:
            self.icon.stop()
        self._thread.join(3)

    def _run_logged(self) -> None:
        try:
            self._run()
        except Exception:
            log.exception("tray failed; the copilot keeps running without it")

    def _run(self) -> None:
        import pystray
        from pynput import keyboard

        keys = keyboard.GlobalHotKeys({self.kill_hotkey: self.kill})
        keys.start()
        threading.Thread(target=self._status_loop, name="tray-status", daemon=True).start()

        menu = pystray.Menu(
            pystray.MenuItem("Stop what it's doing", lambda *_: self.kill()),
            pystray.MenuItem(lambda _: "Resume watching" if self.paused else "Pause watching", self._toggle_pause),
            pystray.MenuItem("Wake word \"Hey Veda\"", self._toggle_wake, checked=lambda _: self.wake_on),
            pystray.MenuItem("Show bubble", self._toggle_bubble, checked=lambda _: self.bubble_on),
            pystray.MenuItem("Quit", lambda *_: self.quit_()),  # the supervisor then calls stop()
        )
        self.icon = pystray.Icon("veda", icon_image("idle"), 'Veda: idle (say "Hey Veda")', menu)
        try:
            self.icon.run()
        finally:
            keys.stop()
