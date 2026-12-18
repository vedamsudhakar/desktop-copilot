"""Steps 8.1-8.2: an animated bubble that shows Veda is listening, thinking, working or speaking.

Drawn with tkinter (ships with Python). Always on top, no frame, never takes focus, not in Alt+Tab, draggable.
All public methods are thread-safe: they queue a change that the tkinter thread applies 30 times a second.

    python -m copilot.voice.bubble --demo     # cycles through every state for a visual check
"""
from __future__ import annotations

import gc
import json
import math
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

# state -> (main colour, glow colour, label)
STATES: dict[str, tuple[str, str, str]] = {
    "ready": ("#5b5566", "#3a3542", "Veda"),
    "awake": ("#3d7bd9", "#22406e", "Listening"),
    "listening": ("#2f8cff", "#1b4f99", "Listening"),
    "waiting": ("#2f8cff", "#1b4f99", "Go on\u2026"),
    "thinking": ("#f0a82e", "#7a5214", "Thinking"),
    "acting": ("#ff6b9a", "#7d2a45", "Working"),
    "speaking": ("#e9e4f2", "#6d5f8a", "Speaking"),
}
KEY = "#010203"            # transparent colour key (Windows)
CAPTION_FADE_S = 4.0


def style_at(state: str, t: float, level: float) -> dict[str, Any]:
    """What to draw at time t: pure, so it is unit-tested. Returns colours, core scale and ring scale (0-1)."""
    main, glow, label = STATES.get(state, STATES["ready"])
    level = max(0.0, min(1.0, level))
    if state == "ready":
        core, ring = 0.55 + 0.04 * math.sin(t * 1.2), 0.0                 # slow breathing, small
    elif state == "awake":
        core, ring = 0.7, 0.25 + 0.08 * math.sin(t * 1.6)                 # soft glow between turns
    elif state == "listening":
        core, ring = 0.75, 0.2 + 0.8 * level                              # ring follows the voice
    elif state == "waiting":
        core, ring = 0.75, 0.3 + 0.2 * (0.5 + 0.5 * math.sin(t * 4.0))   # gentle "go on" pulse
    elif state == "speaking":
        core, ring = 0.75 + 0.05 * math.sin(t * 9.0), 0.35 + 0.15 * abs(math.sin(t * 5.0))
    else:  # thinking, acting: the arc spins (drawn from t), core steady
        core, ring = 0.72, 0.0
    return {"main": main, "glow": glow, "label": label, "core": core, "ring": ring,
            "arc_start": (t * 360) % 360 if state in ("thinking", "acting") else None}


def start_position(corner: str, screen_w: int, screen_h: int, w: int, h: int, margin: int = 24) -> tuple[int, int]:
    x = margin if "left" in corner else screen_w - w - margin
    y = margin if "top" in corner else screen_h - h - margin - 48        # stay above the taskbar
    return x, y


def load_position(path: Path) -> tuple[int, int] | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return int(d["x"]), int(d["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_position(path: Path, x: int, y: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"x": x, "y": y}), encoding="utf-8")


class Bubble:
    def __init__(self, size_px: int = 72, captions: bool = True, corner: str = "bottom-right",
                 position_file: Path | None = None) -> None:
        self.size, self.captions, self.corner = size_px, captions, corner
        self.position_file = position_file
        self.q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.state, self.level, self.caption, self.caption_at = "ready", 0.0, "", 0.0
        self.visible = True
        self.box: Any = None                       # TalkBox, built on the Tk thread
        self.box_callbacks: tuple[Any, Any, Any] | None = None   # (on_submit, on_close, on_edit) from the voice loop
        self.orb_hidden = False
        self._thread = threading.Thread(target=self._run_logged, name="bubble", daemon=True)

    # ---- thread-safe API ----
    def start(self) -> "Bubble":
        self._thread.start()
        return self

    def set_state(self, state: str) -> None:
        self.q.put(("state", state))
        self.q.put(("box_status", state))          # the talk box shows the same state, animated

    def set_level(self, level: float) -> None:
        self.q.put(("level", level))

    def set_caption(self, text: str) -> None:
        self.q.put(("caption", text))

    # talk box (Alt+V): forwarded to the TalkBox on the Tk thread
    def box_open(self) -> None:
        self.q.put(("box_open", None))

    def box_close(self) -> None:
        self.q.put(("box_close", None))

    def box_live(self, text: str) -> None:
        self.q.put(("box_live", text))

    def box_final(self, text: str) -> None:
        self.q.put(("box_final", text))

    def box_reply(self, text: str) -> None:
        self.q.put(("box_reply", text))

    def box_status(self, state: str) -> None:
        self.q.put(("box_status", state))

    def show(self) -> None:
        self.q.put(("show", True))

    def hide(self) -> None:
        self.q.put(("show", False))

    def close(self, timeout_s: float = 2.0) -> None:
        """Ask the bubble to quit and wait for its thread, so Tk is freed there and not at interpreter exit."""
        self.q.put(("quit", None))
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout_s)

    # ---- tkinter thread ----
    def _run_logged(self) -> None:
        try:
            self._run()
        except Exception as e:  # noqa: BLE001  the bubble is optional; Veda keeps working without it
            sys.stderr.write(f"bubble disabled: {e}\n")
        finally:
            # Tk must be freed on the thread that created it. If the last reference died later on the
            # main thread, Tcl would abort the whole process with "Tcl_AsyncDelete ... wrong thread".
            self.root = None
            gc.collect()

    def _run(self) -> None:
        import tkinter as tk

        s = self.size
        w, h = max(s * 4, 280), s + (44 if self.captions else 8)
        root = tk.Tk()
        self.root = root
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=KEY)
        if sys.platform == "win32":
            root.attributes("-transparentcolor", KEY)
        pos = (load_position(self.position_file) if self.position_file else None) or \
            start_position(self.corner, root.winfo_screenwidth(), root.winfo_screenheight(), w, h)
        root.geometry(f"{w}x{h}+{pos[0]}+{pos[1]}")
        canvas = tk.Canvas(root, width=w, height=h, bg=KEY, highlightthickness=0)
        canvas.pack()
        self._no_focus(root)
        drag = {"x": 0, "y": 0}

        def press(e: Any) -> None:
            drag["x"], drag["y"] = e.x, e.y

        def move(e: Any) -> None:
            root.geometry(f"+{root.winfo_x() + e.x - drag['x']}+{root.winfo_y() + e.y - drag['y']}")

        def release(_: Any) -> None:
            if self.position_file:
                save_position(self.position_file, root.winfo_x(), root.winfo_y())

        canvas.bind("<ButtonPress-1>", press)
        canvas.bind("<B1-Motion>", move)
        canvas.bind("<ButtonRelease-1>", release)
        cx, cy = w // 2, s // 2 + 4
        if self.box_callbacks is not None:
            from copilot.voice.talkbox import TalkBox
            self.box = TalkBox(root, *self.box_callbacks)
        if self.orb_hidden:
            root.withdraw()

        def frame() -> None:
            while not self.q.empty():
                kind, val = self.q.get_nowait()
                if kind == "state":
                    self.state = val
                elif kind == "level":
                    self.level = 0.6 * self.level + 0.4 * float(val)       # smooth
                elif kind == "caption":
                    self.caption, self.caption_at = val, time.monotonic()
                elif kind == "show":
                    self.visible = val
                    root.deiconify() if val else root.withdraw()
                elif kind == "quit":
                    root.destroy()
                    return
                elif kind.startswith("box_") and self.box is not None:
                    self.box.handle(kind, val)
            if self.box is not None:
                self.box.tick(time.monotonic())
            st = style_at(self.state, time.monotonic(), self.level)
            canvas.delete("all")
            r = s / 2
            if st["ring"] > 0:
                rr = r * (0.8 + 0.2 * st["ring"])
                canvas.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=st["glow"], outline="")
            rc = r * st["core"]
            canvas.create_oval(cx - rc, cy - rc, cx + rc, cy + rc, fill=st["main"], outline="")
            if st["arc_start"] is not None:
                ra = r * 0.92
                canvas.create_arc(cx - ra, cy - ra, cx + ra, cy + ra, start=st["arc_start"], extent=100,
                                  style="arc", outline=st["main"], width=4)
            if self.captions and self.caption and time.monotonic() - self.caption_at < CAPTION_FADE_S + 30:
                text = self.caption if len(self.caption) <= 90 else self.caption[:87] + "\u2026"
                canvas.create_text(cx, s + 12, text=text, fill="#f4f1f8", width=w - 16,
                                   font=("Segoe UI", 10), anchor="n")
                if time.monotonic() - self.caption_at > CAPTION_FADE_S and self.state in ("ready", "awake"):
                    self.caption = ""
            root.after(33, frame)

        frame()
        root.mainloop()

    @staticmethod
    def _no_focus(root: Any) -> None:
        """Windows: never activate on click, keep out of Alt+Tab and the taskbar."""
        if sys.platform != "win32":
            return
        import ctypes

        GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = -20, 0x08000000, 0x00000080, 0x00000008
        root.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)


def _demo() -> None:
    b = Bubble(captions=True).start()
    steps = [("ready", "", 3), ("listening", "", 4), ("waiting", "", 3), ("thinking", "\u201copen Paint\u201d", 3),
             ("acting", "\u201copen Paint\u201d", 3), ("speaking", "Paint's open.", 3), ("awake", "", 4)]
    t0 = time.monotonic()
    for state, caption, secs in steps:
        print(f"state: {state}")
        b.set_state(state)
        if caption:
            b.set_caption(caption)
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if state == "listening":
                b.set_level(abs(math.sin((time.monotonic() - t0) * 3)))
            time.sleep(0.05)
    b.close()


if __name__ == "__main__":
    if "--demo" in sys.argv:
        _demo()
    else:
        print(__doc__)
