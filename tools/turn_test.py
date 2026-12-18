"""Step 8.4: check that Veda doesn't cut you off. Stop the copilot first (it holds the mic).

    python tools/turn_test.py --record 20

For each round, press Enter and say a natural command with a thinking pause in it, e.g.
"open notepad ... and write hello". Press Enter again the moment you have really finished.
It reports how many were cut off early (the model said "finished" before you pressed Enter) and how long it
waited after you finished.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from copilot.config import ROOT, settings  # noqa: E402
from copilot.voice.turn import make_turn_model  # noqa: E402
from copilot.voice.vad import Endpointer, SileroVad  # noqa: E402

SR, FRAME = 16000, 512


def one_round(i: int, n: int, vad: SileroVad, model) -> tuple[bool, float]:
    import sounddevice as sd

    input(f"[{i}/{n}] Press Enter, say your command (with a pause), then press Enter when you've finished... ")
    captured: list[np.ndarray] = []
    done_at: list[float] = []
    threading.Thread(target=lambda: (input(), done_at.append(time.monotonic())), daemon=True).start()
    T = settings.turn
    ep = Endpointer(frame_ms=32, max_utterance_s=settings.voice.max_utterance_s, no_speech_timeout_s=10,
                    ask=lambda: model.complete_prob(np.concatenate(captured)) if model else 1.0,
                    min_silence_ms=T.min_silence_ms, complete_threshold=T.complete_threshold,
                    max_pause_ms=T.max_pause_ms, end_silence_ms=settings.voice.end_silence_ms)
    vad.reset()
    ended_at = None
    with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=FRAME) as stream:
        while ended_at is None:
            frame, _ = stream.read(FRAME)
            captured.append(frame[:, 0].copy())
            ev = ep.feed(vad.prob(frame[:, 0]))
            if ev in ("end", "timeout"):
                ended_at = time.monotonic()
    time.sleep(0.2)
    if not done_at:
        print("   cut off early (Veda would have answered before you finished)")
        input("   press Enter to continue... ")
        return True, 0.0
    wait = max(0.0, ended_at - done_at[0])
    print(f"   ok, Veda would answer {wait * 1000:.0f} ms after you finished")
    return False, wait


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", type=int, default=20, metavar="N")
    args = ap.parse_args()
    vad = SileroVad(SR)
    model = make_turn_model(settings.turn, ROOT, transcribe=lambda a: "")
    print(f"Turn model: {type(model).__name__ if model else 'silence only'}")
    results = [one_round(i, args.record, vad, model) for i in range(1, args.record + 1)]
    cut = sum(c for c, _ in results)
    waits = [w for c, w in results if not c]
    avg = sum(waits) / len(waits) * 1000 if waits else 0
    print(f"\nCut off early: {cut} of {args.record} (target: at most 1). "
          f"Average wait after you finished: {avg:.0f} ms (target: under 700 ms).")
    print("Too many cut-offs: raise [turn] complete_threshold (e.g. 0.6). Waits too long: lower it or min_silence_ms.")


if __name__ == "__main__":
    main()
