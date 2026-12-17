"""Step 7.1: "Hey Veda" wake-word detection. Runs only on this PC; audio before the wake word is never kept.

Chunker and WakeGate are pure logic (unit-tested). Detectors wrap openWakeWord (default) or Picovoice Porcupine.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Protocol

import numpy as np


class Detector(Protocol):
    name: str
    chunk: int                                 # samples per call to score() at 16 kHz

    def score(self, pcm16: np.ndarray) -> float: ...
    def reset(self) -> None: ...


class Chunker:
    """Turns float32 mic frames of any size into int16 chunks of exactly `size` samples."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.buf = np.zeros(0, np.int16)

    def feed(self, frame: np.ndarray) -> list[np.ndarray]:
        pcm = np.clip(frame, -1.0, 1.0)
        pcm = (pcm * 32767).astype(np.int16) if frame.dtype != np.int16 else frame
        self.buf = np.concatenate([self.buf, pcm])
        out = []
        while len(self.buf) >= self.size:
            out.append(self.buf[: self.size])
            self.buf = self.buf[self.size:]
        return out

    def reset(self) -> None:
        self.buf = np.zeros(0, np.int16)


class WakeGate:
    """Decides when a score counts as a wake-up: threshold (stricter while Veda talks) and a refractory period."""

    def __init__(self, threshold: float, threshold_while_speaking: float, refractory_s: float) -> None:
        self.threshold, self.threshold_speaking, self.refractory_s = threshold, threshold_while_speaking, refractory_s
        self.last_hit = -1e9

    def hit(self, score: float, speaking: bool, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if now - self.last_hit < self.refractory_s:
            return False
        if score >= (self.threshold_speaking if speaking else self.threshold):
            self.last_hit = now
            return True
        return False


class OpenWakeWordDetector:
    chunk = 1280  # 80 ms

    def __init__(self, model_path: Path, fallback: str, vad_threshold: float, log: Any = None) -> None:
        import openwakeword.utils
        from openwakeword.model import Model

        if model_path.exists():
            models = [str(model_path)]
        else:
            if log:
                log.warning("wake model not found; using the stand-in", extra={"data": {
                    "missing": str(model_path), "stand_in": fallback}})
            openwakeword.utils.download_models([fallback])  # one-off, ~4 MB from GitHub
            models = [fallback]
        # Windows only has onnxruntime; openWakeWord defaults to tflite, so say onnx explicitly.
        self.model = Model(wakeword_models=models, inference_framework="onnx", vad_threshold=vad_threshold)
        self.name = next(iter(self.model.models))

    def score(self, pcm16: np.ndarray) -> float:
        scores = self.model.predict(pcm16)
        return float(max(scores.values())) if scores else 0.0

    def reset(self) -> None:
        self.model.reset()


class PorcupineDetector:
    def __init__(self, keyword_path: Path, access_key: str) -> None:
        import pvporcupine

        self.pp = pvporcupine.create(access_key=access_key, keyword_paths=[str(keyword_path)])
        self.chunk = int(self.pp.frame_length)  # 512
        self.name = keyword_path.stem

    def score(self, pcm16: np.ndarray) -> float:
        return 1.0 if self.pp.process(pcm16.tolist()) >= 0 else 0.0

    def reset(self) -> None:
        pass


def make_detector(cfg: Any, root: Path, log: Any = None) -> Detector | None:
    """Build the detector named in [wake] engine, or None when it is "off" or fails to load (hotkey still works)."""
    if cfg.engine == "off":
        return None
    try:
        if cfg.engine == "porcupine":
            key = os.environ.get("PICOVOICE_ACCESS_KEY", "")
            if not key:
                raise RuntimeError("set the PICOVOICE_ACCESS_KEY environment variable")
            return PorcupineDetector(root / cfg.porcupine_keyword_path, key)
        return OpenWakeWordDetector(root / cfg.model_path, cfg.fallback_model, cfg.vad_threshold, log)
    except Exception as e:  # noqa: BLE001
        if log:
            log.error("wake word disabled: could not load the detector", extra={"data": {"error": str(e)}})
        return None
