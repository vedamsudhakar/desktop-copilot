"""Contracts shared by every process. Changing anything here changes the spec (docs/PLAN.md)."""
from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---- message types (docs/PLAN.md, "Ports and messages") ----
EVENT_TYPES = frozenset({
    "event.foreground_changed", "event.window_opened", "event.window_closed",
    "event.focus_changed", "event.name_changed", "event.value_changed",
    "event.region_changed", "event.notification", "event.watch_fired",
})
CMD_TYPES = frozenset({"cmd.user_text", "cmd.cancel"})
OUT_TYPES = frozenset({"out.speak", "out.status"})
CTL_TYPES = frozenset({"ctl.stop_all", "ctl.pause_watch", "ctl.resume_watch", "ctl.wake_on", "ctl.wake_off",
                       "ctl.bubble_on", "ctl.bubble_off"})
TOOL_NAMES = frozenset({
    "get_screen_state", "find_elements", "launch_app", "focus_window", "click", "set_text",
    "type_text", "press_keys", "scroll", "draw", "look", "read_text", "wait_for",
    "watch", "unwatch", "speak", "confirm",
})
REQ_TYPES = frozenset(f"req.{t}" for t in TOOL_NAMES)
RESP_TYPES = frozenset(f"resp.{t}" for t in TOOL_NAMES)
ALL_TYPES = frozenset({"heartbeat"}) | EVENT_TYPES | CMD_TYPES | OUT_TYPES | CTL_TYPES | REQ_TYPES | RESP_TYPES


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Msg(_Model):
    """Envelope for every ZeroMQ message: one JSON object."""
    type: str
    ts: float = Field(default_factory=time.time)
    source: str
    data: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _known_type(self) -> "Msg":
        if self.type not in ALL_TYPES:
            raise ValueError(f"unknown message type: {self.type!r}")
        return self


Rect = tuple[int, int, int, int]  # left, top, right, bottom in physical pixels


class Element(_Model):
    id: str
    name: str = ""
    control_type: str
    automation_id: str = ""
    rect: Rect
    enabled: bool = True
    value: str | None = None
    patterns: list[str] = Field(default_factory=list)
    is_password: bool = False

    @model_validator(mode="after")
    def _mask_password(self) -> "Element":
        if self.is_password:
            self.value = None
        return self


class FocusedRef(_Model):
    id: str
    name: str = ""
    control_type: str


class WindowInfo(_Model):
    hwnd: int
    process: str
    title: str
    minimized: bool = False


class Foreground(_Model):
    hwnd: int
    pid: int
    process: str
    title: str
    rect: Rect


class RecentEvent(_Model):
    type: str
    ts: float
    data: dict[str, Any] = Field(default_factory=dict)


class ScreenState(_Model):
    ts: float
    foreground: Foreground | None = None
    focused: FocusedRef | None = None
    elements: list[Element] = Field(default_factory=list, max_length=60)
    windows: list[WindowInfo] = Field(default_factory=list)
    recent_events: list[RecentEvent] = Field(default_factory=list, max_length=30)
    dpi_scale: float = 1.0


class ActionResult(_Model):
    ok: bool
    method_used: str = ""
    verified: bool = False
    detail: str = ""
    target: str = ""        # name of the element acted on (used by recipes, Step 5.4)


class Condition(_Model):
    """All given keys must match. At least one key is required."""
    window_title_contains: str | None = None
    element_name: str | None = None
    text_contains: str | None = None
    process: str | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> "Condition":
        if not any(v for v in self.model_dump().values()):
            raise ValueError("condition needs at least one key")
        return self


Point = tuple[float, float]


class Stroke(_Model):
    """Coordinates 0-1000 across the canvas. Exactly one of points, circle, ellipse."""
    color: str = Field(default="#000000", pattern=r"^#[0-9a-fA-F]{6}$")
    width: int = Field(default=3, ge=1, le=50)
    points: list[Point] | None = None
    circle: tuple[float, float, float] | None = None
    ellipse: tuple[float, float, float, float] | None = None

    @model_validator(mode="after")
    def _one_shape(self) -> "Stroke":
        given = [x for x in (self.points, self.circle, self.ellipse) if x is not None]
        if len(given) != 1:
            raise ValueError("a stroke needs exactly one of points, circle, ellipse")
        if self.points is not None and len(self.points) < 2:
            raise ValueError("points needs at least 2 points")
        for x, y in self.points or []:
            if not (0 <= x <= 1000 and 0 <= y <= 1000):
                raise ValueError("points must be within 0-1000")
        return self


Status = Literal["idle", "listening", "thinking", "acting"]


class UserText(_Model):
    text: str
    turn_id: str
    source: Literal["voice", "typed"]
    awake: bool = False          # said in conversation mode (may not be meant for Veda)


class Speak(_Model):
    text: str
    turn_id: str
    final: bool = False
    listen_after: bool = False   # voice starts listening right after playing (confirm questions)
