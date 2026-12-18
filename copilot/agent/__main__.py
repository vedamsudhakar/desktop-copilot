"""Agent process (Step 3.8): commands in on 7703, speech and status out on 7704. Run: python -m copilot.agent"""
from __future__ import annotations

import asyncio
import contextlib
import uuid
import warnings

import zmq
import zmq.asyncio

from copilot import bus
from copilot.agent import recipes
from copilot.agent.brain import Brain, SentenceBuffer, SpeechLimiter, TextDelta, wants_detail, ToolCall, TurnDone, TurnError
from copilot.agent.memory import Memory
from copilot.agent.runtime import DesktopClient, Runtime
from copilot.agent.safety import SafetyPolicy
from copilot.config import ROOT, settings
from copilot.log import get_logger
from copilot.schemas import Msg

log = get_logger("agent")
# zmq.asyncio on Windows' Proactor loop runs a selector thread via tornado and warns about it; that is expected.
warnings.filterwarnings("ignore", message="Proactor event loop does not implement add_reader")
PROMPT = (ROOT / "copilot" / "agent" / "prompt.md").read_text(encoding="utf-8")


def make_brain(rt: Runtime) -> Brain:
    a = settings.agent
    if a.brain == "api":
        from copilot.agent.brain_api import ApiBrain
        return ApiBrain(rt, PROMPT, a.api_model, a.api_fast_model, a.max_tool_steps)
    from copilot.agent.brain_claude_code import ClaudeCodeBrain
    return ClaudeCodeBrain(rt, PROMPT, a.model, a.fast_model)


class Agent:
    def __init__(self) -> None:
        P = settings.ports
        self.ctx = zmq.asyncio.Context.instance()
        self.cmds = self._sock(zmq.PULL, P.agent_pull, bind=True)
        self.out = self._sock(zmq.PUB, P.agent_pub, bind=True)
        self.events = self._sock(zmq.SUB, P.desktop_pub, bind=False, subscribe=('{"type":"event.watch_fired',))
        self.ctl = self._sock(zmq.SUB, P.control_pub, bind=False, subscribe=('{"type":"ctl.',))
        self.memory = Memory(ROOT / "data" / "copilot.db")
        safety = SafetyPolicy(settings.safety.deny_processes, settings.safety.confirm_actions)
        self.rt = Runtime(DesktopClient(P.desktop_rep), safety, self.say, settings.safety.confirm_timeout_s,
                          settings.conversation.answer_wait_s)
        self.rt.on_acting = lambda: self.status("acting")
        self.brain = make_brain(self.rt)
        self.turn_task: asyncio.Task | None = None
        self.turn_id = ""
        self.pending_alerts: list[str] = []

    def _sock(self, kind: int, port: int, bind: bool, subscribe: tuple[str, ...] = ()) -> zmq.asyncio.Socket:
        s = self.ctx.socket(kind)
        s.setsockopt(zmq.LINGER, 0)
        (s.bind if bind else s.connect)(f"tcp://{bus.HOST}:{port}")
        for p in subscribe:
            s.setsockopt_string(zmq.SUBSCRIBE, p)
        return s

    # ---- output ----
    def _send(self, msg: Msg) -> None:
        with contextlib.suppress(zmq.Again):
            self.out.send(bus.encode(msg), flags=zmq.NOBLOCK)

    def status(self, state: str) -> None:
        self._send(bus.make("out.status", "agent", state=state))

    async def say(self, text: str, listen_after: bool = False, final: bool = False) -> None:
        if text.strip():
            self._send(bus.make("out.speak", "agent", text=text.strip(), turn_id=self.turn_id, final=final,
                                listen_after=listen_after))

    # ---- turns ----
    async def run_turn(self, text: str, turn_id: str, awake: bool = False) -> None:
        self.turn_id = turn_id
        self.status("thinking")
        summary = await self.rt.screen_summary()
        similar = self.memory.similar_recipes(text)
        context = recipes.as_context(similar)
        mode = ("[Conversation mode: this was heard while you were listening continuously; it may not be meant "
                "for you. If clearly not, reply exactly (silent).]") if awake else ""
        self.rt.recorder = recipes.Recorder(intent=text, app=self.rt.ctx.process)
        speech = SpeechLimiter(settings.agent.max_spoken_words * (5 if wants_detail(text) else 1))
        buf = SentenceBuffer()
        try:
            prompt = "\n".join(p for p in (summary, context, mode) if p) + f"\n\nUser: {text}"
            async for ev in self.brain.turn(prompt, turn_id):
                if isinstance(ev, TextDelta):
                    for sentence in buf.add(ev.text):
                        if speech.allow(sentence):
                            await self.say(sentence)
                elif isinstance(ev, ToolCall):
                    log.info("tool call", extra={"data": {"turn": turn_id, "tool": ev.name}})
                elif isinstance(ev, TurnError):
                    log.warning("turn error", extra={"data": {"turn": turn_id, "error": ev.message}})
                    speech.force(self._error_sentence(ev.message))
                    await self.say(self._error_sentence(ev.message))
                elif isinstance(ev, TurnDone):
                    log.info("turn done", extra={"data": {"turn": turn_id, "ms": ev.ms, "cost_usd": ev.cost_usd}})
            rest = buf.flush()
            final = rest if rest and speech.allow(rest) else ""
            if speech.silent:
                log.info("silent turn", extra={"data": {"turn": turn_id, "text": text[:80]}})
            elif not final and not speech.spoken:
                final = "Done."
            await self.say(final, final=True)
            if speech.cut:
                log.info("long reply", extra={"data": {"turn": turn_id, "words": speech.total_words,
                                                       "text": speech.full_text()[:2000]}})
            rid = recipes.save_if_good(self.memory, self.rt.recorder)
            for r in similar:
                self.memory.mark_used(r["id"])
            if rid:
                log.info("recipe saved", extra={"data": {"id": rid}})
        finally:
            self.rt.recorder = None
            self.status("idle")
            await self._flush_alerts()

    @staticmethod
    def _error_sentence(message: str) -> str:
        m = message.casefold()
        if any(w in m for w in ("connect", "network", "timeout", "unreachable", "dns")):
            return "I can't reach Claude right now. Check the internet connection."
        if any(w in m for w in ("auth", "login", "401", "403", "credential")):
            return "I'm not signed in to Claude. Run claude once in a terminal and sign in."
        if "rate" in m or "usage limit" in m or "429" in m:
            return "I've hit the Claude usage limit for now."
        return "Something went wrong on my side. Please try again."

    async def cancel_turn(self) -> None:
        if self.turn_task and not self.turn_task.done():
            self.turn_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.turn_task
            await self.brain.cancel()
            log.info("turn cancelled", extra={"data": {"turn": self.turn_id}})

    async def _flush_alerts(self) -> None:
        while self.pending_alerts and not (self.turn_task and not self.turn_task.done() and
                                           self.turn_task is not asyncio.current_task()):
            await self.say(self.pending_alerts.pop(0), final=True)

    # ---- loops ----
    async def command_loop(self) -> None:
        while True:
            try:
                msg = bus.decode(await self.cmds.recv())
            except bus.BadMessage as e:
                log.warning("bad command", extra={"data": {"error": str(e)}})
                continue
            if msg.type == "cmd.cancel":
                await self.cancel_turn()
            elif msg.type == "cmd.user_text":
                text = msg.data.get("text", "").strip()
                if not text or self.rt.give_answer(text):
                    continue
                await self.cancel_turn()
                tid = msg.data.get("turn_id") or uuid.uuid4().hex[:8]
                self.turn_task = asyncio.create_task(self.run_turn(text, tid, bool(msg.data.get("awake"))))

    async def event_loop(self) -> None:
        while True:
            try:
                msg = bus.decode(await self.events.recv())
            except bus.BadMessage:
                continue
            if msg.type == "event.watch_fired":
                self.pending_alerts.append(msg.data.get("message", "Something you asked me to watch happened."))
                if not (self.turn_task and not self.turn_task.done()):
                    await self._flush_alerts()

    async def control_loop(self) -> None:
        while True:
            try:
                msg = bus.decode(await self.ctl.recv())
            except bus.BadMessage:
                continue
            if msg.type == "ctl.stop_all":
                await self.cancel_turn()
                await self.say("Stopped.", final=True)

    async def run(self) -> None:
        hb = bus.Heartbeat("agent", settings.ports.heartbeat_pull, settings.supervisor.heartbeat_interval_s).start()
        try:
            await self.brain.start()
        except Exception as e:  # noqa: BLE001  keep running; the first turn retries
            log.warning("brain did not start", extra={"data": {"error": str(e)}})
        self.status("idle")
        log.info("agent up", extra={"data": {"brain": settings.agent.brain}})
        try:
            await asyncio.gather(self.command_loop(), self.event_loop(), self.control_loop())
        finally:
            hb.stop()
            await self.brain.close()
            self.memory.close()


def main() -> None:
    try:
        asyncio.run(Agent().run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
