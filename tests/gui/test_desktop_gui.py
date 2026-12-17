"""Windows-only checks for Steps 2.1, 2.2, 3.1, 3.2. Run: pytest tests/gui -m gui"""
import time

import pytest

pytestmark = pytest.mark.gui


def test_winevents_sees_foreground_change(notepad):
    from copilot.desktop import winevents as we

    t = we.WinEventThread().start()
    try:
        from copilot.desktop import win32
        others = [w for w in win32.app_windows() if w.hwnd != notepad]
        win32.bring_to_front(others[0].hwnd if others else notepad)
        time.sleep(0.3)
        win32.bring_to_front(notepad)
        deadline = time.time() + 2
        seen = False
        while time.time() < deadline and not seen:
            try:
                e = t.events.get(timeout=0.2)
                seen = e.event == we.EVENT_SYSTEM_FOREGROUND
            except Exception:
                pass
        assert seen
    finally:
        t.stop()


def test_uia_reader_finds_notepad_parts(notepad):
    import uiautomation as auto
    from copilot.desktop.uia_reader import read_window

    with auto.UIAutomationInitializerInThread():
        t0 = time.perf_counter()
        nodes, complete = read_window(notepad)
        ms = (time.perf_counter() - t0) * 1000
    types = {n.control_type for n in nodes}
    names = {n.name for n in nodes}
    assert "Document" in types or "Edit" in types
    assert "File" in names
    assert complete and ms < 1500


@pytest.mark.parametrize("text", [
    "hello తెలుగు",
    "abcdefghi తెలుగు xyz 😀",  # Notepad pauses after an unknown word, which used to garble what followed
    ("hello తెలుగు quick brown fox 123, " * 3).strip(),
    "first line\nsecond line",
])
def test_type_unicode_into_notepad(notepad, text):
    import uiautomation as auto
    from copilot.desktop.actions import input as inp
    from copilot.desktop.uia_reader import read_window

    inp.type_unicode(text)
    time.sleep(0.3)
    with auto.UIAutomationInitializerInThread():
        nodes, _ = read_window(notepad)
        doc = [n for n in nodes if n.control_type in ("Document", "Edit")][0]
        value = doc.control.GetPattern(auto.PatternId.TextPattern).DocumentRange.GetText(-1)
    assert value.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") == text


def test_click_file_menu_by_name(notepad):
    import uiautomation as auto
    from copilot.desktop.actions import uia_actions
    from copilot.desktop.uia_reader import read_window

    with auto.UIAutomationInitializerInThread():
        nodes, _ = read_window(notepad)
        file_menu = next(n for n in nodes if n.name == "File" and n.control_type in ("MenuItem", "Button"))
        res = uia_actions.click(file_menu)
    assert res.ok
    from copilot.desktop.actions import input as inp
    inp.key_combo("esc")
