"""Step 3.6: the Brain interface shared by the Claude Code and API implementations, and text helpers."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import AsyncIterator, Protocol, Union


@dataclass
class TextDelta:
    text: str


@dataclass
class ToolCall:
    name: str
    args: dict


@dataclass
class TurnDone:
    ms: int = 0
    cost_usd: float | None = None


@dataclass
class TurnError:
    message: str


BrainEvent = Union[TextDelta, ToolCall, TurnDone, TurnError]


class Brain(Protocol):
    async def start(self) -> None: ...
    def turn(self, text: str, turn_id: str) -> AsyncIterator[BrainEvent]: ...
    async def cancel(self) -> None: ...
    async def close(self) -> None: ...


_END = re.compile(r"(?<=[.!?])\s+|\n+")


class SentenceBuffer:
    """Collects streamed text and hands out whole sentences, so speech can start early."""

    def __init__(self, min_chars: int = 12) -> None:
        self.buf = ""
        self.min_chars = min_chars

    def add(self, text: str) -> list[str]:
        self.buf += text
        parts = _END.split(self.buf)
        if len(parts) == 1:
            return []
        done, self.buf = parts[:-1], parts[-1]
        out: list[str] = []
        carry = ""
        for p in done:
            p = (carry + " " + p).strip() if carry else p.strip()
            if not p:
                continue
            if len(p) < self.min_chars:
                carry = p          # very short bits ("OK.") join the next sentence
                continue
            out.append(p)
            carry = ""
        if carry:
            self.buf = (carry + " " + self.buf).strip()
        return out

    def flush(self) -> str:
        rest, self.buf = self.buf.strip(), ""
        return rest


def choose_model(text: str, fast: str, strong: str) -> str:
    """Short single-step commands go to the fast model; anything multi-step to the strong one."""
    t = text.casefold()
    multi = any(w in t for w in (" and ", " then ", " after ", "draw", "create", "write", "project", "reply", "email"))
    return fast if len(t.split()) <= 6 and not multi else strong
