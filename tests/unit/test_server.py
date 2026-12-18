import concurrent.futures as cf
import socket
import threading

from copilot import bus
from copilot.config import settings
from copilot.desktop.server import Handlers, serve
from copilot.desktop.state import ScreenStateStore
from tests.unit.fakes import FakePlatform, FakeWin, node


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_round_trip_and_errors():
    p = FakePlatform(windows={1: FakeWin(1, title="Untitled - Paint", process="mspaint.exe")},
                     trees={1: [node("Brushes", patterns=["Invoke"]), node("Save as", "MenuItem")]})
    store = ScreenStateStore(p, lambda m: None, settings.monitor)
    uia = cf.ThreadPoolExecutor(1)
    h = Handlers(store, uia, settings.monitor, {}, read_deep=lambda hwnd: [node("Deep button")])
    port = free_port()
    stop = threading.Event()
    t = threading.Thread(target=serve, args=(h, port, stop.is_set), daemon=True)
    t.start()
    q = bus.req(port)
    try:
        r = bus.request(q, bus.make("req.get_screen_state", "agent"), 3)
        assert r.type == "resp.get_screen_state" and r.data["foreground"]["title"] == "Untitled - Paint"
        r = bus.request(q, bus.make("req.find_elements", "agent", query="save"), 3)
        assert r.data["elements"][0]["name"] == "Save as"
        r = bus.request(q, bus.make("req.find_elements", "agent", query="deep butt"), 3)
        assert r.data["elements"][0]["name"] == "Deep button"
        r = bus.request(q, bus.make("req.click", "agent", element_id="e99"), 3)
        assert r.data["ok"] is False and "unknown element id" in r.data["detail"]
        r = bus.request(q, bus.make("req.find_elements", "agent"), 3)
        assert r.data["ok"] is False and "bad arguments" in r.data["detail"]
        r = bus.request(q, bus.make("req.speak", "agent", text="hi"), 3)
        assert r.data["ok"] is False and "no tool" in r.data["detail"]
        r = bus.request(q, bus.make("req.watch", "agent", condition={"text_contains": "Done"}, message="m"), 3)
        assert r.data["watch_id"] == "w1"
        r = bus.request(q, bus.make("req.wait_for", "agent", condition={"window_title_contains": "paint"},
                                    timeout_s=1), 3)
        assert r.data["ok"] is True
    finally:
        stop.set()
        q.close()
        t.join(2)
        uia.shutdown()


def test_read_text_returns_whole_document_from_uia():
    import concurrent.futures as cf

    from copilot.desktop.server import Handlers, ToolError
    from copilot.desktop.state import ScreenStateStore

    class Ctrl:
        def GetValuePattern(self):
            raise RuntimeError("no value pattern")

        def GetTextPattern(self):
            return type("TP", (), {"DocumentRange": type("R", (), {"GetText": lambda self, n: "line one\nline two\n" * 300})()})()

    doc = node("Text editor", "Document", patterns=["Text"])
    doc.control = Ctrl()
    pw = node("Password", "Edit", is_password=True)
    p = FakePlatform(windows={1: FakeWin(1, title="notes - Notepad")}, trees={1: [doc, pw]})
    store = ScreenStateStore(p, lambda m: None, settings.monitor)
    store.refresh()
    h = Handlers(store, cf.ThreadPoolExecutor(1), settings.monitor, {}, read_deep=lambda hwnd: [])
    out = h.read_text({"element_id": "e1"})
    assert out["source"] == "uia" and out["chars"] == len("line one\nline two\n") * 300
    try:
        h.read_text({"element_id": "e2"})
        raise AssertionError("password field was read")
    except ToolError:
        pass
