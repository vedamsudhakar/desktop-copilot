"""Step 5.1: turn a stroke plan into mouse drags on a canvas. Geometry is pure and unit-tested."""
from __future__ import annotations

import math
import time
from typing import Callable

from copilot.dpi import to_canvas
from copilot.schemas import ActionResult, Stroke

Rect = tuple[int, int, int, int]


def stroke_points(s: Stroke, n: int = 48) -> list[tuple[float, float]]:
    """Points in 0-1000 space. Circles and ellipses become closed n-point polylines."""
    if s.points is not None:
        return [tuple(p) for p in s.points]
    if s.circle is not None:
        cx, cy, r = s.circle
        rx = ry = r
    else:
        cx, cy, rx, ry = s.ellipse  # type: ignore[misc]
    pts = [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n)]
    pts.append(pts[0])
    return [(min(1000.0, max(0.0, x)), min(1000.0, max(0.0, y))) for x, y in pts]


def plan_pixels(strokes: list[Stroke], canvas: Rect) -> list[tuple[str, list[tuple[int, int]]]]:
    """[(color, pixel points)] for each stroke, mapped into the canvas with a 5% margin."""
    return [(s.color.lower(), [to_canvas(x, y, canvas) for x, y in stroke_points(s)]) for s in strokes]


def draw(strokes: list[Stroke], canvas: Rect, drag: Callable[[list[tuple[int, int]]], None],
         set_color: Callable[[str], bool], select_tool: Callable[[], bool]) -> ActionResult:
    """Draw every stroke. set_color/select_tool are app-specific helpers (Paint by default)."""
    tool_ok = select_tool()
    current = None
    colour_failures = 0
    for color, pts in plan_pixels(strokes, canvas):
        if color != current:
            if set_color(color):
                current = color
            else:
                colour_failures += 1
        drag(pts)
        time.sleep(0.05)
    note = []
    if not tool_ok:
        note.append("could not select the brush/pencil; drew with the current tool")
    if colour_failures:
        note.append(f"could not set the colour {colour_failures} time(s)")
    return ActionResult(ok=True, method_used="mouse-drag", detail="; ".join(note) or f"{len(strokes)} strokes drawn")


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
