"""Step 7.5: measure the wake word on your PC. Stop the copilot first (it holds the mic).

    python tools/wake_test.py --record 20     # say "Hey Veda" 20 times when asked; reports how many were caught
    python tools/wake_test.py --idle 60       # listen 60 minutes to normal work / a video; counts false wake-ups

Clips from --record are saved in data/wake/tests/ so you can re-test after changing the threshold:
    python tools/wake_test.py --replay
"""
from __future__ import annotations

import argparse
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from copilot.config import ROOT, settings  # noqa: E402
from copilot.voice.wake import Chunker, make_detector  # noqa: E402

SR = 16000
CLIPS = ROOT / "data" / "wake" / "tests"


def best_score(det, audio: np.ndarray) -> float:
    det.reset()
    ch = Chunker(det.chunk)
    scores = [det.score(c) for c in ch.feed(audio.astype(np.float32))]
    return max(scores) if scores else 0.0


def save(path: Path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def load(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32767


def record(det, n: int, thr: float) -> None:
    import sounddevice as sd

    hits = 0
    for i in range(1, n + 1):
        input(f"[{i}/{n}] Press Enter, then say \"Hey Veda\"... ")
        audio = sd.rec(int(2.5 * SR), samplerate=SR, channels=1, dtype="float32")
        sd.wait()
        audio = audio[:, 0]
        save(CLIPS / f"clip_{int(time.time())}_{i:02d}.wav", audio)
        s = best_score(det, audio)
        hits += s >= thr
        print(f"   score {s:.2f} -> {'caught' if s >= thr else 'MISSED'}")
    print(f"\nCaught {hits} of {n} at threshold {thr}. Target: at least {int(n * 0.9)}.")


def replay(det, thr: float) -> None:
    files = sorted(CLIPS.glob("*.wav"))
    if not files:
        sys.exit(f"No clips in {CLIPS}; run --record first.")
    scores = [best_score(det, load(f)) for f in files]
    print("scores:", " ".join(f"{s:.2f}" for s in scores))
    for t in (0.3, 0.4, 0.5, 0.6, 0.7):
        print(f"threshold {t:.1f}: caught {sum(s >= t for s in scores)} of {len(scores)}")


def idle(det, minutes: float, thr: float) -> None:
    import sounddevice as sd

    det.reset()
    ch = Chunker(det.chunk)
    false_wakes: list[str] = []
    last = -10.0
    end = time.monotonic() + minutes * 60
    print(f"Listening for {minutes:g} min. Don't say the wake word. Ctrl+C stops early.")
    with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=512) as stream:
        try:
            while time.monotonic() < end:
                frame, _ = stream.read(512)
                for c in ch.feed(frame[:, 0]):
                    s = det.score(c)
                    if s >= thr and time.monotonic() - last > settings.wake.refractory_s:
                        last = time.monotonic()
                        false_wakes.append(time.strftime("%H:%M:%S"))
                        print(f"   false wake at {false_wakes[-1]} (score {s:.2f})")
        except KeyboardInterrupt:
            minutes = (minutes * 60 - (end - time.monotonic())) / 60
    rate = len(false_wakes) / max(minutes / 60, 1e-9)
    print(f"\n{len(false_wakes)} false wake-ups in {minutes:.0f} min ({rate:.1f} per hour). Target: at most 1 per hour.")


def main() -> None:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--record", type=int, metavar="N")
    g.add_argument("--idle", type=float, metavar="MINUTES")
    g.add_argument("--replay", action="store_true")
    ap.add_argument("--threshold", type=float, default=settings.wake.threshold)
    args = ap.parse_args()
    det = make_detector(settings.wake, ROOT)
    if det is None:
        sys.exit('No wake detector: check [wake] in config.toml (engine must not be "off").')
    print(f"Model: {det.name}")
    if args.record:
        record(det, args.record, args.threshold)
    elif args.replay:
        replay(det, args.threshold)
    else:
        idle(det, args.idle, args.threshold)


if __name__ == "__main__":
    main()
