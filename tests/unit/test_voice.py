import json
import queue
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from copilot.config import settings
from copilot.voice.loop import VoiceLoop
from copilot.voice.stt import clean
from copilot.voice.tts import VOICE_URL
from copilot.voice.vad import BargeIn, Endpointer


def test_endpointer_start_end():
    ep = Endpointer(frame_ms=32, end_silence_ms=600)
    events = [ep.feed(p) for p in [0.1, 0.9, 0.9, 0.9] + [0.9] * 10 + [0.0] * 19]
    assert events.count("start") == 1 and events[-1] == "end" and events.count("end") == 1


def test_endpointer_timeout_and_max():
    ep = Endpointer(frame_ms=32, no_speech_timeout_s=1.0)
    assert "timeout" in [ep.feed(0.0) for _ in range(40)]
    ep = Endpointer(frame_ms=32, max_utterance_s=1.0)
    assert [ep.feed(0.9) for _ in range(40)].count("end") >= 1


def test_barge_in():
    b = BargeIn(frame_ms=32, min_ms=300)
    assert not any(b.feed(0.9) for _ in range(9))
    assert b.feed(0.9)
    b.reset()
    assert not b.feed(0.5)


def test_clean():
    assert clean(" Thank you. ") == ""
    assert clean("open   paint") == "open paint"


def test_voice_url():
    loc, name, q = "en_US-lessac-medium".split("-", 2)
    url = VOICE_URL.format(lang="en", locale=loc, name=name, quality=q, voice="en_US-lessac-medium", ext=".onnx")
    assert url.endswith("/en/en_US/lessac/medium/en_US-lessac-medium.onnx")


class FakeMic:
    def __init__(self):
        self.q = queue.Queue()

    def read(self, timeout=0.1):
        try:
            return self.q.get_nowait()
        except queue.Empty:
            return None

    def take_preroll(self):
        return [np.zeros(512, np.float32)]


class FakePlayer:
    def __init__(self):
        self.clips, self.current, self.stopped = [], {}, 0
        self.on_idle = lambda: None

    def play(self, audio, meta):
        self.clips.append(meta)
        self.current = meta

    def stop(self):
        self.stopped += 1
        self.clips.clear()

    def busy(self):
        return bool(self.clips)


def make_loop(probs):
    sent = []
    it = iter(probs)
    loop = VoiceLoop(mic=FakeMic(), vad_prob=lambda f: next(it, 0.0), vad_reset=lambda: None,
                     transcribe=lambda a: "open paint", synth=lambda t: np.zeros(10, np.float32),
                     player=FakePlayer(), send=lambda t, d: sent.append((t, d)), cfg=settings.voice,
                     log=SimpleNamespace(info=lambda *a, **k: None))
    return loop, sent


def test_hotkey_listen_transcribe_send():
    loop, sent = make_loop([0.9] * 10 + [0.0] * 25)
    loop.hotkey()
    loop.handle_events()
    assert loop.state == "listening"
    for _ in range(35):
        loop.step(np.zeros(512, np.float32))
    assert loop.state == "idle"
    assert sent[-1][0] == "cmd.user_text" and sent[-1][1]["text"] == "open paint" and sent[-1][1]["source"] == "voice"


def test_barge_in_cancels_turn():
    loop, sent = make_loop([0.95] * 20)
    loop.player.play(np.zeros(10), {"turn_id": "t1", "listen_after": False})
    for _ in range(10):
        loop.step(np.zeros(512, np.float32))
    assert loop.player.stopped == 1 and ("cmd.cancel", {"turn_id": "t1"}) in sent and loop.state == "listening"


def test_barge_in_on_question_does_not_cancel():
    loop, sent = make_loop([0.95] * 20)
    loop.player.play(np.zeros(10), {"turn_id": "t1", "listen_after": True})
    for _ in range(10):
        loop.step(np.zeros(512, np.float32))
    assert not [s for s in sent if s[0] == "cmd.cancel"] and loop.state == "listening"


def test_listen_after_question():
    loop, _ = make_loop([])
    loop.player.current = {"listen_after": True}
    loop._on_playback_idle()
    loop.handle_events()
    assert loop.state == "listening"


def test_latency_report(tmp_path: Path):
    from tests.bench.latency import report

    (tmp_path / "voice.jsonl").write_text("\n".join(json.dumps({"msg": "latency", "data": d}) for d in [
        {"stage": "transcript", "ms": 400}, {"stage": "first_audio", "ms": 1200}, {"stage": "first_audio", "ms": 1400}]))
    (tmp_path / "agent.jsonl").write_text(json.dumps({"msg": "first text", "data": {"ms": 600}}))
    r = report(tmp_path)
    assert r["first_audio_ms"] == 1300 and r["transcript_ms"] == 400 and r["brain_first_text_ms"] == 600
