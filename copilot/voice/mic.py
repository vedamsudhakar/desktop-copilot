"""Step 4.1: microphone frames (16 kHz mono float32) with a pre-roll so the first word is never cut."""
from __future__ import annotations

import queue
from collections import deque

import numpy as np


class Mic:
    def __init__(self, sample_rate: int = 16000, frame_ms: int = 32, preroll_s: float = 0.5) -> None:
        self.sr = sample_rate
        self.frame = int(sample_rate * frame_ms / 1000)       # 512 samples at 16 kHz
        self.frames: queue.Queue[np.ndarray] = queue.Queue(maxsize=2000)
        self.preroll: deque[np.ndarray] = deque(maxlen=max(1, int(preroll_s * 1000 / frame_ms)))
        self.stream = None
        self.overflows = 0

    def _callback(self, indata: np.ndarray, frames: int, t: object, status: object) -> None:
        if status:
            self.overflows += 1
        f = indata[:, 0].copy()
        self.preroll.append(f)
        try:
            self.frames.put_nowait(f)
        except queue.Full:
            pass

    def start(self) -> "Mic":
        import sounddevice as sd

        self.stream = sd.InputStream(samplerate=self.sr, channels=1, dtype="float32", blocksize=self.frame,
                                     callback=self._callback)
        self.stream.start()
        return self

    def read(self, timeout: float = 0.5) -> np.ndarray | None:
        try:
            return self.frames.get(timeout=timeout)
        except queue.Empty:
            return None

    def take_preroll(self) -> list[np.ndarray]:
        """Frames from just before now (and drop queued frames already covered by them)."""
        pre = list(self.preroll)
        while not self.frames.empty():
            try:
                self.frames.get_nowait()
            except queue.Empty:
                break
        return pre

    def stop(self) -> None:
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None


def tone(freq: float = 880, ms: int = 90, sr: int = 22050, volume: float = 0.2) -> np.ndarray:
    t = np.arange(int(sr * ms / 1000)) / sr
    fade = np.minimum(1, np.minimum(t, t[::-1]) * 200)
    return (np.sin(2 * np.pi * freq * t) * fade * volume).astype(np.float32)
