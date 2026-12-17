"""Step 5.4: record a turn's actions, save them when every action worked, and offer them next time."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from copilot.agent.memory import Memory
from copilot.tooldefs import ACTION_TOOLS

ID_ARGS = ("element_id", "canvas_id")


@dataclass
class Recorder:
    intent: str
    app: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    failed: bool = False

    def add(self, tool: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        if tool not in ACTION_TOOLS:
            return
        if not result.get("ok", False):
            self.failed = True
            return
        clean = {k: v for k, v in args.items() if k not in ID_ARGS}
        self.steps.append({"tool": tool, "args": clean, "target": result.get("target", "")})

    def worth_saving(self) -> bool:
        return not self.failed and 2 <= len(self.steps) <= 40


def save_if_good(mem: Memory, rec: Recorder) -> int | None:
    return mem.save_recipe(rec.intent, rec.app, rec.steps) if rec.worth_saving() else None


def as_context(recipes: list[dict[str, Any]]) -> str:
    """Text added to a turn: how similar requests were done before."""
    if not recipes:
        return ""
    lines = ["Steps that worked before for similar requests (element names, not ids; find fresh ids, "
             "replay, and fall back to reasoning if a step fails):"]
    for r in recipes:
        lines.append(f'- "{r["intent"]}" in {r["app"] or "any app"}:')
        for i, s in enumerate(r["steps"], 1):
            args = ", ".join(f"{k}={v!r}" for k, v in s["args"].items() if k != "strokes")
            target = f' on "{s["target"]}"' if s.get("target") else ""
            lines.append(f"  {i}. {s['tool']}{target}{f' ({args})' if args else ''}")
    return "\n".join(lines)
