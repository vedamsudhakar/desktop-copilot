"""Step 2.2: read a window's UI Automation tree into Nodes. Must run on a thread with UIA initialised."""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from typing import Any

INTERACTIVE = frozenset({
    "ButtonControl", "CheckBoxControl", "ComboBoxControl", "EditControl", "HyperlinkControl",
    "ListItemControl", "MenuItemControl", "RadioButtonControl", "SliderControl", "SpinnerControl",
    "SplitButtonControl", "TabItemControl", "TreeItemControl", "DocumentControl", "DataItemControl",
})
NAMED_CONTAINERS = frozenset({"PaneControl", "WindowControl", "ListControl", "TreeControl", "TabControl",
                              "MenuBarControl", "ToolBarControl", "GroupControl", "TextControl", "ImageControl"})
PATTERNS = ("InvokePattern", "ValuePattern", "TogglePattern", "SelectionItemPattern",
            "ExpandCollapsePattern", "ScrollPattern", "TextPattern")


@dataclass
class Node:
    """One UIA element plus a live handle (control) used by actions. control is None in tests."""
    name: str
    control_type: str          # e.g. "Button" (the "Control" suffix removed)
    automation_id: str
    class_name: str
    rect: tuple[int, int, int, int]
    enabled: bool
    offscreen: bool
    is_password: bool
    value: str | None
    patterns: list[str]
    depth: int
    control: Any = field(default=None, repr=False, compare=False)

    @property
    def interactive(self) -> bool:
        return f"{self.control_type}Control" in INTERACTIVE or bool(set(self.patterns) & {"InvokePattern", "ValuePattern", "TogglePattern"})

    @property
    def area(self) -> int:
        l, t, r, b = self.rect
        return max(0, r - l) * max(0, b - t)


def _value(ctrl: Any, is_password: bool, max_chars: int) -> str | None:
    if is_password:
        return None
    try:
        p = ctrl.GetValuePattern()
        v = p.Value if p else None
    except Exception:
        return None
    return v[:max_chars] if isinstance(v, str) else None


def _patterns(ctrl: Any, auto: Any) -> list[str]:
    out = []
    for name in PATTERNS:
        try:
            if ctrl.GetPattern(getattr(auto.PatternId, name)):
                out.append(name.removesuffix("Pattern"))
        except Exception:
            pass
    return out


def node_from_control(ctrl: Any, depth: int, auto: Any, max_chars: int = 200, with_patterns: bool = True) -> Node:
    r = ctrl.BoundingRectangle
    ctype = ctrl.ControlTypeName.removesuffix("Control")
    is_pw = bool(getattr(ctrl, "IsPassword", False))
    interactive_type = ctrl.ControlTypeName in INTERACTIVE
    return Node(
        name=ctrl.Name or "",
        control_type=ctype,
        automation_id=ctrl.AutomationId or "",
        class_name=ctrl.ClassName or "",
        rect=(r.left, r.top, r.right, r.bottom),
        enabled=bool(ctrl.IsEnabled),
        offscreen=bool(ctrl.IsOffscreen),
        is_password=is_pw,
        value=_value(ctrl, is_pw, max_chars) if interactive_type else None,
        patterns=_patterns(ctrl, auto) if (with_patterns and interactive_type) else [],
        depth=depth,
        control=ctrl,
    )


# UIA property ids (UIAutomationClient.h). The "is pattern available" ids follow the order of PATTERNS.
_PROPS = (30001, 30003, 30005, 30010, 30011, 30012, 30019, 30022)  # rect, type, name, enabled, id, class, password, offscreen
_PATTERN_AVAILABLE = (30031, 30043, 30041, 30036, 30028, 30034, 30040)
_SCOPE_ELEMENT_AND_CHILDREN = 1 | 2


def _cache_request(ia: Any) -> Any:
    req = ia.CreateCacheRequest()
    req.TreeScope = _SCOPE_ELEMENT_AND_CHILDREN
    req.TreeFilter = ia.RawViewCondition
    for prop in _PROPS + _PATTERN_AVAILABLE:
        req.AddProperty(prop)
    return req


def _node_from_cache(el: Any, depth: int, auto: Any, max_chars: int) -> Node:
    """Build a Node from properties already fetched with the cache request. Only an edit value is read live."""
    ctype = el.CachedControlType
    type_name = auto.ControlTypeNames[ctype]
    ctrl = auto.ControlConstructors[ctype](element=el)
    r = el.CachedBoundingRectangle
    is_pw = bool(el.CachedIsPassword)
    patterns: list[str] = []
    if type_name in INTERACTIVE:
        patterns = [name.removesuffix("Pattern") for name, prop in zip(PATTERNS, _PATTERN_AVAILABLE)
                    if el.GetCachedPropertyValue(prop) is True]
    return Node(
        name=el.CachedName or "",
        control_type=type_name.removesuffix("Control"),
        automation_id=el.CachedAutomationId or "",
        class_name=el.CachedClassName or "",
        rect=(r.left, r.top, r.right, r.bottom),
        enabled=bool(el.CachedIsEnabled),
        offscreen=bool(el.CachedIsOffscreen),
        is_password=is_pw,
        value=_value(ctrl, is_pw, max_chars) if "Value" in patterns else None,
        patterns=patterns,
        depth=depth,
        control=ctrl,
    )


def read_window(hwnd: int, max_depth: int = 6, max_nodes: int = 800, timeout_s: float = 1.5,
                max_chars: int = 200) -> tuple[list[Node], bool]:
    """Return (nodes, complete). Skips offscreen elements. Stops early at max_nodes or timeout.

    Each cross-process call fetches one element's children with all their properties. Asking for every
    property separately took over a second on Windows 11 Notepad, so the timeout cut off its menu bar.
    """
    if sys.platform != "win32":
        return [], True
    import uiautomation as auto

    deadline = time.monotonic() + timeout_s
    ia = auto.uiautomation._AutomationClient.instance().IUIAutomation
    req = _cache_request(ia)
    try:
        top = ia.ElementFromHandleBuildCache(hwnd, req)
    except Exception:
        return [], True  # window closed
    nodes: list[Node] = []
    stack: list[tuple[Any, int]] = [(top, 0)]
    while stack:
        if time.monotonic() > deadline or len(nodes) >= max_nodes:
            return nodes, False
        el, depth = stack.pop()
        try:
            if depth == 0 or not el.CachedIsOffscreen:
                nodes.append(_node_from_cache(el, depth, auto, max_chars))
            if depth >= max_depth:
                continue
            children = (el if depth == 0 else el.BuildUpdatedCache(req)).GetCachedChildren()
            if children:
                stack.extend((children.GetElement(i), depth + 1) for i in reversed(range(children.Length)))
        except Exception:
            continue  # element vanished while walking
    return nodes, True


def focused_node(auto_module: Any = None) -> Node | None:
    if sys.platform != "win32":
        return None
    import uiautomation as auto

    try:
        ctrl = auto.GetFocusedControl()
        return node_from_control(ctrl, 0, auto, with_patterns=False) if ctrl else None
    except Exception:
        return None
