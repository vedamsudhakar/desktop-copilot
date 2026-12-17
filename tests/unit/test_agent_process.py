"""End-to-end test of the agent process loop with a fake brain and a fake desktop (no Windows, no Claude)."""
import asyncio
import socket
import threading
from pathlib import Path

import pytest

from copilot import bus, config
from copilot.agent import __main__ as agent_main
from copilot.agent.brain import TextDelta, ToolCall, TurnDone


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeBrain:
    def __init__(self, rt):
        self.rt = rt
        self.cancelled = 0

    async def start(self):
        pass

    async def turn(self, text, turn_id):
        if "slow" in text:
            yield TextDelta("Working on it. ")
            await asyncio.sleep(5)
        if "click send" in text:
            yield ToolCall("click", {"element_id": "e1"})
            out = await self.rt.run_tool("click", {"element_id": "e1"})
            yield TextDelta("Sent." if not out.is_error else "Not sent.")
        else:
            yield TextDelta("Opening Paint now. ")
            yield TextDelta("Done.")
        yield TurnDone(ms=1)

    async def cancel(self):
        self.cancelled += 1

    async def close(self):
        pass


def fake_desktop(port, stop):
    r = bus.rep(port)
    while not stop.is_set():
        try:
            m = bus.recv(r, 0.2)
        except bus.BusTimeout:
            continue
        name = m.type.removeprefix("req.")
        if name == "get_screen_state":
            data = {"foreground": {"process": "OUTLOOK.EXE", "title": "RE: hi", "hwnd": 1, "pid": 1, "rect": [0, 0, 1, 1]},
                    "elements": [{"id": "e1", "name": "Send"}], "recent_events": []}
        else:
            data = {"ok": True, "target": "Send"}
        bus.send(r, bus.make(f"resp.{name}", "desktop", **data))
    r.close()


@pytest.fixture
def agent(tmp_path: Path, monkeypatch):
    text = config.DEFAULT_PATH.read_text(encoding="utf-8")
    for key in ("heartbeat_pull", "desktop_pub", "desktop_rep", "agent_pull", "agent_pub", "control_pub"):
        line = next(l for l in text.splitlines() if l.startswith(key))
        text = text.replace(line, f"{key} = {free_port()}")
    text = text.replace("confirm_timeout_s = 10", "confirm_timeout_s = 2")
    p = tmp_path / "c.toml"
    p.write_text(text, encoding="utf-8")
    cfg = config.load(p)
    monkeypatch.setattr(agent_main, "settings", cfg)
    monkeypatch.setattr(agent_main, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(agent_main, "make_brain", lambda rt: FakeBrain(rt))
    stop = threading.Event()
    threading.Thread(target=fake_desktop, args=(cfg.ports.desktop_rep, stop), daemon=True).start()
    yield cfg
    stop.set()


def test_turns_speech_cancel_confirm_and_alerts(agent):
    cfg = agent

    async def go():
        a = agent_main.Agent()
        runner = asyncio.create_task(a.run())
        push = bus.push(cfg.ports.agent_pull)
        sub = bus.sub(cfg.ports.agent_pub, ("out.speak",))
        events = bus.pub(cfg.ports.desktop_pub)
        await asyncio.sleep(0.5)

        async def speech(n, timeout=4):
            got = []
            end = asyncio.get_running_loop().time() + timeout
            while len(got) < n and asyncio.get_running_loop().time() < end:
                try:
                    got.append(await asyncio.to_thread(bus.recv, sub, 0.2))
                except bus.BusTimeout:
                    pass
            return got

        def cmd(text, tid):
            bus.send(push, bus.make("cmd.user_text", "test", text=text, turn_id=tid, source="typed"))

        cmd("open paint", "t1")
        out = await speech(2)
        assert [m.data["text"] for m in out] == ["Opening Paint now.", "Done."]
        assert out[-1].data["final"] and out[-1].data["turn_id"] == "t1"

        cmd("slow job", "t2")
        await speech(1)
        cmd("open paint", "t3")             # a new command cancels the slow one
        out = await speech(2)
        assert out[-1].data["turn_id"] == "t3" and a.brain.cancelled >= 1

        cmd("click send", "t4")             # safety asks first
        out = await speech(1)
        assert out[0].data["listen_after"] and "send" in out[0].data["text"].lower()
        cmd("yes", "t5")                    # consumed as the answer, not a new turn
        out = await speech(1)
        assert out[0].data["text"] == "Sent." and out[0].data["turn_id"] == "t4"

        bus.send(events, bus.make("event.watch_fired", "desktop", watch_id="w1", message="Your download finished"))
        out = await speech(1)
        assert out[0].data["text"] == "Your download finished"

        runner.cancel()
        for s in (push, sub, events):
            s.close()

    asyncio.run(go())
