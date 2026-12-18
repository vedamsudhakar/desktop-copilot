"""The voice state machine (Phases 4, 7, 8). Hardware is injected, so this file is unit-tested with fakes.

asleep: listens only for the hotkey or "Hey Veda".
listening: records until the end of the turn: Smart Turn says "finished" after a short pause, or 5 s of silence.
  The text goes to the agent as cmd.user_text.
awake (conversation mode, Step 8.9): after "Hey Veda" or the hotkey, Veda listens again by itself after every
  reply, until "go to sleep" (or the optional idle timeout). It pauses listening while it is talking.
questions (listen_after): Veda listens for the answer for answer_wait_s, without the wake word.
while Veda talks: talking over it for 300 ms, or "Hey Veda", stops it (and cancels the turn unless it was a question).
"""
from __future__ import annotations

import queue
import threading
import time
import uuid
from typing import Any, Callable

import numpy as np

from copilot.voice.boxmode import TalkBoxMixin
from copilot.voice.conversation import is_sleep_phrase, worth_sending
from copilot.voice.stt import strip_wake
from copilot.voice.vad import BargeIn, Endpointer
from copilot.voice.wake import Chunker, Detector, WakeGate

RESUME_AFTER_PLAYBACK_S = 0.3      # don't hear Veda's own last word


class NullUI:
    def set_state(self, state: str) -> None: ...
    def set_level(self, level: float) -> None: ...
    def set_caption(self, text: str) -> None: ...
    def box_open(self) -> None: ...
    def box_close(self) -> None: ...
    def box_live(self, text: str) -> None: ...
    def box_final(self, text: str) -> None: ...
    def box_reply(self, text: str) -> None: ...


class VoiceLoop(TalkBoxMixin):
    def __init__(self, *, mic: Any, vad_prob: Callable[[np.ndarray], float], vad_reset: Callable[[], None],
                 transcribe: Callable[[np.ndarray], Any], synth: Callable[[str], np.ndarray], player: Any,
                 send: Callable[[str, dict], None], cfg: Any, log: Any,
                 beep: Callable[[str], None] = lambda kind: None,
                 wake: Detector | None = None, wake_cfg: Any = None,
                 conv_cfg: Any = None, ui: Any = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.mic, self.vad_prob, self.vad_reset = mic, vad_prob, vad_reset
        self._transcribe, self.synth, self.player, self.send = transcribe, synth, player, send
        self.cfg, self.log, self.beep, self.clock = cfg, log, beep, clock
        self.ui = ui or NullUI()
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
        self.default_no_speech_s = self.ep.no_speech_timeout_s
        self._cache: tuple[int, Any] | None = None
        # wake word (Phase 7)
        self.wake, self.wake_cfg = wake, wake_cfg
        self.wake_enabled = wake is not None
        self.chunker = Chunker(wake.chunk) if wake is not None else None
        self.gate = WakeGate(wake_cfg.threshold, wake_cfg.threshold_while_speaking, wake_cfg.refractory_s) \
            if wake is not None else None
        self.woke = False                # the current listening started from the wake word
        self.wake_retry_used = False
        # conversation mode and questions (Phase 8)
        self.conv = conv_cfg
        self.awake = False
        self.awake_until: float | None = None
        self.answering = False           # listening for the answer to Veda's question
        self.playback_ended_at = -1e9
        # talk box (Alt+V) and live transcript
        self.box_open = False
        self.box_edited = False          # the user typed in the box: wait for Enter, don't auto-send
        self._saved_ask: Any = None
        self.live: Any = None
        self.live_every = 22             # frames between live transcripts (~0.7 s)
        self.live_in_bubble = False
        self.utterance = 0
        self._live_count = 0

    # ---- setup and inputs from other threads ----
    def set_turn_model(self, model: Any, turn_cfg: Any) -> None:
        """Step 8.3: end the turn when the model says "finished" instead of after a fixed silence."""
        if model is None:
            return
        self.ep.ask = lambda: model.complete_prob(self._recent_audio())
        self.ep.min_silence_ms = turn_cfg.min_silence_ms
        self.ep.complete_threshold = turn_cfg.complete_threshold
        self.ep.max_pause_ms = turn_cfg.max_pause_ms

    def hotkey(self) -> None:
        self.events.put(("hotkey", {}))

    def speak(self, data: dict) -> None:
        self.to_synth.put(data)

    def agent_status(self, state: str) -> None:
        """out.status from the agent (thinking / acting / idle) for the bubble."""
        if self.state != "listening" and not self.player.busy():
            self.ui.set_state(state if state in ("thinking", "acting") else self._rest_state())

    def stop(self) -> None:
        self._stop.set()

    def set_wake(self, enabled: bool) -> None:
        """ctl.wake_on / ctl.wake_off (tray menu). Only matters when a detector is loaded."""
        self.events.put(("wake_on" if enabled else "wake_off", {}))

    def _on_playback_idle(self) -> None:
        self.playback_ended_at = self.clock()
        if self.player.current.get("listen_after"):
            self.events.put(("listen_answer", {}))
        else:
            self.ui.set_state(self._rest_state())

    def _rest_state(self) -> str:
        return "awake" if self.awake else "ready"

    # ---- transcription with a one-entry cache (the turn check and the final text often see the same audio) ----
    def transcribe_cached(self, audio: np.ndarray) -> Any:
        key = len(audio)
        if self._cache is None or self._cache[0] != key:
            self._cache = (key, self._transcribe(audio))
        return self._cache[1]

    def _recent_audio(self) -> np.ndarray:
        return np.concatenate(self.captured)[-16000 * 8:] if self.captured else np.zeros(0, np.float32)

    # ---- synthesis worker ----
    def synth_worker(self) -> None:
        while not self._stop.is_set():
            try:
                data = self.to_synth.get(timeout=0.3)
            except queue.Empty:
                continue
            self._play(data)

    def _play(self, data: dict) -> None:
        text = data.get("text", "").strip()
        if not text:
            return
        audio = self.synth(text)
        tid = data.get("turn_id", "")
        if tid and tid not in self.first_audio_logged and tid == self.turn_id and self.t_end:
            self.first_audio_logged.add(tid)
            self.log.info("latency", extra={"data": {"turn": tid, "stage": "first_audio",
                                                     "ms": round((self.clock() - self.t_end) * 1000)}})
        self.ui.set_state("speaking")
        self.ui.set_caption(text)
        if self.box_open:
            self.ui.box_reply(text)
        self.player.play(audio, {"turn_id": tid, "listen_after": bool(data.get("listen_after")),
                                 "final": bool(data.get("final"))})

    def cut_speech(self) -> dict:
        meta = dict(self.player.current)
        while not self.to_synth.empty():
            try:
                self.to_synth.get_nowait()
            except queue.Empty:
                break
        self.player.stop()
        return meta

    # ---- awake / asleep ----
    def wake_up(self) -> None:
        if self.conv is not None and self.conv.enabled:
            self.awake = True
            self._extend_awake()

    def _extend_awake(self) -> None:
        t = self.conv.idle_timeout_s if self.conv is not None else 0
        self.awake_until = self.clock() + t if t else None

    def _awake_expired(self) -> bool:
        return self.awake_until is not None and self.clock() >= self.awake_until

    def go_to_sleep(self, say: str = "") -> None:
        self.awake = False
        self.awake_until = None
        self.state = "idle"
        self.answering = False
        self.beep("cancel")
        self.ui.set_state("ready")
        if say:
            self.speak({"text": say, "turn_id": "local", "final": True})
        self.log.info("asleep")

    # ---- listening ----
    def start_listening(self, with_preroll: bool, no_speech_s: float | None = None, woke: bool = False,
                        quiet: bool = False, answering: bool = False) -> None:
        self.state = "listening"
        self.ep.reset()
        self.ep.no_speech_timeout_s = no_speech_s or self.default_no_speech_s
        self.vad_reset()
        self.captured = self.mic.take_preroll() if with_preroll else []
        self.woke = woke
        self.answering = answering
        self.utterance += 1
        self._live_count = 0
        if not woke:
            self.wake_retry_used = False
        if self.wake is not None:
            self.chunker.reset()
            self.wake.reset()
        self.ui.set_state("listening")
        if not quiet:
            self.beep("start")

    def _wake_heard(self, frame: np.ndarray, speaking: bool) -> bool:
        if not (self.wake_enabled and self.wake is not None):
            return False
        for chunk in self.chunker.feed(frame):
            score = self.wake.score(chunk)
            if self.gate.hit(score, speaking):
                self.log.info("wake word", extra={"data": {"model": self.wake.name, "score": round(score, 3),
                                                           "while_speaking": speaking}})
                return True
        return False

    def _on_wake(self) -> None:
        # No pre-roll: it would hold "Hey Veda" itself. The command may follow at once or after a pause.
        self.wake_retry_used = False
        self.wake_up()
        self.start_listening(with_preroll=False, no_speech_s=self.wake_cfg.command_wait_s, woke=True)

    def run(self) -> None:
        while not self._stop.is_set():
            self.handle_events()
            frame = self.mic.read(0.1)
            if frame is not None:
                self.step(frame)

    def handle_events(self) -> None:
        while not self.events.empty():
            kind, _ = self.events.get_nowait()   # _ = event data
            if kind == "hotkey":
                if self.state == "listening" and not self.awake:     # second press: cancel listening
                    self.state = "idle"
                    self.beep("cancel")
                    self.ui.set_state("ready")
                    continue
                if self.state == "listening" and self.awake:          # pressing while awake: go to sleep
                    self.go_to_sleep()
                    continue
                if self.player.busy():
                    meta = self.cut_speech()
                    self.send("cmd.cancel", {"turn_id": meta.get("turn_id", "")})
                self.wake_up()
                self.start_listening(with_preroll=True)
            elif kind == "listen_answer":
                if self.state != "listening" or not self.ep.started:
                    wait = self.conv.answer_wait_s if self.conv is not None else None
                    self.start_listening(with_preroll=False, no_speech_s=wait, answering=True)
            elif kind == "listen" and self.state == "idle":
                self.start_listening(with_preroll=False)
            elif kind == "box_toggle":
                self._close_box() if self.box_open else self._open_box()
            elif kind == "box_close" and self.box_open:
                self._close_box()
            elif kind == "box_edit" and self.box_open:
                self.box_edited = True
            elif kind == "box_submit" and self.box_open:
                self.state = "idle"
                self.box_edited = False
                self.t_end = self.clock()
                self._send_text(_["text"].strip())
            elif kind in ("wake_on", "wake_off"):
                self.wake_enabled = kind == "wake_on" and self.wake is not None
                self.log.info("wake word " + ("on" if self.wake_enabled else "off"))

    def step(self, frame: np.ndarray) -> None:
        if self.state == "idle":
            self._step_idle(frame)
            return
        # listening; stop listening while Veda starts talking (unless the user is mid-sentence)
        if self.player.busy() and not self.ep.started:
            self.state = "idle"
            return
        self.captured.append(frame)
        if self.live is not None and self.ep.started and (self.box_open or self.live_in_bubble):
            self._live_count += 1
            if self._live_count % self.live_every == 0:
                self.live.submit(self.utterance, np.concatenate(self.captured))
        self.ui.set_level(float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)) * 8))
        ev = self.ep.feed(self.vad_prob(frame))
        if self.ep.started:
            self.ui.set_state("waiting" if self.ep.waiting else "listening")
        if ev == "timeout":
            self._on_no_speech()
        elif ev == "end":
            self.state = "idle"
            if self.box_open and self.box_edited:
                return                                    # the user is editing: wait for Enter
            self.t_end = self.clock()
            if not self.awake:
                self.beep("end")
            self.finish_utterance(np.concatenate(self.captured) if self.captured else np.zeros(0, np.float32))

    def _step_idle(self, frame: np.ndarray) -> None:
        if self.player.busy():
            if self._wake_heard(frame, speaking=True):           # "Hey Veda" while Veda talks
                self.barge.reset()
                meta = self.cut_speech()
                if not meta.get("listen_after"):
                    self.send("cmd.cancel", {"turn_id": meta.get("turn_id", "")})
                self._on_wake()
            elif self.barge.feed(self.vad_prob(frame)):
                self.barge.reset()
                meta = self.cut_speech()
                if not meta.get("listen_after"):
                    self.send("cmd.cancel", {"turn_id": meta.get("turn_id", "")})
                self.log.info("barge-in", extra={"data": {"turn": meta.get("turn_id", "")}})
                self.start_listening(with_preroll=True, answering=bool(meta.get("listen_after")))
            return
        self.barge.reset()
        if self.box_open:
            if not self.box_edited and self.clock() - self.playback_ended_at >= RESUME_AFTER_PLAYBACK_S:
                self.start_listening(with_preroll=False, quiet=True)
            return
        if self.awake:
            if self._awake_expired():
                self.go_to_sleep()
            elif self.clock() - self.playback_ended_at >= RESUME_AFTER_PLAYBACK_S:
                self.start_listening(with_preroll=False, quiet=True)
            return
        if self._wake_heard(frame, speaking=False):
            self._on_wake()

    def _on_no_speech(self) -> None:
        if self.box_open or (self.awake and not self._awake_expired()):
            self.start_listening(with_preroll=False, quiet=True)   # keep listening, silently
            return
        if self.awake:
            self.go_to_sleep()
            return
        self.state = "idle"
        self.woke = False
        self.answering = False
        self.beep("cancel")
        self.ui.set_state("ready")
        self.log.info("no speech heard")

    def finish_utterance(self, audio: np.ndarray) -> None:
        result = self.transcribe_cached(audio)
        self._cache = None
        raw, no_speech = (result if isinstance(result, tuple) else (result, 0.0))
        text = strip_wake(raw or "")
        ms = round((self.clock() - self.t_end) * 1000)
        if not text and self.woke and not self.wake_retry_used:
            # Only "Hey Veda" was heard (or its tail): wait once more for the command itself.
            self.wake_retry_used = True
            self.start_listening(with_preroll=False, no_speech_s=self.wake_cfg.command_wait_s, woke=True)
            return
        woke, answering = self.woke, self.answering
        self.woke = self.answering = False
        if self.awake and not self.box_open and text and is_sleep_phrase(text, self.conv.sleep_phrases):
            self.go_to_sleep(say="Okay, going to sleep.")
            return
        if self.awake and not (woke or answering or self.box_open) and not worth_sending(text, no_speech, self.conv.min_words,
                                                                         self.conv.no_speech_max):
            self.log.info("ignored", extra={"data": {"text": text[:80], "no_speech": round(no_speech, 2)}})
            return
        if not text:
            self.log.info("empty transcript", extra={"data": {"ms": ms}})
            self.ui.set_state(self._rest_state())
            return
        self.log.info("latency", extra={"data": {"stage": "transcript", "ms": ms, "text": text[:200]}})
        self._send_text(text)

    def _send_text(self, text: str) -> None:
        if not text:
            return
        if self.awake:
            self._extend_awake()
        self.turn_id = uuid.uuid4().hex[:8]
        if self.box_open:
            self.ui.box_final(text)
        self.ui.set_caption(f"\u201c{text}\u201d")
        self.ui.set_state("thinking")
        self.send("cmd.user_text", {"text": text, "turn_id": self.turn_id, "source": "voice",
                                    "awake": self.awake and not self.box_open})
