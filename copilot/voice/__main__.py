"""Voice process (Phase 4). Run: python -m copilot.voice

Press the talk hotkey (default Ctrl+Alt+Space), speak, pause. Use headphones: echo cancelling is not built in.
"""
from __future__ import annotations

import threading

import zmq

from copilot import bus
from copilot.config import ROOT, settings
from copilot.log import get_logger
from copilot.voice.loop import VoiceLoop

log = get_logger("voice")
V = settings.voice


def main() -> None:
    from copilot.voice.hotkey import Hotkeys
    from copilot.voice.mic import Mic, tone
    from copilot.voice.stt import Stt
    from copilot.voice.tts import Player, Tts
    from copilot.voice.vad import SileroVad
    from copilot.voice.wake import make_detector

    # Beat before loading: the models can take longer than the supervisor's heartbeat limit.
    hb = bus.Heartbeat("voice", settings.ports.heartbeat_pull, settings.supervisor.heartbeat_interval_s).start()
    log.info("loading models")
    stt = Stt(V.stt_model, V.stt_device, V.stt_compute_type)
    tts = Tts(V.tts_voice, ROOT / "data" / "voices")
    vad = SileroVad(V.sample_rate)
    wake = make_detector(settings.wake, ROOT, log)   # None if off or not loadable: the hotkey still works
    mic = Mic(V.sample_rate, V.frame_ms, V.preroll_s).start()
    player = Player(tts.sr).start()
    push = bus.push(settings.ports.agent_pull)
    push_lock = threading.Lock()
    tones = {"start": tone(880), "end": tone(660), "cancel": tone(330, 140)}

    def send(type_: str, data: dict) -> None:
        with push_lock:
            try:
                bus.send(push, bus.make(type_, "voice", **data))
            except zmq.Again:
                log.warning("agent not reachable", extra={"data": {"type": type_}})

    def beep(kind: str) -> None:
        import sounddevice as sd
        try:
            sd.play(tones[kind], 22050)
        except Exception:
            pass

    loop = VoiceLoop(mic=mic, vad_prob=vad.prob, vad_reset=vad.reset, transcribe=stt.transcribe, synth=tts.synth,
                     player=player, send=send, cfg=V, log=log, beep=beep, wake=wake, wake_cfg=settings.wake)

    def speech_listener() -> None:
        s = bus.sub(settings.ports.agent_pub, ("out.speak",))
        ctl = bus.sub(settings.ports.control_pub, ("ctl.",))
        while True:
            try:
                loop.speak(bus.recv(s, 0.2).data)
            except (bus.BusTimeout, bus.BadMessage):
                pass
            try:
                t = bus.recv(ctl, 0).type
                if t == "ctl.stop_all":
                    loop.cut_speech()
                elif t in ("ctl.wake_on", "ctl.wake_off"):
                    loop.set_wake(t == "ctl.wake_on")
            except (bus.BusTimeout, bus.BadMessage):
                pass

    threading.Thread(target=speech_listener, name="speech-in", daemon=True).start()
    threading.Thread(target=loop.synth_worker, name="synth", daemon=True).start()
    keys = Hotkeys({V.talk_hotkey: loop.hotkey}).start()
    log.info("voice up", extra={"data": {"hotkey": V.talk_hotkey, "wake_word": wake.name if wake else None}})
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        loop.stop()
        keys.stop()
        mic.stop()
        hb.stop()
        push.close()


if __name__ == "__main__":
    main()
