"""Step 8.3: has the user finished speaking? Smart Turn v3 listens to how you speak, not just to silence.

Model: https://huggingface.co/pipecat-ai/smart-turn-v3 (open source, ~8 MB ONNX, ~12-60 ms on CPU, 23 languages
including Hindi; not Telugu). Input: the last 8 s of 16 kHz audio as Whisper log-mel features. Output: probability
that the turn is complete.
"""
from __future__ import annotations

import re
import urllib.request
from pathlib import Path
from typing import Any, Protocol

import numpy as np

SR = 16000
WINDOW_S = 8
MODEL_URL = "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/{name}"

# A pause right after one of these words usually means "I'm not done" (fallback when the model can't load).
UNFINISHED_ENDINGS = {"and", "or", "but", "so", "because", "the", "a", "an", "to", "of", "with", "for", "in", "on",
                      "at", "my", "your", "um", "uh", "er", "like", "then", "if", "that", "which", "is", "are"}


class TurnModel(Protocol):
    def complete_prob(self, audio: np.ndarray) -> float: ...


def last_window(audio: np.ndarray, seconds: int = WINDOW_S) -> np.ndarray:
    """Keep the last `seconds` of audio; pad at the end with zeros to exactly that length."""
    n = SR * seconds
    a = audio[-n:].astype(np.float32)
    return np.pad(a, (0, n - len(a))) if len(a) < n else a


def download(name: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    if not path.exists():
        tmp = path.with_suffix(".part")
        urllib.request.urlretrieve(MODEL_URL.format(name=name), tmp)  # noqa: S310  fixed https host
        tmp.replace(path)
    return path


class SmartTurn:
    def __init__(self, model_path: Path) -> None:
        import onnxruntime as ort
        from faster_whisper.feature_extractor import FeatureExtractor

        opts = ort.SessionOptions()
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        self.fe = FeatureExtractor(feature_size=80, sampling_rate=SR, chunk_length=WINDOW_S)

    def features(self, audio: np.ndarray) -> np.ndarray:
        a = last_window(audio)
        a = (a - a.mean()) / np.sqrt(a.var() + 1e-7)            # Whisper's do_normalize
        f = self.fe(a, padding=0)[:, : WINDOW_S * 100]           # 80 x 800
        return f[np.newaxis].astype(np.float32)

    def complete_prob(self, audio: np.ndarray) -> float:
        out = self.session.run(None, {self.input_name: self.features(audio)})
        return float(np.asarray(out[0]).reshape(-1)[0])


class WordHeuristic:
    """Fallback: transcribe what was said so far and look at the last word."""

    def __init__(self, transcribe: Any) -> None:
        self.transcribe = transcribe

    def complete_prob(self, audio: np.ndarray) -> float:
        return words_complete_prob(_text(self.transcribe(audio)))


def words_complete_prob(text: str) -> float:
    words = re.findall(r"[\w']+", text.casefold())
    if not words:
        return 0.0
    return 0.1 if words[-1] in UNFINISHED_ENDINGS or text.rstrip().endswith(",") else 0.9


def _text(result: Any) -> str:
    return result[0] if isinstance(result, tuple) else (result or "")


def make_turn_model(cfg: Any, root: Path, transcribe: Any, log: Any = None) -> TurnModel | None:
    """Smart Turn if configured and loadable; else the word fallback; None for plain silence."""
    if cfg.engine == "silence":
        return None
    try:
        model = SmartTurn(download(cfg.model_file, root / "data" / "turn"))
        model.complete_prob(np.zeros(SR, np.float32))           # warm up, and fail early if the file is wrong
        return model
    except Exception as e:  # noqa: BLE001
        if log:
            log.warning("Smart Turn unavailable; using the last-word check", extra={"data": {"error": str(e)}})
        return WordHeuristic(transcribe)
