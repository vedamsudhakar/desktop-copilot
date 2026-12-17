"""Step 6.1: checks every action before it reaches the desktop. Pure logic, unit-tested."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from copilot.tooldefs import ACTION_TOOLS

RISKY_WORDS = {
    "send": r"\b(send|send now|reply all|forward|post|publish|tweet)\b",
    "delete": r"\b(delete|remove|discard|erase|empty recycle bin|uninstall|format|permanently)\b",
    "purchase": r"\b(buy|pay|purchase|place order|checkout|check out|subscribe|donate)\b",
    "submit_form": r"\b(submit|sign up|register|apply)\b",
}
RISKY_KEYS = {"delete": {"delete", "shift+delete", "del", "shift+del"}, "send": {"ctrl+enter", "alt+s"}}
YES = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "go ahead", "do it", "confirm", "please do", "haan",
       "ha", "avunu", "correct", "right"}
NO = {"no", "nope", "stop", "cancel", "don't", "do not", "wait", "never mind", "nahi", "vaddu", "ledu"}


@dataclass
class Decision:
    kind: Literal["allow", "confirm", "deny"]
    reason: str = ""
    category: str = ""


@dataclass
class ScreenContext:
    """What the agent last knew about the screen: front window and element names by id."""
    process: str = ""
    title: str = ""
    names: dict[str, str] = field(default_factory=dict)

    def update_from_state(self, state: dict[str, Any]) -> None:
        fg = state.get("foreground") or {}
        self.process, self.title = fg.get("process", ""), fg.get("title", "")
        self.names = {e["id"]: e.get("name", "") for e in state.get("elements", [])}

    def add_elements(self, elements: list[dict[str, Any]]) -> None:
        self.names.update({e["id"]: e.get("name", "") for e in elements})


class SafetyPolicy:
    def __init__(self, deny_processes: list[str], confirm_actions: list[str], grant_s: float = 30.0) -> None:
        self.deny = {p.casefold() for p in deny_processes}
        self.confirm_actions = set(confirm_actions)
        self.grant_s = grant_s
        self._granted_until = 0.0

    def grant(self) -> None:
        """The user just said yes: the next risky action within grant_s needs no second question."""
        self._granted_until = time.monotonic() + self.grant_s

    def _needs(self, category: str) -> bool:
        if category not in self.confirm_actions:
            return False
        if time.monotonic() < self._granted_until:
            self._granted_until = 0.0
            return False
        return True

    def check(self, tool: str, args: dict[str, Any], ctx: ScreenContext) -> Decision:
        if ctx.process and ctx.process.casefold() in self.deny and tool not in ("launch_app", "focus_window", "speak",
                                                                               "confirm", "watch", "unwatch"):
            return Decision("deny", f"{ctx.process} is on the private list; I don't read or touch it", "deny_process")
        if tool not in ACTION_TOOLS:
            return Decision("allow")
        category = self.categorise(tool, args, ctx)
        if category and self._needs(category):
            return Decision("confirm", self.question(tool, args, ctx, category), category)
        return Decision("allow")

    @staticmethod
    def categorise(tool: str, args: dict[str, Any], ctx: ScreenContext) -> str:
        run_dialog = ctx.title.strip().casefold() == "run"
        if tool == "click":
            name = ctx.names.get(args.get("element_id", ""), "").casefold()
            for cat, rx in RISKY_WORDS.items():
                if re.search(rx, name):
                    return cat
            if run_dialog and name in ("ok", "run"):
                return "run_command"
        if tool == "press_keys":
            keys = args.get("keys", "").replace(" ", "").casefold()
            for cat, combos in RISKY_KEYS.items():
                if keys in combos:
                    return cat
            if keys == "alt+f4" and ctx.title.startswith("*"):
                return "close_unsaved"
            if keys in ("enter", "return") and run_dialog:
                return "run_command"
        if tool in ("set_text", "type_text") and run_dialog:
            return "run_command"
        if tool == "set_text" and args.get("submit") and re.search(RISKY_WORDS["send"], ctx.title.casefold()):
            return "send"
        return ""

    @staticmethod
    def question(tool: str, args: dict[str, Any], ctx: ScreenContext, category: str) -> str:
        target = ctx.names.get(args.get("element_id", ""), "") or args.get("keys", "") or ""
        what = {"send": "send this", "delete": "delete this", "purchase": "make this purchase",
                "submit_form": "submit this form", "close_unsaved": "close without saving",
                "run_command": "run this command"}.get(category, "do this")
        app = f" in {ctx.title}" if ctx.title else ""
        return f"Should I {what}{app}{f' ({target})' if target else ''}?"


def parse_answer(text: str) -> Literal["yes", "no", "unclear"]:
    t = re.sub(r"[^\w\s']", " ", text.casefold()).strip()
    words = set(t.split())
    phrases = {t} | words | {" ".join(p) for p in zip(t.split(), t.split()[1:])}
    if phrases & NO:
        return "no"
    if phrases & YES:
        return "yes"
    return "unclear"
