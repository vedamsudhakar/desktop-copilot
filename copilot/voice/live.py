"""Live transcript while you talk: a small, fast Whisper model re-reads what you have said so far about
every 0.7 s, so the talk box (and the bubble caption) grow as you speak. Display only: the command itself
still comes from the main model after you finish. Runs on its own thread, so it never delays listening.
"""
from __future__ import annotations

import queue
import threading
from typing import Any, Callable

import numpy as np


class LiveCaptioner:
    def __init__(self, model: str, on_text: Callable[[str, int], None], log: Any = None,
                 transcribe: Callable[[np.ndarray], str] | None = None) -> None:
        self.model_name, self.on_text, self.log = model, on_text, log
        self._transcribe = transcribe          # injected in tests; else faster-whisper, loaded on first use
        self.q: queue.Queue[tuple[int, np.ndarray]] = queue.Queue(maxsize=1)
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, name="live-stt", daemon=True)

    def start(self) -> "LiveCaptioner":
        self._t.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def submit(self, utterance: int, audio: np.ndarray) -> None:
        """Newest audio wins: an older snapshot still waiting is dropped."""
        try:
            self.q.get_nowait()
        except queue.Empty:
            pass
        try:
            self.q.put_nowait((utterance, audio))
        except queue.Full:
            pass

    def _load(self) -> Callable[[np.ndarray], str]:
        from faster_whisper import WhisperModel

        m = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=2)
        lang = "en" if self.model_name.endswith(".en") else None

        def run(audio: np.ndarray) -> str:
            segs, _ = m.transcribe(audio[-16000 * 30:].astype(np.float32), language=lang, beam_size=1,
                                   vad_filter=False, condition_on_previous_text=False, without_timestamps=True)
            return " ".join(s.text for s in segs).strip()

        return run

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                utt, audio = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                if self._transcribe is None:
                    self._transcribe = self._load()
                text = self._transcribe(audio)
            except Exception as e:  # noqa: BLE001  live text is a nicety; never break listening
                if self.log:
                    self.log.warning("live transcript failed", extra={"data": {"error": str(e)}})
                continue
            if text:
                self.on_text(text, utt)
