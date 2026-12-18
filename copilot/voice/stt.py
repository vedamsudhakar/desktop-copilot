"""Step 4.3: speech to text with faster-whisper. The model loads once at start."""
from __future__ import annotations

import numpy as np


class Stt:
    def __init__(self, model: str = "small.en", device: str = "cpu", compute_type: str = "int8") -> None:
        from faster_whisper import WhisperModel

        if device == "auto":
            device = "cuda" if _has_cuda() else "cpu"
            compute_type = "float16" if device == "cuda" else compute_type
        self.model = WhisperModel(model, device=device, compute_type=compute_type)
        self.language = "en" if model.endswith(".en") else None

    def transcribe(self, audio: np.ndarray) -> str:
        """audio: float32 mono 16 kHz. Returns the text, or "" for silence/noise."""
        return self.transcribe_detail(audio)[0]

    def transcribe_detail(self, audio: np.ndarray) -> tuple[str, float]:
        """(text, highest no-speech probability among the segments). Used by conversation mode (Step 8.11)."""
        if audio.size < 16000 * 0.3:
            return "", 1.0
        segments, _ = self.model.transcribe(audio.astype(np.float32), language=self.language, beam_size=1,
                                            vad_filter=False, condition_on_previous_text=False,
                                            without_timestamps=True)
        segs = list(segments)
        no_speech = max((s.no_speech_prob for s in segs), default=1.0)
        return clean(" ".join(s.text for s in segs)), float(no_speech)


HALLUCINATIONS = {"thank you.", "thanks for watching!", "thank you for watching.", "you", ".", "bye."}


def clean(text: str) -> str:
    """Whisper sometimes 'hears' these in silence; drop them."""
    t = " ".join(text.split()).strip()
    return "" if t.casefold() in HALLUCINATIONS else t


def _has_cuda() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


# Step 7.3: what Whisper may write for the wake phrase (and the stand-in model's phrase).
WAKE_PHRASES = ("hey veda", "hey vida", "hey vader", "hey veta", "hey weda", "hey vedha", "hey vadda", "a veda",
                "ok veda", "okay veda", "hi veda", "hey jarvis")
WAKE_TAILS = ("veda", "vida", "vedha", "jarvis")


def strip_wake(text: str) -> str:
    """Remove a leading wake phrase ("Hey Veda, open Paint" -> "open Paint"). Returns "" if nothing else was said."""
    from rapidfuzz import fuzz

    words = text.split()
    norm = [w.strip(",.!?;:").casefold() for w in words]
    for n in (3, 2):
        if len(norm) >= n:
            head = " ".join(norm[:n])
            if any(fuzz.ratio(head, p) >= 85 for p in WAKE_PHRASES):
                return clean(" ".join(words[n:]).lstrip(",.!?;: "))
    if norm and any(fuzz.ratio(norm[0], t) >= 85 for t in WAKE_TAILS):
        return clean(" ".join(words[1:]).lstrip(",.!?;: "))
    return text
