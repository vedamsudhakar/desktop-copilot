"""Step 4.2: speech detection. Endpointer is pure logic (unit-tested); SileroVad wraps the model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal

import numpy as np

Event = Literal["start", "end", "timeout", None]


@dataclass
class Endpointer:
    """Turns per-frame speech probabilities into start/end of an utterance.

    Without `ask`: the turn ends after `end_silence_ms` of silence. With `ask` (Step 8.3): after `min_silence_ms`
    of silence it asks "finished?" (a probability) and again every `ask_every_ms`; it ends when the answer reaches
    `complete_threshold`, or after `max_pause_ms` of silence whatever the answer.
    """
    frame_ms: int = 32
    threshold: float = 0.5
    start_frames: int = 3            # ~100 ms of speech to count as started
    end_silence_ms: int = 600
    max_utterance_s: float = 15.0
    no_speech_timeout_s: float = 6.0
    ask: Callable[[], float] | None = None
    min_silence_ms: int = 300
    ask_every_ms: int = 300
    complete_threshold: float = 0.5
    max_pause_ms: int = 5000

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.started = False
        self._voiced = 0
        self._silent = 0
        self._frames = 0
        self._next_ask_ms = self.min_silence_ms
        self.last_prob: float | None = None

    @property
    def waiting(self) -> bool:
        """Paused mid-turn: the model said "not finished yet" and we are giving the user time."""
        return self.started and self.ask is not None and self._silent * self.frame_ms >= self.min_silence_ms

    def feed(self, prob: float) -> Event:
        self._frames += 1
        elapsed_s = self._frames * self.frame_ms / 1000
        speech = prob >= self.threshold
        if not self.started:
            self._voiced = self._voiced + 1 if speech else 0
            if self._voiced >= self.start_frames:
                self.started = True
                self._silent = 0
                return "start"
            if elapsed_s >= self.no_speech_timeout_s:
                return "timeout"
            return None
        if speech:
            self._silent = 0
            self._next_ask_ms = self.min_silence_ms
        else:
            self._silent += 1
        silent_ms = self._silent * self.frame_ms
        if elapsed_s >= self.max_utterance_s:
            return "end"
        if self.ask is None:
            return "end" if silent_ms >= self.end_silence_ms else None
        if silent_ms >= self.max_pause_ms:
            return "end"
        if silent_ms >= self._next_ask_ms:
            self._next_ask_ms += self.ask_every_ms
            self.last_prob = self.ask()
            if self.last_prob >= self.complete_threshold:
                return "end"
        return None


@dataclass
class BargeIn:
    """True once speech has lasted `min_ms` while the copilot is talking."""
    frame_ms: int = 32
    min_ms: int = 300
    threshold: float = 0.7           # stricter than normal: speakers can leak into the mic

    def __post_init__(self) -> None:
        self.run = 0

    def feed(self, prob: float) -> bool:
        self.run = self.run + 1 if prob >= self.threshold else 0
        return self.run * self.frame_ms >= self.min_ms

    def reset(self) -> None:
        self.run = 0


class SileroVad:
    """512-sample frames at 16 kHz (32 ms) -> speech probability."""

    def __init__(self, sample_rate: int = 16000) -> None:
        import torch
        from silero_vad import load_silero_vad

        torch.set_num_threads(1)
        self.torch = torch
        self.model = load_silero_vad()
        self.sr = sample_rate

    def prob(self, frame: np.ndarray) -> float:
        with self.torch.no_grad():
            return float(self.model(self.torch.from_numpy(frame.astype(np.float32)), self.sr).item())

    def reset(self) -> None:
        self.model.reset_states()
