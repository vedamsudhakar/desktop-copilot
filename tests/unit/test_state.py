import time
from types import SimpleNamespace

from copilot.config import settings
from copilot.desktop import winevents as we
from copilot.desktop.state import ScreenStateStore, matches, rank
from copilot.schemas import Condition, ScreenState
from tests.unit.fakes import FakePlatform, FakeWin, node


def make(**kw):
    p = FakePlatform(**kw)
    out = []
    return p, ScreenStateStore(p, out.append, settings.monitor), out


def raw(event, hwnd):
    return we.RawEvent(event, hwnd, 0, 0, time.time())


def test_rank_puts_interactive_first_and_drops_noise():
    nodes = [node("", "Pane", depth=0), node("Title", "Text", depth=1), node("Save", "Button", depth=3),
             node("x", "Button", rect=(0, 0, 0, 0))]
    names = [n.name for n in rank(nodes)]
    assert names == ["Save", "Title"]


def test_refresh_and_snapshot():
    p, s, _ = make(windows={1: FakeWin(1, title="Untitled - Paint", process="mspaint.exe")},
                   trees={1: [node("Brushes", patterns=["Invoke"]), node("Canvas", "Pane", rect=(0, 100, 800, 600))]})
    s.refresh()
    snap = s.snapshot()
    assert isinstance(snap, ScreenState)
    assert snap.foreground.process == "mspaint.exe"
    assert [e.id for e in snap.elements] == ["e1", "e2"]
    assert snap.elements[0].name == "Brushes"
    assert snap.dpi_scale == 1.25
    assert s.element("e1").name == "Brushes"


def test_elements_capped_at_max():
    p, s, _ = make(trees={1: [node(f"b{i}") for i in range(100)]})
    s.refresh()
    assert len(s.snapshot().elements) == settings.monitor.max_elements


def test_password_value_never_in_snapshot():
    p, s, _ = make(trees={1: [node("Password", "Edit", value="hunter2", is_password=True)]})
    s.refresh()
    assert s.snapshot().elements[0].value is None


def test_events_published_and_history_trimmed():
    p, s, out = make(windows={5: FakeWin(5, title="Notepad", process="notepad.exe")})
    s.handle_raw(raw(we.EVENT_OBJECT_SHOW, 5))
    s.handle_raw(raw(we.EVENT_OBJECT_SHOW, 5))  # same window again: only once
    s.handle_raw(raw(we.EVENT_SYSTEM_FOREGROUND, 5))
    types = [m.type for m in out]
    assert types == ["event.window_opened", "event.foreground_changed"]
    for i in range(50):
        s._emit("event.region_changed", rect=[0, 0, 1, 1])
    assert len(s.snapshot().recent_events) == settings.monitor.recent_events_max


def test_toast_becomes_notification():
    p, s, out = make(windows={9: FakeWin(9, title="Download complete", process="ShellExperienceHost.exe",
                                          class_name="Windows.UI.Core.CoreWindow")})
    s.handle_raw(raw(we.EVENT_OBJECT_SHOW, 9))
    assert out[-1].type == "event.notification"


def test_debounce():
    p, s, _ = make()
    s.handle_raw(raw(we.EVENT_OBJECT_NAMECHANGE, 1))
    assert not s.due()
    time.sleep(settings.monitor.debounce_ms / 1000 + 0.02)
    assert s.due()
    s.refresh()
    assert not s.due()


def test_light_events_only_for_foreground():
    p, s, out = make(trees={1: []})
    s.refresh()
    s.handle_raw(raw(we.EVENT_OBJECT_FOCUS, 1))
    s.handle_raw(raw(we.EVENT_OBJECT_FOCUS, 2))
    assert [m.data["hwnd"] for m in out if m.type == "event.focus_changed"] == [1]


def test_matches():
    nodes = [node("Status", "Text", value="Completed - 1.8 GB")]
    assert matches(Condition(text_contains="completed"), "Downloads", "chrome.exe", nodes)
    assert not matches(Condition(text_contains="completed", process="msedge.exe"), "", "chrome.exe", nodes)
    assert matches(Condition(window_title_contains="paint"), "Untitled - Paint", "x", [])
    assert matches(Condition(element_name="stat"), "", "", nodes)


def test_watch_fires_once_on_change():
    p, s, out = make(trees={1: [node("Status", "Text", value="Downloading 40%")]})
    s.refresh()
    wid = s.add_watch(Condition(text_contains="Completed"), "Your download finished")
    assert not [m for m in out if m.type == "event.watch_fired"]
    p.trees[1] = [node("Status", "Text", value="Completed")]
    s.refresh()
    fired = [m for m in out if m.type == "event.watch_fired"]
    assert len(fired) == 1 and fired[0].data == {"watch_id": wid, "message": "Your download finished"}
    s.refresh()
    assert len([m for m in out if m.type == "event.watch_fired"]) == 1


def test_watch_in_background_window():
    p, s, out = make(windows={1: FakeWin(1, title="Code"), 2: FakeWin(2, title="Downloads", process="chrome.exe")},
                     trees={1: [], 2: [node("Status", "Text", value="Completed")]})
    s.refresh()
    s.add_watch(Condition(text_contains="Completed", process="chrome.exe"), "done")
    s.check_background()
    assert out[-1].type == "event.watch_fired"


def test_id_for_extra_nodes():
    p, s, _ = make(trees={1: [node("a")]})
    s.refresh()
    extra = node("deep")
    eid = s.id_for(extra)
    assert eid == "e2" and s.element(eid) is extra and s.id_for(extra) == "e2"
