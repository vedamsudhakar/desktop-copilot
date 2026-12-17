"""Step 4.4: text to speech with Piper, played through a queue that can be cut off instantly (barge-in)."""
from __future__ import annotations

import queue
import threading
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np

VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{locale}/{name}/{quality}/{voice}{ext}"


def voice_paths(voice: str, folder: Path) -> tuple[Path, Path]:
    return folder / f"{voice}.onnx", folder / f"{voice}.onnx.json"


def download_voice(voice: str, folder: Path) -> Path:
    """Fetch a Piper voice (e.g. en_US-lessac-medium) into folder, once."""
    locale, name, quality = voice.split("-", 2)
    onnx, js = voice_paths(voice, folder)
    folder.mkdir(parents=True, exist_ok=True)
    for path, ext in ((onnx, ".onnx"), (js, ".onnx.json")):
        if not path.exists():
            url = VOICE_URL.format(lang=locale.split("_")[0], locale=locale, name=name, quality=quality,
                                   voice=voice, ext=ext)
            tmp = path.with_suffix(path.suffix + ".part")
            urllib.request.urlretrieve(url, tmp)  # noqa: S310  fixed https host
            tmp.replace(path)
    return onnx


class Tts:
    def __init__(self, voice: str, folder: Path) -> None:
        try:
            from piper_tts import PiperVoice  # piper-tts >= 1.9
        except ImportError:
            from piper import PiperVoice

        onnx = download_voice(voice, folder)
        self.voice = PiperVoice.load(str(onnx))
        self.sr = int(self.voice.config.sample_rate)

    def synth(self, text: str) -> np.ndarray:
        """float32 mono audio at self.sr. Works with old (synthesize_stream_raw) and new Piper APIs."""
        v = self.voice
        if hasattr(v, "synthesize_stream_raw"):
            raw = b"".join(v.synthesize_stream_raw(text))
            pcm = np.frombuffer(raw, dtype=np.int16)
        else:
            parts = [np.asarray(c.audio_int16_array) for c in v.synthesize(text)]
            pcm = np.concatenate(parts) if parts else np.zeros(0, np.int16)
        return pcm.astype(np.float32) / 32768.0


class Player:
    """Plays queued clips on its own thread in 50 ms blocks; stop() empties the queue and cuts the sound."""

    def __init__(self, sample_rate: int, on_idle: Callable[[], None] = lambda: None) -> None:
        self.sr = sample_rate
        self.clips: queue.Queue[tuple[np.ndarray, dict]] = queue.Queue()
        self._cut = threading.Event()
        self.playing = threading.Event()
        self.on_idle = on_idle
        self.current: dict = {}
        self._t = threading.Thread(target=self._run, name="player", daemon=True)

    def start(self) -> "Player":
        self._t.start()
        return self

    def play(self, audio: np.ndarray, meta: dict | None = None) -> None:
        self.clips.put((audio, meta or {}))

    def stop(self) -> None:
        self._cut.set()
        while not self.clips.empty():
            try:
                self.clips.get_nowait()
            except queue.Empty:
                break

    def busy(self) -> bool:
        return self.playing.is_set() or not self.clips.empty()

    def _run(self) -> None:
        import sounddevice as sd

        block = int(self.sr * 0.05)
        with sd.OutputStream(samplerate=self.sr, channels=1, dtype="float32") as out:
            while True:
                audio, meta = self.clips.get()
                self._cut.clear()
                self.current = meta
                self.playing.set()
                for i in range(0, len(audio), block):
                    if self._cut.is_set():
                        break
                    out.write(audio[i:i + block].reshape(-1, 1))
                self.playing.clear()
                if self.clips.empty():
                    self.on_idle()
