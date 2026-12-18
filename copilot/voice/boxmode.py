"""Talk box (Alt+V) behaviour for VoiceLoop: open/close, edits, Enter to send, live transcript."""
from __future__ import annotations

from typing import Any



class TalkBoxMixin:
    """Mixed into VoiceLoop; uses its state (events, ep, ui, player, send, ...)."""

    def set_live(self, captioner: Any, every_s: float, in_bubble: bool) -> None:
        self.live, self.live_in_bubble = captioner, in_bubble
        self.live_every = max(5, int(every_s * 1000 / self.cfg.frame_ms))

    # talk box callbacks (called from the Tk thread)
    def box_toggle(self) -> None:
        self.events.put(("box_toggle", {}))

    def box_submit(self, text: str) -> None:
        self.events.put(("box_submit", {"text": text}))

    def box_edit(self) -> None:
        self.events.put(("box_edit", {}))

    def box_close_request(self) -> None:
        self.events.put(("box_close", {}))

    def on_live_text(self, text: str, utterance: int) -> None:
        """From the live captioner thread: show the words so far (never sent; display only)."""
        if utterance != self.utterance or self.state != "listening":
            return
        if self.box_open:
            self.ui.box_live(text)
        elif self.live_in_bubble:
            self.ui.set_caption(text)

    def _open_box(self) -> None:
        self.box_open, self.box_edited = True, False
        if self.player.busy():
            meta = self.cut_speech()
            self.send("cmd.cancel", {"turn_id": meta.get("turn_id", "")})
        # In the box the command ends on Enter or a 5 s pause only, never on a short pause.
        self._saved_ask = self.ep.ask
        self.ep.ask = lambda: 0.0
        self.ui.box_open()
        self.start_listening(with_preroll=False)
        self.log.info("talk box open")

    def _close_box(self) -> None:
        self.box_open = self.box_edited = False
        self.ep.ask = self._saved_ask
        self.ui.box_close()
        if self.state == "listening" and not self.awake:
            self.state = "idle"
        self.ui.set_state(self._rest_state())
        self.log.info("talk box closed")
