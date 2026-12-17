"""Step 6.4: Brain on the Claude API (ANTHROPIC_API_KEY). Same tools and runtime as the Claude Code brain.

Required before sharing the app with anyone. Uses a fast model for short single-step commands.
"""
from __future__ import annotations

import time
from typing import Any, AsyncIterator

from copilot.agent.brain import BrainEvent, TextDelta, ToolCall, TurnDone, TurnError, choose_model
from copilot.agent.runtime import Runtime, ToolOutput
from copilot.log import get_logger
from copilot.tooldefs import TOOLS

log = get_logger("agent", "brain_api")
MAX_TURNS_KEPT = 12


def api_tools() -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description, "input_schema": t.schema} for t in TOOLS]


def to_api_content(out: ToolOutput) -> list[dict[str, Any]]:
    blocks = []
    for b in out.content:
        if b["type"] == "image":
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": b["mimeType"], "data": b["data"]}})
        else:
            blocks.append({"type": "text", "text": b.get("text", "")})
    return blocks


def trim_history(messages: list[dict[str, Any]], keep_turns: int = MAX_TURNS_KEPT) -> list[dict[str, Any]]:
    """Keep the last `keep_turns` user requests and everything after them (never start on a tool_result)."""
    starts = [i for i, m in enumerate(messages) if m["role"] == "user" and isinstance(m["content"], str)]
    if len(starts) <= keep_turns:
        return messages
    return messages[starts[-keep_turns]:]


class ApiBrain:
    def __init__(self, rt: Runtime, system_prompt: str, model: str, fast_model: str, max_steps: int = 25) -> None:
        self.rt, self.system, self.model, self.fast_model, self.max_steps = rt, system_prompt, model, fast_model, max_steps
        self.messages: list[dict[str, Any]] = []
        self.client: Any = None

    async def start(self) -> None:
        import anthropic

        self.client = anthropic.AsyncAnthropic()  # reads ANTHROPIC_API_KEY
        log.info("api brain ready")

    async def turn(self, text: str, turn_id: str) -> AsyncIterator[BrainEvent]:
        if self.client is None:
            await self.start()
        t0 = time.monotonic()
        model = choose_model(text.split("\n")[-1], self.fast_model, self.model)
        self.messages = trim_history(self.messages + [{"role": "user", "content": text}])
        try:
            for _ in range(self.max_steps):
                async with self.client.messages.stream(model=model, max_tokens=2048, system=self.system,
                                                       tools=api_tools(), messages=self.messages) as stream:
                    async for event in stream:
                        if event.type == "text":
                            yield TextDelta(event.text)
                    final = await stream.get_final_message()
                self.messages.append({"role": "assistant", "content": [b.model_dump(exclude_none=True)
                                                                       for b in final.content]})
                uses = [b for b in final.content if b.type == "tool_use"]
                if not uses:
                    yield TurnDone(ms=round((time.monotonic() - t0) * 1000))
                    return
                results = []
                for u in uses:
                    yield ToolCall(u.name, u.input)
                    out = await self.rt.run_tool(u.name, dict(u.input))
                    results.append({"type": "tool_result", "tool_use_id": u.id, "content": to_api_content(out),
                                    "is_error": out.is_error})
                self.messages.append({"role": "user", "content": results})
            yield TextDelta("I stopped because that took too many steps.")
            yield TurnDone(ms=round((time.monotonic() - t0) * 1000))
        except Exception as e:  # noqa: BLE001
            log.exception("api turn failed")
            self._drop_unfinished_turn()
            yield TurnError(f"{type(e).__name__}: {e}")

    def _drop_unfinished_turn(self) -> None:
        """Remove the last request and everything after it, so the history stays a valid conversation."""
        starts = [i for i, m in enumerate(self.messages) if m["role"] == "user" and isinstance(m["content"], str)]
        if starts:
            self.messages = self.messages[:starts[-1]]

    async def cancel(self) -> None:
        self._drop_unfinished_turn()

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()
