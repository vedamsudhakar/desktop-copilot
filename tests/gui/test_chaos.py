"""Step 6.3 drills that can be automated. The rest are manual: docs/notes/drills.md.

Run with nothing else running:  pytest tests/gui/test_chaos.py -m gui
"""
import json
import socket
import subprocess
import sys
import time

import pytest

from copilot.config import ROOT, settings

pytestmark = pytest.mark.gui


LOG = ROOT / "logs" / "supervisor.jsonl"


def busy_ports() -> list[int]:
    busy = []
    for port in settings.ports.model_dump().values():
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                busy.append(port)
    return busy


def started_pids(name: str, offset: int) -> list[int]:
    """Pids the supervisor logged for a process since this test began."""
    pids = []
    for line in LOG.read_bytes()[offset:].decode("utf-8").splitlines():
        r = json.loads(line)
        if r.get("msg") == "started" and r.get("data", {}).get("process") == name:
            pids.append(r["data"]["pid"])
    return pids


@pytest.fixture
def supervisor():
    """Start the copilot; yield where its log begins. The log is kept: Windows cannot delete an open file."""
    busy = busy_ports()
    assert not busy, f"ports {busy} are in use: quit the running copilot first"
    offset = LOG.stat().st_size if LOG.exists() else 0
    p = subprocess.Popen([sys.executable, "-m", "copilot.supervisor", "--no-tray"], cwd=ROOT)
    try:
        time.sleep(20)  # voice loads its models
        yield offset
    finally:
        p.terminate()
        p.wait(15)
        end = time.time() + 15
        while busy_ports() and time.time() < end:
            time.sleep(0.5)
    assert not busy_ports(), "copilot processes outlived the supervisor"


@pytest.mark.parametrize("name", ["desktop", "agent", "voice"])
def test_killed_process_comes_back(supervisor, name):
    starts = started_pids(name, supervisor)
    assert len(starts) == 1, f"{name} restarted by itself: {starts}"
    first = starts[0]
    subprocess.run(["taskkill", "/F", "/PID", str(first)], capture_output=True)
    deadline = time.time() + 40
    while time.time() < deadline:
        pids = started_pids(name, supervisor)
        if pids[-1] != first:
            return
        time.sleep(1)
    pytest.fail(f"{name} was not restarted")
