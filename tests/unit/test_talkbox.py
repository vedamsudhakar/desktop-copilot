"""Talk box (Alt+V): model logic, voice-loop behaviour with a recording UI, live captioner."""
import threading
import time
from types import SimpleNamespace

import numpy as np

from copilot.config import settings
from copilot.voice.live import LiveCaptioner
from copilot.voice.loop import VoiceLoop
from copilot.voice.talkbox import BoxModel
from tests.unit.test_phase8 import QUIET, SPEECH, Clock
from tests.unit.test_voice import FakeMic, FakePlayer


def test_box_model_live_never_overwrites_edits():
    m = BoxModel()
    assert m.live("open note")
    assert m.live("open notepad and")
    m.user_edit("open notepad and write hi")
    assert not m.live("open notepad and right high")
    assert m.you == "open notepad and write hi" and m.edited
    m.add_reply("Done.")
    m.final("open notepad and write hi")
    assert not m.edited and m.reply == []


class RecUI:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a: self.calls.append((name, *a))


def make(transcripts):
    sent, ui, clock = [], RecUI(), Clock()
    tx = iter(transcripts)
    loop = VoiceLoop(mic=FakeMic(), vad_prob=lambda f: float(f[0] > 0), vad_reset=lambda: None,
                     transcribe=lambda a: next(tx, ("", 1.0)), synth=lambda t: np.zeros(10, np.float32),
                     player=FakePlayer(), send=lambda t, d: sent.append((t, d)), cfg=settings.voice,
                     log=SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None),
                     conv_cfg=settings.conversation, ui=ui, clock=clock)
    loop.ep.ask = lambda: 0.9            # a turn model that would end on a short pause outside the box
    return loop, sent, ui, clock


def feed(loop, clock, frames):
    for f in frames:
        clock.t += 0.032
        loop.step(f)


def test_box_waits_for_five_second_pause_not_short_pause():
    loop, sent, ui, clock = make([("open notepad and write hello", 0.1)])
    loop.box_toggle()
    loop.handle_events()
    assert loop.box_open and ("box_open",) in ui.calls and loop.state == "listening"
    feed(loop, clock, [SPEECH] * 10 + [QUIET] * 40)       # 1.3 s pause: outside the box this would end
    assert loop.state == "listening" and not sent
    feed(loop, clock, [QUIET] * 120)                      # past 5 s of silence
    assert sent[-1][1]["text"] == "open notepad and write hello" and sent[-1][1]["awake"] is False
    assert ("box_final", "open notepad and write hello") in ui.calls


def test_enter_sends_edited_text_and_pause_does_not():
    loop, sent, ui, clock = make([("open note pad", 0.1)])
    loop.box_toggle()
    loop.handle_events()
    feed(loop, clock, [SPEECH] * 10)
    loop.box_edit()
    loop.handle_events()
    feed(loop, clock, [QUIET] * 200)                      # long pause: edited, so nothing is sent
    assert not sent
    loop.box_submit("open Notepad")
    loop.handle_events()
    assert sent[-1][1]["text"] == "open Notepad"


def test_reply_shown_in_box_and_listens_again():
    loop, sent, ui, clock = make([("what time is it", 0.1)])
    loop.box_toggle()
    loop.handle_events()
    feed(loop, clock, [SPEECH] * 10 + [QUIET] * 170)
    loop._play({"text": "It's ten thirty.", "turn_id": loop.turn_id, "final": True})
    assert ("box_reply", "It's ten thirty.") in ui.calls
    loop.player.clips.clear()
    loop._on_playback_idle()
    clock.t += 0.5
    loop.step(QUIET)
    assert loop.state == "listening"                      # follow-up without Alt+V or a wake word


def test_close_restores_normal_turn_ending():
    loop, sent, ui, clock = make([])
    original = loop.ep.ask
    loop.box_toggle()
    loop.handle_events()
    assert loop.ep.ask is not original
    loop.box_close_request()
    loop.handle_events()
    assert not loop.box_open and loop.ep.ask is original and ("box_close",) in ui.calls


def test_live_text_goes_to_box_only_for_current_utterance():
    loop, sent, ui, clock = make([])
    loop.box_toggle()
    loop.handle_events()
    loop.on_live_text("open note", loop.utterance)
    loop.on_live_text("stale", loop.utterance - 1)
    assert ("box_live", "open note") in ui.calls and ("box_live", "stale") not in ui.calls


def test_live_captioner_keeps_only_newest_snapshot():
    got, gate = [], threading.Event()

    def slow(audio):
        gate.wait(1)
        return f"{len(audio)} samples"

    lc = LiveCaptioner("tiny.en", lambda t, u: got.append((t, u)), transcribe=slow).start()
    lc.submit(1, np.zeros(100))
    time.sleep(0.1)                                        # worker picks up #1 and blocks
    lc.submit(2, np.zeros(200))
    lc.submit(3, np.zeros(300))                            # replaces #2 while waiting
    gate.set()
    time.sleep(0.5)
    lc.stop()
    assert [u for _, u in got] == [1, 3]
