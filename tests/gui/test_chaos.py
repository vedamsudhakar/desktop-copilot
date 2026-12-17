"""Step 6.3 drills that can be automated. The rest are manual: docs/notes/drills.md.

Run with nothing else running:  pytest tests/gui/test_chaos.py -m gui
"""
import json
import subprocess
import sys
import time

import pytest

from copilot.config import ROOT

pytestmark = pytest.mark.gui


def started_pids(name: str) -> list[int]:
    path = ROOT / "logs" / "supervisor.jsonl"
    pids = []
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("msg") == "started" and r.get("data", {}).get("process") == name:
            pids.append(r["data"]["pid"])
    return pids


@pytest.fixture
def supervisor():
    log = ROOT / "logs" / "supervisor.jsonl"
    if log.exists():
        log.unlink()
    p = subprocess.Popen([sys.executable, "-m", "copilot.supervisor", "--no-tray"], cwd=ROOT)
    time.sleep(20)  # voice loads its models
    yield p
    p.terminate()
    p.wait(15)


@pytest.mark.parametrize("name", ["desktop", "agent", "voice"])
def test_killed_process_comes_back(supervisor, name):
    first = started_pids(name)[-1]
    subprocess.run(["taskkill", "/F", "/PID", str(first)], capture_output=True)
    deadline = time.time() + 40
    while time.time() < deadline:
        pids = started_pids(name)
        if pids[-1] != first:
            return
        time.sleep(1)
    pytest.fail(f"{name} was not restarted")
