"""Step 3.6: Brain backed by one long-lived Claude Code session (Claude Agent SDK).

Uses your Claude Code sign-in (Claude subscription) when ANTHROPIC_API_KEY is not set. Personal use on your
own PC only; switch to brain_api before sharing the app (docs/PLAN.md, "Claude subscription vs API key").
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, AsyncIterator

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, StreamEvent,
                              ToolUseBlock)

from copilot.agent.brain import BrainEvent, TextDelta, ToolCall, TurnDone, TurnError
from copilot.agent.runtime import Runtime
from copilot.agent.tools import ALLOWED, SERVER_NAME, build_server
from copilot.config import ROOT
from copilot.log import get_logger

log = get_logger("agent", "brain")
BUILTINS_OFF = ["Bash", "Write", "Edit", "Read", "Glob", "Grep", "WebFetch", "WebSearch", "NotebookEdit",
                "Task", "Agent", "TodoWrite"]


class ClaudeCodeBrain:
    def __init__(self, rt: Runtime, system_prompt: str, model: str, workdir: Path | None = None) -> None:
        self.rt = rt
        wd = workdir or (ROOT / "data" / "agent-session")
        wd.mkdir(parents=True, exist_ok=True)
        self.options = ClaudeAgentOptions(
            system_prompt=system_prompt,
            mcp_servers={SERVER_NAME: build_server(rt)},
            tools=[],                         # no built-in file/shell/web tools at all
            disallowed_tools=BUILTINS_OFF,    # belt and braces
            allowed_tools=ALLOWED,
            permission_mode="dontAsk",        # anything not allowed is denied, never prompted
            include_partial_messages=True,
            model=model,
            cwd=str(wd),                      # empty folder: no project CLAUDE.md gets loaded
            setting_sources=[],
        )
        self.client: ClaudeSDKClient | None = None

    async def start(self) -> None:
        self.client = ClaudeSDKClient(options=self.options)
        await self.client.connect()
        log.info("claude code session connected")

    async def turn(self, text: str, turn_id: str) -> AsyncIterator[BrainEvent]:
        if self.client is None:
            await self.start()
        assert self.client is not None
        t0 = time.monotonic()
        first = True
        try:
            await self.client.query(text)
            async for msg in self.client.receive_response():
                if isinstance(msg, StreamEvent):
                    ev: dict[str, Any] = msg.event or {}
                    if msg.parent_tool_use_id is None and ev.get("type") == "content_block_delta":
                        d = ev.get("delta") or {}
                        if d.get("type") == "text_delta" and d.get("text"):
                            if first:
                                log.info("first text", extra={"data": {"turn": turn_id,
                                                                        "ms": round((time.monotonic() - t0) * 1000)}})
                                first = False
                            yield TextDelta(d["text"])
                elif isinstance(msg, AssistantMessage):
                    for block in msg.content:
                        if isinstance(block, ToolUseBlock):
                            yield ToolCall(block.name.removeprefix(f"mcp__{SERVER_NAME}__"), block.input)
                elif isinstance(msg, ResultMessage):
                    if msg.is_error:
                        yield TurnError(str(msg.result or msg.errors or msg.subtype))
                    yield TurnDone(ms=msg.duration_ms, cost_usd=msg.total_cost_usd)
                    return
        except Exception as e:  # noqa: BLE001  network, sign-in or CLI problems
            log.exception("turn failed")
            yield TurnError(f"{type(e).__name__}: {e}")
            await self._reset()

    async def cancel(self) -> None:
        """Stop the running turn. Call after the task iterating turn() was cancelled."""
        if self.client is None:
            return
        try:
            await self.client.interrupt()
            await asyncio.wait_for(self._drain(), 5)  # eat the interrupted turn's result message
        except Exception:
            await self._reset()

    async def _drain(self) -> None:
        assert self.client is not None
        async for msg in self.client.receive_response():
            if isinstance(msg, ResultMessage):
                return

    async def _reset(self) -> None:
        try:
            if self.client is not None:
                await self.client.disconnect()
        except Exception:
            pass
        self.client = None

    async def close(self) -> None:
        await self._reset()
