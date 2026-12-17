"""Step 4.6: latency report from the logs of a voice session.

Speak about 20 commands, then run: python -m tests.bench.latency
Reports medians for: end of speech -> transcript, end of speech -> first audio queued, and the brain's
time to first text (from logs/agent.jsonl).
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

from copilot.config import ROOT


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def report(logs: Path) -> dict[str, float | None]:
    voice = [r["data"] for r in load(logs / "voice.jsonl") if r.get("msg") == "latency"]
    agent = [r["data"] for r in load(logs / "agent.jsonl") if r.get("msg") == "first text"]

    def med(xs: list[float]) -> float | None:
        return statistics.median(xs) if xs else None

    return {
        "transcript_ms": med([d["ms"] for d in voice if d.get("stage") == "transcript"]),
        "first_audio_ms": med([d["ms"] for d in voice if d.get("stage") == "first_audio"]),
        "brain_first_text_ms": med([d["ms"] for d in agent]),
        "samples": len([d for d in voice if d.get("stage") == "first_audio"]),
    }


def main() -> None:
    r = report(ROOT / "logs")
    for k, v in r.items():
        print(f"{k:<22} {v if v is not None else 'no data'}")
    fa = r["first_audio_ms"]
    if fa is not None:
        print("\nTarget: first audio within 1500 ms of your last word ->", "PASS" if fa <= 1500 else "MISS")
        if (r["brain_first_text_ms"] or 0) > 800:
            print("The brain itself is slow (> 800 ms to first text): try [agent] brain = \"api\" (Step 6.4).")


if __name__ == "__main__":
    main()
