"""Step 3.2: act on an element through UI Automation patterns, falling back to the mouse/keyboard."""
from __future__ import annotations

import time
from typing import Any, Callable

from copilot.desktop.actions import input as inp
from copilot.desktop.uia_reader import Node
from copilot.schemas import ActionResult


def center(rect: tuple[int, int, int, int]) -> tuple[int, int]:
    l, t, r, b = rect
    return ((l + r) // 2, (t + b) // 2)


def _try(fn: Callable[[], Any]) -> bool:
    try:
        fn()
        return True
    except Exception:
        return False


def click(node: Node, double: bool = False) -> ActionResult:
    c = node.control
    if not node.enabled:
        return ActionResult(ok=False, detail=f"'{node.name}' is disabled", target=node.name)
    if not double and c is not None:
        for pattern, method in (("Invoke", lambda: c.GetInvokePattern().Invoke()),
                                ("Toggle", lambda: c.GetTogglePattern().Toggle()),
                                ("SelectionItem", lambda: c.GetSelectionItemPattern().Select()),
                                ("ExpandCollapse", lambda: _expand_or_collapse(c))):
            if pattern in node.patterns and _try(method):
                return ActionResult(ok=True, method_used=f"uia:{pattern}", target=node.name)
    if node.rect[2] <= node.rect[0] or node.rect[3] <= node.rect[1]:
        return ActionResult(ok=False, detail="element has no on-screen area", target=node.name)
    inp.click(*center(node.rect), double=double)
    return ActionResult(ok=True, method_used="mouse", target=node.name)


def _expand_or_collapse(c: Any) -> None:
    p = c.GetExpandCollapsePattern()
    # ExpandCollapseState: 0 collapsed, 1 expanded, 2 partially, 3 leaf
    p.Collapse() if p.ExpandCollapseState == 1 else p.Expand()


def set_text(node: Node, text: str, submit: bool = False) -> ActionResult:
    if node.is_password:
        return ActionResult(ok=False, detail="refusing to type into a password field", target=node.name)
    c = node.control
    method = ""
    if "Value" in node.patterns and c is not None and _try(lambda: c.GetValuePattern().SetValue(text)):
        method = "uia:Value"
    else:
        if c is not None and _try(lambda: c.SetFocus()):
            pass
        else:
            inp.click(*center(node.rect))
        time.sleep(0.05)
        inp.key_combo("ctrl+a")
        inp.type_unicode(text)
        method = "keyboard"
    if submit:
        time.sleep(0.05)
        inp.key_combo("enter")
    return ActionResult(ok=True, method_used=method, target=node.name)


def read_back(node: Node) -> str | None:
    """Current value of an edit box, for verifying set_text."""
    try:
        return node.control.GetValuePattern().Value if node.control is not None else None
    except Exception:
        return None


FULL_TEXT_MAX = 200_000   # characters; enough for a long document or a book chapter


def full_text(node: Node) -> str | None:
    """The whole text of an edit box or document (not just what is visible, and not cut at 200 characters).
    Tries the Value pattern, then the Text pattern. None if the element has neither, or for password fields."""
    if node.is_password or node.control is None:
        return None
    c = node.control
    for get in (lambda: c.GetValuePattern().Value, lambda: c.GetTextPattern().DocumentRange.GetText(-1)):
        try:
            text = get()
        except Exception:
            continue
        if isinstance(text, str) and text.strip():
            return text[:FULL_TEXT_MAX]
    return None
