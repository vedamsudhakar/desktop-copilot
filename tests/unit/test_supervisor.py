import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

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


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_children_die_with_killed_supervisor(tmp_path: Path) -> None:
    import win32api
    import win32event

    make_cfg(tmp_path)
    toml = tmp_path / "c.toml"  # this child sends no heartbeat, so allow plenty of time before a restart
    toml.write_text(toml.read_text(encoding="utf-8").replace("heartbeat_interval_s = 0.2", "heartbeat_interval_s = 20"),
                    encoding="utf-8")
    pid_file = tmp_path / "child.pid"
    child = f"import os, pathlib, time; pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(60)"
    code = (
        f"import sys; sys.path.insert(0, {str(config.ROOT)!r})\n"
        "import pathlib\n"
        "from copilot import config\n"
        "from copilot.supervisor import Child, Supervisor\n"
        f"cfg = config.load(pathlib.Path({str(toml)!r}))\n"
        f"Supervisor([Child('c', [sys.executable, '-c', {child!r}])], cfg).run()\n"
    )
    sup = subprocess.Popen([sys.executable, "-c", code])
    handle = None
    try:
        end = time.monotonic() + 15
        while time.monotonic() < end and not (pid_file.exists() and pid_file.read_text()):
            time.sleep(0.05)
        handle = win32api.OpenProcess(0x100000 | 0x0001, False, int(pid_file.read_text()))  # SYNCHRONIZE | TERMINATE
        sup.kill()
        assert win32event.WaitForSingleObject(handle, 5000) == win32event.WAIT_OBJECT_0
    finally:
        sup.kill()
        if handle and win32event.WaitForSingleObject(handle, 0) != win32event.WAIT_OBJECT_0:
            win32api.TerminateProcess(handle, 1)
