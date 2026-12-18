"""The talk box (Alt+V): a small window where your words appear live as you speak, editable before sending,
with Veda's reply underneath. Built as a tkinter Toplevel on the bubble's Tk thread (one Tk per process).

BoxModel holds the text logic and is unit-tested; TalkBox only draws it.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any, Callable

STATUS_TEXT = {"listening": "Listening\u2026", "waiting": "Go on\u2026 (Enter sends, or pause 5 s)",
               "thinking": "Thinking\u2026", "acting": "Working\u2026", "speaking": "Speaking\u2026",
               "edited": "Edited \u2014 press Enter to send", "ready": "Press Alt+V or just talk", "awake": "Listening\u2026"}


BUSY = {"thinking": "#f0a82e", "acting": "#ff6b9a", "speaking": "#c9bde0"}


@dataclass
class BoxModel:
    """What the box shows. Live text never overwrites what the user typed."""
    you: str = ""
    reply: list[str] = field(default_factory=list)
    edited: bool = False
    status: str = "listening"

    def live(self, text: str) -> bool:
        """A live transcript update. Returns True if it changed what is shown."""
        if self.edited or text == self.you:
            return False
        self.you = text
        return True

    def final(self, text: str) -> None:
        """The command that is being sent: shown as-is, and the old reply is cleared."""
        self.you, self.edited, self.reply = text, False, []

    def user_edit(self, text: str) -> None:
        self.you, self.edited = text, True

    def add_reply(self, text: str) -> None:
        self.reply.append(text)

    def reset(self) -> None:
        self.you, self.edited, self.reply, self.status = "", False, [], "listening"


class TalkBox:
    """Created and used only on the Tk thread (bubble.py forwards box_* messages here)."""

    def __init__(self, root: Any, on_submit: Callable[[str], None], on_close: Callable[[], None],
                 on_edit: Callable[[], None]) -> None:
        import tkinter as tk

        self.m = BoxModel()
        self.on_submit, self.on_close, self.on_edit = on_submit, on_close, on_edit
        w = tk.Toplevel(root)
        self.w = w
        w.title("Veda")
        w.attributes("-topmost", True)
        if sys.platform == "win32":
            w.attributes("-toolwindow", True)
        bg, fg, dim, accent = "#1e1a24", "#f4f1f8", "#a99fb8", "#2f8cff"
        w.configure(bg=bg)
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        ww, wh = 560, 260
        w.geometry(f"{ww}x{wh}+{(sw - ww) // 2}+{sh - wh - 90}")
        self.status = tk.Label(w, text="", bg=bg, fg=accent, font=("Segoe UI", 10, "bold"), anchor="w")
        self.status.pack(fill="x", padx=12, pady=(10, 2))
        self.you = tk.Text(w, height=3, wrap="word", bg="#2a2433", fg=fg, insertbackground=fg, relief="flat",
                           font=("Segoe UI", 12), padx=8, pady=6)
        self.you.pack(fill="x", padx=12)
        tk.Label(w, text="Veda", bg=bg, fg=dim, font=("Segoe UI", 9), anchor="w").pack(fill="x", padx=12,
                                                                                    pady=(8, 0))
        frame = tk.Frame(w, bg=bg)
        frame.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        self.reply = tk.Text(frame, wrap="word", bg=bg, fg=fg, relief="flat", font=("Segoe UI", 11), height=5,
                             state="disabled")
        bar = tk.Scrollbar(frame, command=self.reply.yview)
        self.reply.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.reply.pack(side="left", fill="both", expand=True)
        tk.Label(w, text="Enter: send \u00b7 Shift+Enter: new line \u00b7 Esc: close", bg=bg, fg=dim,
                 font=("Segoe UI", 8), anchor="e").pack(fill="x", padx=12, pady=(0, 6))
        self.you.bind("<Return>", self._enter)
        self.you.bind("<KeyRelease>", self._typed)
        w.bind("<Escape>", lambda _e: self.on_close())
        w.protocol("WM_DELETE_WINDOW", self.on_close)
        w.withdraw()

    # ---- events from the user ----
    def _enter(self, e: Any) -> str | None:
        if e.state & 0x0001:          # Shift+Enter: new line
            return None
        text = self.you.get("1.0", "end").strip()
        if text:
            self.on_submit(text)
        return "break"

    def _typed(self, e: Any) -> None:
        if e.keysym in ("Return", "Escape", "Shift_L", "Shift_R", "Control_L", "Control_R"):
            return
        text = self.you.get("1.0", "end").strip()
        if text != self.m.you:
            self.m.user_edit(text)
            self._status("edited")
            self.on_edit()

    # ---- messages from the voice loop ----
    def handle(self, kind: str, val: Any) -> None:
        if kind == "box_open":
            self.m.reset()
            self._set_you("")
            self._set_reply("")
            self._status("listening")
            self.w.deiconify()
            self.w.lift()
            self.w.focus_force()
            self.you.focus_set()
        elif kind == "box_close":
            self.w.withdraw()
        elif kind == "box_live" and self.m.live(val):
            self._set_you(val)
        elif kind == "box_final":
            self.m.final(val)
            self._set_you(val)
            self._set_reply("")
        elif kind == "box_reply":
            self.m.add_reply(val)
            self._set_reply(" ".join(self.m.reply))
        elif kind == "box_status" and not (self.m.edited and val in ("listening", "waiting")):
            self._status(val)

    def _status(self, state: str) -> None:
        self.m.status = state
        self.status.configure(text=STATUS_TEXT.get(state, state))

    def tick(self, t: float) -> None:
        """Called ~30 times a second: animate the status so you can see Veda is busy."""
        if self.m.status in BUSY:
            dots = "●" * (int(t * 3) % 4) + "○" * (3 - int(t * 3) % 4)
            colour = BUSY[self.m.status]
            self.status.configure(text=f"{STATUS_TEXT[self.m.status].rstrip(chr(8230))}  {dots}", fg=colour)
        elif self.m.status in ("listening", "waiting", "awake"):
            self.status.configure(fg="#2f8cff")

    def _set_you(self, text: str) -> None:
        self.you.delete("1.0", "end")
        self.you.insert("1.0", text)

    def _set_reply(self, text: str) -> None:
        self.reply.configure(state="normal")
        self.reply.delete("1.0", "end")
        self.reply.insert("1.0", text)
        self.reply.see("end")
        self.reply.configure(state="disabled")
