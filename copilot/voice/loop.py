"""Steps 4.1-4.6: the voice state machine. Hardware is injected, so this file is unit-tested with fakes.

idle --hotkey--> listening --end of speech--> (transcribe, send cmd.user_text) --> idle
speech arrives (out.speak) --> synthesised and played; listen_after=True --> listening when playback ends
while playing: the user talks for 300 ms --> playback stops, cmd.cancel (unless it was a question), listening
"""
from __future__ import annotations

import queue
import threading
import time
import uuid
from typing import Any, Callable

import numpy as np

from copilot.voice.vad import BargeIn, Endpointer


class VoiceLoop:
    def __init__(self, *, mic: Any, vad_prob: Callable[[np.ndarray], float], vad_reset: Callable[[], None],
                 transcribe: Callable[[np.ndarray], str], synth: Callable[[str], np.ndarray], player: Any,
                 send: Callable[[str, dict], None], cfg: Any, log: Any,
                 beep: Callable[[str], None] = lambda kind: None) -> None:
        self.mic, self.vad_prob, self.vad_reset = mic, vad_prob, vad_reset
        self.transcribe, self.synth, self.player, self.send = transcribe, synth, player, send
        self.cfg, self.log, self.beep = cfg, log, beep
        self.ep = Endpointer(frame_ms=cfg.frame_ms, end_silence_ms=cfg.end_silence_ms,
                             max_utterance_s=cfg.max_utterance_s)
        self.barge = BargeIn(frame_ms=cfg.frame_ms, min_ms=cfg.barge_in_ms)
        self.state = "idle"
        self.captured: list[np.ndarray] = []
        self.events: queue.Queue[tuple[str, dict]] = queue.Queue()
        self.to_synth: queue.Queue[dict] = queue.Queue()
        self.turn_id = ""
        self.t_end = 0.0
        self.first_audio_logged: set[str] = set()
        self._stop = threading.Event()
        self.player.on_idle = self._on_playback_idle

    # ---- inputs from other threads ----
    def hotkey(self) -> None:
        self.events.put(("hotkey", {}))

    def speak(self, data: dict) -> None:
        self.to_synth.put(data)

    def stop(self) -> None:
        self._stop.set()

    def _on_playback_idle(self) -> None:
        if self.player.current.get("listen_after"):
            self.events.put(("listen", {}))

    # ---- synthesis worker ----
    def synth_worker(self) -> None:
        while not self._stop.is_set():
            try:
                data = self.to_synth.get(timeout=0.3)
            except queue.Empty:
                continue
            text = data.get("text", "").strip()
            if not text:
                continue
            audio = self.synth(text)
            tid = data.get("turn_id", "")
            if tid and tid not in self.first_audio_logged and tid == self.turn_id and self.t_end:
                self.first_audio_logged.add(tid)
                self.log.info("latency", extra={"data": {"turn": tid, "stage": "first_audio",
                                                         "ms": round((time.monotonic() - self.t_end) * 1000)}})
            self.player.play(audio, {"turn_id": tid, "listen_after": bool(data.get("listen_after"))})

    def cut_speech(self) -> dict:
        meta = dict(self.player.current)
        while not self.to_synth.empty():
            try:
                self.to_synth.get_nowait()
            except queue.Empty:
                break
        self.player.stop()
        return meta

    # ---- main loop ----
    def start_listening(self, with_preroll: bool) -> None:
        self.state = "listening"
        self.ep.reset()
        self.vad_reset()
        self.captured = self.mic.take_preroll() if with_preroll else []
        self.beep("start")

    def run(self) -> None:
        while not self._stop.is_set():
            self.handle_events()
            frame = self.mic.read(0.1)
            if frame is not None:
                self.step(frame)

    def handle_events(self) -> None:
        while not self.events.empty():
            kind, _ = self.events.get_nowait()
            if kind == "hotkey":
                if self.state == "listening":          # second press: cancel listening
                    self.state = "idle"
                    self.beep("cancel")
                    continue
                if self.player.busy():
                    meta = self.cut_speech()
                    self.send("cmd.cancel", {"turn_id": meta.get("turn_id", "")})
                self.start_listening(with_preroll=True)
            elif kind == "listen" and self.state == "idle":
                self.start_listening(with_preroll=False)

    def step(self, frame: np.ndarray) -> None:
        if self.state == "idle":
            if self.player.busy():
                if self.barge.feed(self.vad_prob(frame)):
                    self.barge.reset()
                    meta = self.cut_speech()
                    if not meta.get("listen_after"):
                        self.send("cmd.cancel", {"turn_id": meta.get("turn_id", "")})
                    self.log.info("barge-in", extra={"data": {"turn": meta.get("turn_id", "")}})
                    self.start_listening(with_preroll=True)
            else:
                self.barge.reset()
            return
        # listening
        self.captured.append(frame)
        ev = self.ep.feed(self.vad_prob(frame))
        if ev == "timeout":
            self.state = "idle"
            self.beep("cancel")
            self.log.info("no speech heard")
        elif ev == "end":
            self.state = "idle"
            self.t_end = time.monotonic()
            self.beep("end")
            self.finish_utterance(np.concatenate(self.captured) if self.captured else np.zeros(0, np.float32))

    def finish_utterance(self, audio: np.ndarray) -> None:
        text = self.transcribe(audio)
        ms = round((time.monotonic() - self.t_end) * 1000)
        if not text:
            self.log.info("empty transcript", extra={"data": {"ms": ms}})
            return
        self.turn_id = uuid.uuid4().hex[:8]
        self.log.info("latency", extra={"data": {"turn": self.turn_id, "stage": "transcript", "ms": ms,
                                                 "text": text[:200]}})
        self.send("cmd.user_text", {"text": text, "turn_id": self.turn_id, "source": "voice"})
