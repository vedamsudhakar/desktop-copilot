"""The agent's tools, defined once: name, description, JSON schema, where it runs, and its time budget.

Used by the desktop request server (handlers), agent/tools.py (Claude Code brain) and agent/brain_api.py.
Matches docs/PLAN.md "Agent tools". `speak` and `confirm` run inside the agent process.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}
_RECT = {"type": "array", "items": _INT, "minItems": 4, "maxItems": 4, "description": "[left, top, right, bottom] physical px"}
CONDITION = {
    "type": "object",
    "description": "All given keys must match (case-insensitive). At least one key.",
    "properties": {
        "window_title_contains": _STR, "element_name": _STR, "text_contains": _STR,
        "process": {"type": "string", "description": "exe name, e.g. chrome.exe"},
    },
    "additionalProperties": False,
}
_POINT = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1000}, "minItems": 2, "maxItems": 2}
STROKE = {
    "type": "object",
    "description": "Coordinates 0-1000 across the canvas. Give exactly one of points, circle, ellipse.",
    "properties": {
        "color": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
        "width": {"type": "integer", "minimum": 1, "maximum": 50},
        "points": {"type": "array", "items": _POINT, "minItems": 2},
        "circle": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3, "description": "[cx, cy, r]"},
        "ellipse": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4, "description": "[cx, cy, rx, ry]"},
    },
    "additionalProperties": False,
}


def _obj(props: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props or {}, "required": required or [], "additionalProperties": False}


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    schema: dict[str, Any]
    runs_in: Literal["desktop", "agent"]
    timeout_s: float
    read_only: bool = False


TOOLS: list[ToolDef] = [
    ToolDef("get_screen_state", "What is on screen now: front app, focused element, up to 60 visible elements "
            "with ids, open windows, events of the last 30 s. Element ids are valid until the next call.",
            _obj(), "desktop", 3, read_only=True),
    ToolDef("find_elements", "Search the whole front window (not only the 60 listed) for elements by fuzzy name. "
            "Returns elements with fresh ids.",
            _obj({"query": _STR, "control_type": {"type": "string", "description": "e.g. Button, Edit, MenuItem"},
                  "limit": {"type": "integer", "minimum": 1, "maximum": 30}}, ["query"]), "desktop", 4, read_only=True),
    ToolDef("launch_app", "Open an app by name (e.g. 'paint', 'visual studio') and bring it to the front.",
            _obj({"name": _STR}, ["name"]), "desktop", 14),
    ToolDef("focus_window", "Bring an open window to the front by part of its title.",
            _obj({"title_contains": _STR}, ["title_contains"]), "desktop", 4),
    ToolDef("click", "Activate an element by id: uses Invoke/Toggle/Select/Expand, or clicks its centre.",
            _obj({"element_id": _STR, "double": _BOOL}, ["element_id"]), "desktop", 6),
    ToolDef("set_text", "Replace the text of an edit box by id. submit=true presses Enter after.",
            _obj({"element_id": _STR, "text": _STR, "submit": _BOOL}, ["element_id", "text"]), "desktop", 10),
    ToolDef("type_text", "Type text into the focused element.", _obj({"text": _STR}, ["text"]), "desktop", 20),
    ToolDef("press_keys", "Press a key combination, e.g. 'ctrl+s', 'alt+f4', 'enter', 'win'.",
            _obj({"keys": _STR}, ["keys"]), "desktop", 4),
    ToolDef("scroll", "Scroll the mouse wheel over an element (or where the mouse is). clicks > 0 scrolls down.",
            _obj({"element_id": _STR, "clicks": _INT}, ["clicks"]), "desktop", 4),
    ToolDef("draw", "Draw strokes on a canvas element (e.g. Paint's canvas). Plan simple pictures as 5-30 strokes.",
            _obj({"canvas_id": _STR, "strokes": {"type": "array", "items": STROKE, "minItems": 1, "maxItems": 60}},
                 ["canvas_id", "strokes"]), "desktop", 90),
    ToolDef("look", "Screenshot of 'window' (front window), 'screen', or an element id, as an image. "
            "Use only when the element list is not enough (canvases, images, games).",
            _obj({"target": _STR}, ["target"]), "desktop", 6, read_only=True),
    ToolDef("read_text", "Read the text of an element (by id): the WHOLE text of an edit box or document, not just "
            "the visible part (element values in the screen state are cut at 200 characters). With a rect, or for "
            "elements without text, it reads the visible pixels with OCR.",
            _obj({"element_id": _STR, "rect": _RECT}), "desktop", 8, read_only=True),
    ToolDef("wait_for", "Wait until a condition is true on screen, up to timeout_s (max 30).",
            _obj({"condition": CONDITION, "timeout_s": {"type": "number", "minimum": 0.2, "maximum": 30}},
                 ["condition"]), "desktop", 32, read_only=True),
    ToolDef("watch", "Keep watching the screen in the background; when the condition becomes true, the user is "
            "told `message` out loud. Returns a watch_id.",
            _obj({"condition": CONDITION, "message": _STR}, ["condition", "message"]), "desktop", 3),
    ToolDef("unwatch", "Cancel a watch set earlier with watch, by its watch_id.", _obj({"watch_id": _STR}, ["watch_id"]), "desktop", 3),
    ToolDef("speak", "Say a short sentence to the user now, while you keep working.",
            _obj({"text": _STR}, ["text"]), "agent", 3),
    ToolDef("confirm", "Ask the user a yes/no question out loud and wait for the answer (10 s). "
            "Required before sending, deleting, buying, submitting forms or closing unsaved work.",
            _obj({"question": _STR}, ["question"]), "agent", 20),
]
BY_NAME: dict[str, ToolDef] = {t.name: t for t in TOOLS}
ACTION_TOOLS = frozenset({"launch_app", "focus_window", "click", "set_text", "type_text", "press_keys", "scroll", "draw"})
