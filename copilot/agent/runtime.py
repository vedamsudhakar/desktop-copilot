"""Everything a brain needs to run tools: desktop client, safety, confirm, speak, recipe recording.

Both brains (Claude Code and API) call Runtime.run_tool, so behaviour is identical whichever is used.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from copilot import bus
from copilot.agent.recipes import Recorder
from copilot.agent.safety import SafetyPolicy, ScreenContext, parse_answer
from copilot.log import get_logger
from copilot.tooldefs import BY_NAME

log = get_logger("agent", "runtime")


class DesktopClient:
    """Sends req.<tool> to the desktop process. A fresh REQ socket per call keeps timeouts harmless."""

    def __init__(self, port: int) -> None:
        self.port = port
        self._lock = asyncio.Lock()

    def _call_sync(self, name: str, data: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        s = bus.req(self.port)
        try:
            return bus.request(s, bus.make(f"req.{name}", "agent", **data), timeout_s).data
        except bus.BusTimeout:
            return {"ok": False, "detail": f"the desktop process did not answer {name} within {timeout_s}s "
                                           "(it may be restarting); try again"}
        finally:
            s.close()

    async def call(self, name: str, data: dict[str, Any]) -> dict[str, Any]:
        timeout = BY_NAME[name].timeout_s + 2
        async with self._lock:  # the desktop answers one request at a time
            return await asyncio.to_thread(self._call_sync, name, data, timeout)


@dataclass
class ToolOutput:
    """MCP-style tool result: content blocks + error flag + the raw dict (for logs and recipes)."""
    content: list[dict[str, Any]]
    is_error: bool
    raw: dict[str, Any] = field(default_factory=dict)


class Runtime:
    def __init__(self, desktop: DesktopClient, safety: SafetyPolicy,
                 say: Callable[[str, bool], Awaitable[None]], confirm_timeout_s: float = 60.0,
                 answer_wait_s: float = 15.0) -> None:
        self.desktop = desktop
        self.safety = safety
        self.say = say                          # say(text, listen_after)
        self.confirm_timeout_s = confirm_timeout_s
        self.answer_wait_s = answer_wait_s
        self.ctx = ScreenContext()
        self.recorder: Recorder | None = None
        self._answer: asyncio.Future[str] | None = None
        self.on_acting: Callable[[], None] = lambda: None

    # ---- user answers (confirm) ----
    @property
    def waiting_for_answer(self) -> bool:
        return self._answer is not None and not self._answer.done()

    def give_answer(self, text: str) -> bool:
        """Route a user utterance to a pending confirm. Returns True if it was consumed."""
        if self.waiting_for_answer:
            self._answer.set_result(text)  # type: ignore[union-attr]
            return True
        return False

    async def confirm(self, question: str, grant: bool = True) -> str:
        """Ask out loud and keep the question open for confirm_timeout_s (default 60 s); after answer_wait_s of
        silence it asks once more, shorter. A plain "yes" works the whole time, no wake word needed.
        grant=True (the model's own confirm) lets the next risky action through unasked."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.confirm_timeout_s
        prompts = [question, "Yes or no?"]
        asked = 0
        while True:
            self._answer = loop.create_future()
            if asked < len(prompts):
                await self.say(prompts[asked], True)
                asked += 1
            wait = min(self.answer_wait_s if asked < len(prompts) else 1e9, deadline - loop.time())
            try:
                text = await asyncio.wait_for(self._answer, max(0.1, wait))
            except asyncio.TimeoutError:
                if loop.time() < deadline - 0.05:
                    continue                    # re-ask once, then keep the question open quietly
                await self.say("Okay, I won't.", False)
                return "timeout"
            finally:
                self._answer = None
            ans = parse_answer(text)
            if ans == "unclear" and asked < len(prompts):
                continue
            if ans == "yes" and grant:
                self.safety.grant()
            return ans if ans != "unclear" else "no"

    # ---- screen summary for each turn ----
    async def screen_summary(self) -> str:
        st = await self.desktop.call("get_screen_state", {})
        if not st.get("ok", True) or "foreground" not in st:
            return "[Screen: unavailable]"
        self.ctx.update_from_state(st)
        fg = st.get("foreground") or {}
        foc = st.get("focused") or {}
        ev = [f"{e['type'].removeprefix('event.')} {json.dumps(e.get('data', {}), ensure_ascii=False)[:80]}"
              for e in st.get("recent_events", [])[-5:]]
        return (f"[Screen: front app {fg.get('process', '?')} — \"{fg.get('title', '')}\"; "
                f"focused {foc.get('control_type', '')} \"{foc.get('name', '')}\"; "
                f"{len(st.get('elements', []))} elements listed; recent: {'; '.join(ev) or 'none'}]")

    # ---- the one entry point for every tool call ----
    async def run_tool(self, name: str, args: dict[str, Any]) -> ToolOutput:
        t0 = time.monotonic()
        td = BY_NAME.get(name)
        if td is None:
            return self._err(f"unknown tool {name}")
        decision = self.safety.check(name, args, self.ctx)
        if decision.kind == "deny":
            return self._err(decision.reason)
        if decision.kind == "confirm":
            ans = await self.confirm(decision.reason, grant=False)
            if ans != "yes":
                return self._err(f"The user did not confirm ({ans}). Do not do it; tell them you stopped.")
        if name == "speak":
            await self.say(args["text"], False)
            raw: dict[str, Any] = {"ok": True}
        elif name == "confirm":
            raw = {"ok": True, "answer": await self.confirm(args["question"])}
        else:
            if name in ("launch_app", "focus_window", "click", "set_text", "type_text", "press_keys", "scroll", "draw"):
                self.on_acting()
            raw = await self.desktop.call(name, args)
        if name == "get_screen_state" and "foreground" in raw:
            self.ctx.update_from_state(raw)
        elif name == "find_elements" and "elements" in raw:
            self.ctx.add_elements(raw["elements"])
        if self.recorder is not None:
            self.recorder.add(name, args, raw)
        log.info("tool", extra={"data": {"tool": name, "ok": raw.get("ok", True),
                                         "ms": round((time.monotonic() - t0) * 1000)}})
        return self._format(name, raw)

    @staticmethod
    def _err(text: str) -> ToolOutput:
        return ToolOutput([{"type": "text", "text": text}], True, {"ok": False, "detail": text})

    @staticmethod
    def _format(name: str, raw: dict[str, Any]) -> ToolOutput:
        if raw.get("ok") is False:
            return ToolOutput([{"type": "text", "text": raw.get("detail", f"{name} failed")}], True, raw)
        if name == "look" and "image_png_b64" in raw:
            return ToolOutput([{"type": "image", "data": raw["image_png_b64"], "mimeType": "image/png"},
                               {"type": "text", "text": f"screenshot of rect {raw.get('rect')}"}], False, raw)
        return ToolOutput([{"type": "text", "text": json.dumps(raw, ensure_ascii=False)}], False, raw)
