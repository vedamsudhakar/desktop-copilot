"""The bubble must close without crashing the process (Tk freed on its own thread)."""
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]

SHOW_AND_CLOSE = """
import time
from copilot.voice.bubble import Bubble
b = Bubble(captions=True).start()
b.set_state("listening")
b.set_caption("test")
time.sleep(1.5)
b.close()
print("closed, thread alive:", b._thread.is_alive())
"""


def test_bubble_closes_cleanly() -> None:
    r = subprocess.run([sys.executable, "-c", SHOW_AND_CLOSE], cwd=ROOT, capture_output=True, text=True, timeout=30)
    out = r.stdout + r.stderr
    assert "Tcl_AsyncDelete" not in out, out
    assert "closed, thread alive: False" in out, out
    assert r.returncode == 0, out
