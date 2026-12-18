"""Phase 7: wake word logic (chunking, gate, transcript cleanup, voice loop behaviour) with a fake detector."""
from types import SimpleNamespace

import numpy as np

from copilot.config import settings
from copilot.schemas import CTL_TYPES
from copilot.voice.loop import VoiceLoop
from copilot.voice.stt import strip_wake
from copilot.voice.wake import Chunker, WakeGate
from tests.unit.test_voice import FakeMic, FakePlayer


def test_chunker_makes_exact_int16_chunks():
    c = Chunker(1280)
    out = []
    for _ in range(5):                          # 5 x 512 = 2560 samples -> 2 chunks
        out += c.feed(np.full(512, 0.5, np.float32))
    assert len(out) == 2 and all(o.dtype == np.int16 and len(o) == 1280 for o in out)
    assert out[0][0] == int(0.5 * 32767)
    assert len(c.buf) == 0
    c.feed(np.full(100, 2.0, np.float32))     # clipped, kept for next time
    assert len(c.buf) == 100 and c.buf[0] == 32767


def test_gate_threshold_and_refractory():
    g = WakeGate(0.5, 0.7, 2.0)
    assert not g.hit(0.4, False, now=0)
    assert g.hit(0.6, False, now=0)
    assert not g.hit(0.9, False, now=1.0)       # refractory
    assert not g.hit(0.6, True, now=3.0)        # stricter while speaking
    assert g.hit(0.75, True, now=3.0)


def test_strip_wake():
    assert strip_wake("Hey Veda, open Paint.") == "open Paint."
    assert strip_wake("hey vida open notepad") == "open notepad"
    assert strip_wake("Hey Jarvis, what time is it?") == "what time is it?"
    assert strip_wake("Veda, stop") == "stop"
    assert strip_wake("Hey Veda.") == ""
    assert strip_wake("open the video folder") == "open the video folder"
    assert strip_wake("hey there, open paint") == "hey there, open paint"


def test_wake_control_messages_exist():
    assert {"ctl.wake_on", "ctl.wake_off"} <= CTL_TYPES


class FakeWake:
    """Scores from a list, one per 80 ms chunk."""
    name, chunk = "hey_veda", 1280

    def __init__(self, scores):
        self.scores = iter(scores)
        self.resets = 0

    def score(self, pcm):
        return next(self.scores, 0.0)

    def reset(self):
        self.resets += 1


def make(wake_scores, vad_probs, transcript="Hey Veda, open paint"):
    sent = []
    it = iter(vad_probs)
    loop = VoiceLoop(mic=FakeMic(), vad_prob=lambda f: next(it, 0.0), vad_reset=lambda: None,
                     transcribe=lambda a: transcript, synth=lambda t: np.zeros(10, np.float32),
                     player=FakePlayer(), send=lambda t, d: sent.append((t, d)), cfg=settings.voice,
                     log=SimpleNamespace(info=lambda *a, **k: None), wake=FakeWake(wake_scores),
                     wake_cfg=settings.wake)
    return loop, sent


def frames(n):
    return [np.zeros(512, np.float32) for _ in range(n)]


def test_wake_starts_listening_and_sends_clean_command():
    # 5 frames of 512 -> 2 chunks; the 2nd chunk scores 0.9
    loop, sent = make([0.1, 0.9], [0.9] * 10 + [0.0] * 40)
    for f in frames(5):
        loop.step(f)
    assert loop.state == "listening" and loop.woke
    assert loop.ep.no_speech_timeout_s == settings.wake.command_wait_s
    for f in frames(50):
        loop.step(f)
    assert sent[-1] == ("cmd.user_text", {"text": "open paint", "turn_id": sent[-1][1]["turn_id"], "source": "voice",
                                          "awake": False})
    assert not loop.woke


def test_only_wake_word_waits_for_command_once():
    loop, sent = make([0.9], [0.9] * 10 + [0.0] * 40 + [0.9] * 10 + [0.0] * 40, transcript="Hey Veda")
    for f in frames(3):
        loop.step(f)
    for f in frames(50):
        loop.step(f)
    assert loop.state == "listening" and not sent      # heard only "Hey Veda": listens again
    for f in frames(50):
        loop.step(f)
    assert loop.state == "idle" and not sent           # still nothing: gives up, sends nothing


def test_wake_while_speaking_interrupts():
    loop, sent = make([0.75], [0.0] * 10)
    loop.player.play(np.zeros(10), {"turn_id": "t9", "listen_after": False})
    for f in frames(3):
        loop.step(f)
    assert loop.player.stopped == 1 and ("cmd.cancel", {"turn_id": "t9"}) in sent and loop.state == "listening"


def test_low_score_while_speaking_does_not_interrupt():
    loop, sent = make([0.6, 0.6], [0.0] * 10)            # 0.6 < threshold_while_speaking 0.7
    loop.player.play(np.zeros(10), {"turn_id": "t9", "listen_after": False})
    for f in frames(5):
        loop.step(f)
    assert loop.player.stopped == 0 and loop.state == "idle"


def test_wake_off_from_tray():
    loop, _ = make([0.9, 0.9, 0.9], [])
    loop.set_wake(False)
    loop.handle_events()
    for f in frames(8):
        loop.step(f)
    assert loop.state == "idle"
    loop.set_wake(True)
    loop.handle_events()
    for f in frames(3):
        loop.step(f)
    assert loop.state == "listening"


def test_hotkey_still_works_without_detector():
    sent = []
    loop = VoiceLoop(mic=FakeMic(), vad_prob=lambda f: 0.0, vad_reset=lambda: None, transcribe=lambda a: "",
                     synth=lambda t: np.zeros(1), player=FakePlayer(), send=lambda t, d: sent.append(t),
                     cfg=settings.voice, log=SimpleNamespace(info=lambda *a, **k: None))
    loop.set_wake(True)
    loop.handle_events()
    assert not loop.wake_enabled
    loop.hotkey()
    loop.handle_events()
    assert loop.state == "listening" and not loop.woke
