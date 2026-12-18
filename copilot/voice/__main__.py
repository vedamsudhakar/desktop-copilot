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
    from copilot.voice.bubble import Bubble
    from copilot.voice.turn import make_turn_model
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

    B, Pop = settings.bubble, settings.popup
    # The bubble owns the Tk thread; the talk box lives on it too, so it is created when either is on.
    bubble = Bubble(B.size_px, B.captions, B.corner, ROOT / "data" / "bubble.json") \
        if (B.enabled or Pop.enabled) else None
    if bubble is not None:
        bubble.orb_hidden = not B.enabled
    loop = VoiceLoop(mic=mic, vad_prob=vad.prob, vad_reset=vad.reset, transcribe=stt.transcribe_detail,
                     synth=tts.synth, player=player, send=send, cfg=V, log=log, beep=beep, wake=wake,
                     wake_cfg=settings.wake, conv_cfg=settings.conversation, ui=bubble)
    loop.set_turn_model(make_turn_model(settings.turn, ROOT, loop.transcribe_cached, log), settings.turn)
    if bubble is not None:
        if Pop.enabled:
            bubble.box_callbacks = (loop.box_submit, loop.box_close_request, loop.box_edit)
        bubble.start()
    if Pop.enabled or (B.enabled and Pop.live_captions_in_bubble):
        from copilot.voice.live import LiveCaptioner
        live = LiveCaptioner(Pop.live_model, loop.on_live_text, log).start()
        loop.set_live(live, Pop.live_interval_s, B.enabled and Pop.live_captions_in_bubble)

    def speech_listener() -> None:
        s = bus.sub(settings.ports.agent_pub, ("out.",))
        ctl = bus.sub(settings.ports.control_pub, ("ctl.",))
        while True:
            try:
                m = bus.recv(s, 0.2)
                if m.type == "out.speak":
                    loop.speak(m.data)
                elif m.type == "out.status":
                    loop.agent_status(m.data.get("state", "idle"))
            except (bus.BusTimeout, bus.BadMessage):
                pass
            try:
                t = bus.recv(ctl, 0).type
                if t == "ctl.stop_all":
                    loop.cut_speech()
                elif t in ("ctl.wake_on", "ctl.wake_off"):
                    loop.set_wake(t == "ctl.wake_on")
                elif t in ("ctl.bubble_on", "ctl.bubble_off") and bubble is not None:
                    bubble.show() if t == "ctl.bubble_on" else bubble.hide()
            except (bus.BusTimeout, bus.BadMessage):
                pass

    threading.Thread(target=speech_listener, name="speech-in", daemon=True).start()
    threading.Thread(target=loop.synth_worker, name="synth", daemon=True).start()
    bindings = {V.talk_hotkey: loop.hotkey}
    if Pop.enabled and bubble is not None:
        bindings[Pop.hotkey] = loop.box_toggle
    keys = Hotkeys(bindings).start()
    log.info("voice up", extra={"data": {"hotkey": V.talk_hotkey, "wake_word": wake.name if wake else None}})
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        loop.stop()
        if bubble is not None:
            bubble.close()
        keys.stop()
        mic.stop()
        hb.stop()
        push.close()


if __name__ == "__main__":
    main()
