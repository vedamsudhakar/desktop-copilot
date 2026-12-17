"""Ctrl+C and the tray's Quit must stop the supervisor and every child. Uses dummy children and free ports."""
import subprocess
import sys
import time
from pathlib import Path

import pytest

from copilot import config
from tests.unit.test_supervisor import make_cfg

pytestmark = pytest.mark.gui

CTRL_C = """
import ctypes, sys, time
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.FreeConsole()
assert k.AttachConsole(int(sys.argv[1])), ctypes.get_last_error()
k.SetConsoleCtrlHandler(None, True)
assert k.GenerateConsoleCtrlEvent(0, 0), ctypes.get_last_error()
time.sleep(0.5)
"""

SUPERVISOR = """
import ctypes, pathlib, sys, threading
ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)  # some shells start programs with Ctrl+C ignored
root, toml, pids, how = sys.argv[1:5]
sys.argv[1:] = ["--no-tray"] if how == "ctrl_c_no_tray" else []
sys.path.insert(0, root)
from copilot import config, supervisor, tray
supervisor.settings = config.load(pathlib.Path(toml))
child = f"import os, pathlib, time; (pathlib.Path({pids!r}) / str(os.getpid())).touch(); time.sleep(60)"
supervisor.default_argv = lambda name: [sys.executable, "-c", child]
if how == "quit":
    class QuitSoon(tray.Tray):
        def __init__(self, control, quit_, *args):
            super().__init__(control, quit_, *args)
            threading.Timer(4, quit_).start()
    tray.Tray = QuitSoon
supervisor.main()
"""


@pytest.mark.parametrize("how", ["ctrl_c", "ctrl_c_no_tray", "quit"])
def test_stops_everything(tmp_path: Path, how: str) -> None:
    import win32api
    import win32event

    make_cfg(tmp_path)
    toml = tmp_path / "c.toml"  # the dummy children send no heartbeat
    toml.write_text(toml.read_text(encoding="utf-8").replace("heartbeat_interval_s = 0.2", "heartbeat_interval_s = 20"),
                    encoding="utf-8")
    pids = tmp_path / "pids"
    pids.mkdir()
    sup = subprocess.Popen([sys.executable, "-c", SUPERVISOR, str(config.ROOT), str(toml), str(pids), how],
                           creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        end = time.monotonic() + 15
        while len(list(pids.iterdir())) < 3 and time.monotonic() < end:
            time.sleep(0.1)
        time.sleep(1.5)  # let the tray icon appear
        if how != "quit":
            subprocess.run([sys.executable, "-c", CTRL_C, str(sup.pid)], check=True, timeout=10,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            sup.wait(12)
        except subprocess.TimeoutExpired:
            pytest.fail("the supervisor is still running")
        started = [int(p.name) for p in pids.iterdir()]
        assert len(started) >= 3
        for pid in started:
            try:
                handle = win32api.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
            except Exception:
                continue  # already gone
            assert win32event.WaitForSingleObject(handle, 3000) == win32event.WAIT_OBJECT_0
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(sup.pid)], capture_output=True)
