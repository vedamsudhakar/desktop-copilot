import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.gui
if sys.platform != "win32":
    collect_ignore_glob = ["test_*.py"]


@pytest.fixture
def notepad():
    """Start Notepad, yield its hwnd, close it without saving."""
    from copilot.desktop import win32

    before = {w.hwnd for w in win32.app_windows()}
    proc = subprocess.Popen(["notepad.exe"])
    hwnd = 0
    for _ in range(40):
        time.sleep(0.25)
        new = [w for w in win32.app_windows() if w.hwnd not in before and "notepad" in w.process.lower()]
        if new:
            hwnd = new[0].hwnd
            break
    assert hwnd, "Notepad window did not appear"
    win32.bring_to_front(hwnd)
    time.sleep(0.5)
    yield hwnd
    subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"], capture_output=True)
