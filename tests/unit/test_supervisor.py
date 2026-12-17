import socket
import sys
import time
from pathlib import Path

from copilot import config
from copilot.supervisor import Child, Supervisor


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_cfg(tmp_path: Path) -> config.Settings:
    text = config.DEFAULT_PATH.read_text(encoding="utf-8")
    text = text.replace("heartbeat_pull = 7700", f"heartbeat_pull = {free_port()}")
    text = text.replace("control_pub = 7705", f"control_pub = {free_port()}")
    text = text.replace("heartbeat_interval_s = 2.0", "heartbeat_interval_s = 0.2")
    text = text.replace("backoff_start_s = 1.0", "backoff_start_s = 0.1")
    p = tmp_path / "c.toml"
    p.write_text(text, encoding="utf-8")
    return config.load(p)


def run_for(sup: Supervisor, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        sup.tick(0.05)


def test_restarts_crashing_child(tmp_path: Path) -> None:
    cfg = make_cfg(tmp_path)
    crash = Child("crasher", [sys.executable, "-c", "import time; time.sleep(0.2); raise SystemExit(3)"])
    sup = Supervisor([crash], cfg)
    try:
        run_for(sup, 2.0)
        assert crash.restarts >= 2
        assert any(h.startswith("restart:exit:3") for h in crash.history)
    finally:
        sup.shutdown()


def test_restarts_silent_child(tmp_path: Path) -> None:
    cfg = make_cfg(tmp_path)
    silent = Child("silent", [sys.executable, "-c", "import time; time.sleep(30)"])
    sup = Supervisor([silent], cfg)
    try:
        run_for(sup, 1.5)  # limit = 0.2 s x 3 missed = 0.6 s
        assert "restart:heartbeat" in silent.history
    finally:
        sup.shutdown()


def test_healthy_child_kept(tmp_path: Path) -> None:
    cfg = make_cfg(tmp_path)
    port = cfg.ports.heartbeat_pull
    code = (
        "import sys, time; sys.path.insert(0, %r)\n"
        "from copilot import bus\n"
        "hb = bus.Heartbeat('good', %d, 0.1).start()\n"
        "time.sleep(30)\n"
    ) % (str(config.ROOT), port)
    good = Child("good", [sys.executable, "-c", code])
    sup = Supervisor([good], cfg)
    try:
        run_for(sup, 2.0)
        assert good.restarts == 0
    finally:
        sup.shutdown()
