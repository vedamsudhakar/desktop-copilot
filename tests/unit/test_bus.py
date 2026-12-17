import socket
import threading
import time

import pytest

from copilot import bus


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_pub_sub_with_prefix() -> None:
    port = free_port()
    p = bus.pub(port)
    s_events = bus.sub(port, ("event.",))
    s_all = bus.sub(port)
    time.sleep(0.3)  # slow-joiner
    bus.send(p, bus.make("out.status", "agent", state="idle"))
    bus.send(p, bus.make("event.window_opened", "desktop", title="Paint"))
    got = bus.recv(s_events, 2)
    assert got.type == "event.window_opened" and got.data["title"] == "Paint"
    assert bus.recv(s_all, 2).type == "out.status"
    with pytest.raises(bus.BusTimeout):
        bus.recv(s_events, 0.2)
    for x in (p, s_events, s_all):
        x.close()


def test_req_rep_and_timeout_recovery() -> None:
    port = free_port()
    r = bus.rep(port)
    q = bus.req(port)

    def server(n: int) -> None:
        for _ in range(n):
            m = bus.recv(r, 3)
            bus.send(r, bus.make("resp.get_screen_state", "desktop", echo=m.type))

    # first request: nobody answers in time
    with pytest.raises(bus.BusTimeout):
        bus.request(q, bus.make("req.get_screen_state", "agent"), 0.2)
    t = threading.Thread(target=server, args=(2,))
    t.start()
    # the stale request is answered first; REQ_CORRELATE drops that reply
    out = bus.request(q, bus.make("req.get_screen_state", "agent"), 3)
    assert out.type == "resp.get_screen_state"
    t.join(3)
    q.close(); r.close()


def test_push_pull_and_bad_message() -> None:
    port = free_port()
    pl = bus.pull(port)
    ps = bus.push(port)
    bus.send(ps, bus.make("cmd.user_text", "voice", text="open paint", turn_id="t1", source="voice"))
    assert bus.recv(pl, 2).data["text"] == "open paint"
    ps.send(b'{"type":"nonsense","source":"x"}')
    with pytest.raises(bus.BadMessage):
        bus.recv(pl, 2)
    ps.send(b"not json")
    with pytest.raises(bus.BadMessage):
        bus.recv(pl, 2)
    ps.close(); pl.close()
