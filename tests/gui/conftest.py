import subprocess
import sys
import time
import uuid

import pytest

pytestmark = pytest.mark.gui
if sys.platform != "win32":
    collect_ignore_glob = ["test_*.py"]

WM_CLOSE = 0x0010


def _wait(check, timeout_s: float):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        got = check()
        if got:
            return got
        time.sleep(0.1)
    return None


def _walk(root, depth: int = 14) -> list:
    import uiautomation as auto

    try:
        return [c for c, _ in auto.WalkControl(root, maxDepth=depth)] if root else []
    except Exception:
        return []  # the window closed or changed while we looked


def _focus_own_document(hwnd: int, stem: str) -> bool:
    """Put the keyboard in the test's own, still empty document. True only when that is confirmed.

    Notepad shows a new file's name in the title while the keyboard is still in the tab it restored, so the
    title alone does not say where typed text goes.
    """
    import uiautomation as auto

    from copilot.desktop import win32
    from copilot.desktop.uia_reader import focused_node

    doc = next((c for c in _walk(auto.ControlFromHandle(hwnd), 4)
                if c.ControlTypeName in ("DocumentControl", "EditControl") and not c.IsOffscreen), None)
    if doc is None:
        return False
    doc.SetFocus()
    time.sleep(0.3)
    focus = focused_node()
    if focus is None or focus.control_type not in ("Document", "Edit"):
        return False
    pattern = focus.control.GetPattern(auto.PatternId.TextPattern)
    return (pattern is not None and pattern.DocumentRange.GetText(-1).strip() == ""
            and auto.ControlsAreSame(focus.control, doc)
            and win32.root(win32.foreground()) == hwnd and stem in win32.title(hwnd))


def _close_own_tab(hwnd: int, stem: str) -> bool:
    """Close the test's tab with File > Close tab, without saving and without any key presses."""
    import uiautomation as auto

    from copilot.desktop import win32

    def named(root, *starts):
        return next((c for c in _walk(root) if c.ControlTypeName in ("MenuItemControl", "ButtonControl")
                     and c.Name.replace("’", "'").lower().startswith(starts)), None)

    def popups():
        return [w for w in auto.GetRootControl().GetChildren() if w.ProcessId == win32.pid_of(hwnd)]

    if stem not in win32.title(hwnd):
        return False
    file_menu = next((c for c in _walk(auto.ControlFromHandle(hwnd))
                      if c.ControlTypeName == "MenuItemControl" and c.Name == "File"), None)
    if file_menu is None:
        return False
    file_menu.GetPattern(auto.PatternId.ExpandCollapsePattern).Expand()
    item = _wait(lambda: next((i for p in popups() if (i := named(p, "close tab"))), None), 4)
    if item is None or stem not in win32.title(hwnd):
        return False
    item.GetInvokePattern().Invoke()

    def gone() -> bool:
        if stem not in win32.title(hwnd):
            return True
        button = named(auto.ControlFromHandle(hwnd), "don't save")
        if button:
            button.GetInvokePattern().Invoke()
        return False

    return bool(_wait(gone, 8))


@pytest.fixture
def notepad(tmp_path):
    """Open a throwaway file in Notepad and yield the window's hwnd.

    Windows 11 Notepad restores the user's own unsaved tabs. No test types until the keyboard is confirmed to be
    in the throwaway file, and Notepad is never killed.
    """
    import uiautomation as auto

    from copilot.desktop import win32

    def windows():
        return [w for w in win32.app_windows() if "notepad" in w.process.lower()]

    already_open = bool(windows())
    path = tmp_path / f"copilot-gui-{uuid.uuid4().hex[:8]}.txt"
    path.write_text("", encoding="utf-8")
    subprocess.Popen(["notepad.exe", str(path)])
    win = _wait(lambda: next((w for w in windows() if path.stem in w.title), None), 20)
    assert win, "Notepad did not show the test's own file"
    hwnd = win.hwnd
    try:
        win32.bring_to_front(hwnd)
        with auto.UIAutomationInitializerInThread():
            ready = _wait(lambda: _focus_own_document(hwnd, path.stem), 10)
        assert ready, "the keyboard is not in the test's own file; not typing anywhere else"
        yield hwnd
    finally:
        with auto.UIAutomationInitializerInThread():
            closed = _close_own_tab(hwnd, path.stem)
        if not already_open and win32.title(hwnd):
            win32.user32.PostMessageW(win32.wt.HWND(hwnd), WM_CLOSE, 0, 0)  # Notepad keeps the user's session
            _wait(lambda: not windows(), 5)
    assert closed, f"could not close the test's Notepad tab {path.name}; close it by hand"
