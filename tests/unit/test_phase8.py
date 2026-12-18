"""Phase 8: smart end of turn, conversation mode, questions that wait, short replies, bubble logic."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from copilot.agent.brain import SpeechLimiter, choose_model, wants_detail
from copilot.agent.runtime import Runtime
from copilot.agent.safety import SafetyPolicy
from copilot.config import settings
from copilot.voice.bubble import STATES, load_position, save_position, start_position, style_at
from copilot.voice.conversation import is_sleep_phrase, worth_sending
from copilot.voice.loop import VoiceLoop
from copilot.voice.turn import last_window, words_complete_prob
from copilot.voice.vad import Endpointer
from tests.unit.test_voice import FakeMic, FakePlayer

C = settings.conversation


# ---- 8.3 smart end of turn ----
def ep_with(answers):
    it = iter(answers)
    return Endpointer(frame_ms=32, ask=lambda: next(it, 0.0), min_silence_ms=300, ask_every_ms=300,
                      complete_threshold=0.5, max_pause_ms=5000, max_utterance_s=60)


def run(ep, speech_frames, silence_frames):
    evs = [ep.feed(0.9) for _ in range(speech_frames)] + [ep.feed(0.0) for _ in range(silence_frames)]
    return evs.index("end") - speech_frames if "end" in evs else None


def test_complete_ends_after_first_short_pause():
    assert run(ep_with([0.9]), 10, 50) == 9            # 300 ms / 32 ms -> 10th silent frame


def test_incomplete_then_complete_waits():
    ep = ep_with([0.1, 0.2, 0.8])
    at = run(ep, 10, 100)
    assert at == 9 + 10 + 9                            # asked at ~300, ~600, ~900 ms (frames rounded up)


def test_never_complete_ends_at_safety_limit():
    assert run(ep_with([]), 10, 200) == 156            # 5000 ms / 32 ms


def test_waiting_flag_and_speech_resets_ask():
    ep = ep_with([0.1, 0.9])
    for _ in range(10):
        ep.feed(0.9)
    for _ in range(12):
        ep.feed(0.0)
    assert ep.waiting
    for _ in range(5):
        ep.feed(0.9)                                   # user goes on talking
    assert not ep.waiting


def test_word_fallback_and_window():
    assert words_complete_prob("open notepad and") < 0.5
    assert words_complete_prob("open notepad and write hello") > 0.5
    assert words_complete_prob("um,") < 0.5
    w = last_window(np.ones(16000 * 10, np.float32))
    assert len(w) == 16000 * 8
    short = last_window(np.ones(16000, np.float32))
    assert len(short) == 16000 * 8 and short[0] == 1 and short[-1] == 0


# ---- 8.10 / 8.11 conversation helpers ----
def test_sleep_phrases():
    p = C.sleep_phrases
    assert is_sleep_phrase("Go to sleep.", p)
    assert is_sleep_phrase("that's all", p)
    assert is_sleep_phrase("Bye, Veda!", p)
    assert not is_sleep_phrase("open the sleep settings in windows", p)
    assert not is_sleep_phrase("go to sleep mode settings", p)


def test_worth_sending():
    assert worth_sending("open paint", 0.1, 2, 0.6)
    assert worth_sending("yes", 0.1, 2, 0.6)
    assert not worth_sending("hmm", 0.1, 2, 0.6)
    assert not worth_sending("open paint", 0.9, 2, 0.6)


# ---- 8.9 conversation mode in the voice loop ----
class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make_loop(transcripts, conv=C, probs=None):
    sent = []
    tx = iter(transcripts)
    pr = iter(probs) if probs is not None else None
    clock = Clock()

    def vad(frame):
        return next(pr, 0.0) if pr is not None else float(frame[0] > 0)

    loop = VoiceLoop(mic=FakeMic(), vad_prob=vad, vad_reset=lambda: None,
                     transcribe=lambda a: next(tx, ("", 1.0)), synth=lambda t: np.zeros(10, np.float32),
                     player=FakePlayer(), send=lambda t, d: sent.append((t, d)), cfg=settings.voice,
                     log=SimpleNamespace(info=lambda *a, **k: None), conv_cfg=conv, clock=clock)
    return loop, sent, clock


SPEECH = np.ones(512, np.float32)
QUIET = np.zeros(512, np.float32)


def say(loop, clock, speech=10, silence=40):
    for f in [SPEECH] * speech + [QUIET] * silence:
        clock.t += 0.032
        loop.step(f)


def test_hotkey_wakes_and_listens_again_after_reply():
    loop, sent, clock = make_loop([("open paint", 0.1), ("now draw a circle", 0.1)])
    loop.hotkey()
    loop.handle_events()
    assert loop.awake and loop.state == "listening"
    say(loop, clock)
    assert sent[-1][1]["text"] == "open paint" and sent[-1][1]["awake"] is True
    clock.t += 1
    loop.step(QUIET)                                  # idle -> listens again by itself, no wake word
    assert loop.state == "listening"
    say(loop, clock)
    assert sent[-1][1]["text"] == "now draw a circle"


def test_pauses_while_veda_talks_then_resumes():
    loop, sent, clock = make_loop([("open paint", 0.1)])
    loop.hotkey()
    loop.handle_events()
    say(loop, clock)
    loop.step(QUIET)
    assert loop.state == "listening"
    loop.player.play(np.zeros(10), {"turn_id": "t1", "final": True})
    loop.step(QUIET)
    assert loop.state == "idle"                       # not listening to its own voice
    loop.player.clips.clear()
    loop._on_playback_idle()
    loop.step(QUIET)
    assert loop.state == "idle"                       # waits 300 ms after playback
    clock.t += 0.4
    loop.step(QUIET)
    assert loop.state == "listening"


def test_stays_awake_through_long_silence_by_default():
    loop, sent, clock = make_loop([])
    loop.hotkey()
    loop.handle_events()
    for _ in range(20):                               # 20 x 6 s no-speech timeouts = 2 minutes
        for _ in range(200):
            clock.t += 0.032
            loop.step(QUIET)
    assert loop.awake and loop.state == "listening" and not sent


def test_idle_timeout_when_set():
    conv = SimpleNamespace(**{**C.model_dump(), "idle_timeout_s": 30})
    loop, sent, clock = make_loop([], conv=conv)
    loop.hotkey()
    loop.handle_events()
    for _ in range(1200):                             # ~38 s
        clock.t += 0.032
        loop.step(QUIET)
    assert not loop.awake


def test_sleep_phrase_puts_it_to_sleep_locally():
    loop, sent, clock = make_loop([("go to sleep", 0.1)])
    loop.hotkey()
    loop.handle_events()
    say(loop, clock)
    assert not loop.awake and not [s for s in sent if s[0] == "cmd.user_text"]
    assert loop.to_synth.get_nowait()["text"] == "Okay, going to sleep."


def test_noise_ignored_while_awake():
    loop, sent, clock = make_loop([("open paint", 0.1), ("hmm", 0.2), ("blah blah", 0.95)])
    loop.hotkey()
    loop.handle_events()
    say(loop, clock)                                  # first command after waking is always sent
    for _ in range(2):
        clock.t += 1
        loop.step(QUIET)
        say(loop, clock)
    assert [s[1]["text"] for s in sent if s[0] == "cmd.user_text"] == ["open paint"]


def test_question_listens_for_answer_without_wake_word():
    loop, sent, clock = make_loop([("yes", 0.1)], conv=SimpleNamespace(**{**C.model_dump(), "enabled": False}))
    loop.player.current = {"listen_after": True, "turn_id": "t1"}
    loop._on_playback_idle()
    loop.handle_events()
    assert loop.state == "listening" and loop.ep.no_speech_timeout_s == C.answer_wait_s
    say(loop, clock)
    assert sent[-1][1]["text"] == "yes"


# ---- 8.5 / 8.6 short replies, 8.7 model choice ----
def test_speech_has_no_length_limit_but_honours_silent():
    s = SpeechLimiter()
    long_text = "word " * 500
    assert s.allow("Here is the text.") and s.allow(long_text) and s.allow("The end.")
    assert s.spoken == 4 + 500 + 2
    q = SpeechLimiter()
    assert not q.allow("(silent)") and q.silent and not q.allow("anything after")


def test_wants_detail_and_model_choice():
    assert wants_detail("tell me more about that error")
    assert wants_detail("Explain it")
    assert not wants_detail("open paint")
    assert choose_model("open paint", "haiku", "sonnet") == "haiku"
    assert choose_model("open paint and draw a frog", "haiku", "sonnet") == "sonnet"


# ---- questions stay open (runtime.confirm) ----
def test_confirm_reasks_once_then_accepts_late_yes():
    async def go():
        said = []

        async def say_(text, listen):
            said.append(text)

        rt = Runtime(None, SafetyPolicy([], []), say_, confirm_timeout_s=1.0, answer_wait_s=0.3)
        task = asyncio.create_task(rt.confirm("Should I send this?"))
        await asyncio.sleep(0.45)                     # no answer within answer_wait_s -> asked again
        assert said == ["Should I send this?", "Yes or no?"]
        rt.give_answer("yes")
        assert await task == "yes"
        task = asyncio.create_task(rt.confirm("Delete it?"))
        assert await task == "timeout"
        assert said[-1] == "Okay, I won't."

    asyncio.run(go())


# ---- 8.1 bubble logic ----
def test_bubble_styles():
    for state in STATES:
        st = style_at(state, 1.0, 0.5)
        assert st["main"].startswith("#") and 0 < st["core"] <= 1
    quiet = style_at("listening", 1.0, 0.0)["ring"]
    loud = style_at("listening", 1.0, 1.0)["ring"]
    assert loud > quiet
    assert style_at("thinking", 0.5, 0)["arc_start"] is not None
    assert style_at("nonsense", 0, 0)["label"] == "Veda"


def test_bubble_position(tmp_path: Path):
    assert start_position("bottom-right", 1920, 1080, 300, 100) == (1920 - 300 - 24, 1080 - 100 - 24 - 48)
    assert start_position("top-left", 1920, 1080, 300, 100) == (24, 24)
    f = tmp_path / "b.json"
    assert load_position(f) is None
    save_position(f, 10, 20)
    assert load_position(f) == (10, 20)
