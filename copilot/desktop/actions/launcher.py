"""Step 3.3: open apps by spoken name and bring windows to the front."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from rapidfuzz import fuzz, process

from copilot.desktop import win32
from copilot.desktop.actions import input as inp
from copilot.schemas import ActionResult

# Spoken names that differ from the shortcut name.
ALIASES = {"vs": "visual studio", "vs code": "visual studio code", "code": "visual studio code",
           "browser": "google chrome", "chrome": "google chrome", "word": "word", "excel": "excel",
           "terminal": "terminal", "cmd": "command prompt", "explorer": "file explorer", "files": "file explorer",
           "calculator": "calculator", "settings": "settings"}
BUILTIN_COMMANDS = {"file explorer": "explorer.exe", "settings": "ms-settings:", "calculator": "calc.exe",
                    "command prompt": "cmd.exe", "terminal": "wt.exe", "paint": "mspaint.exe", "notepad": "notepad.exe"}


def start_menu_dirs() -> list[Path]:
    dirs = []
    for env in ("ProgramData", "AppData"):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return dirs


def index_shortcuts(dirs: list[Path] | None = None) -> dict[str, Path]:
    """Lower-case shortcut name -> .lnk path. Uninstallers and help links are skipped."""
    out: dict[str, Path] = {}
    for d in dirs if dirs is not None else start_menu_dirs():
        if not d.exists():
            continue
        for p in d.rglob("*.lnk"):
            name = p.stem.lower()
            if any(w in name for w in ("uninstall", "readme", "help", "documentation", "website")):
                continue
            out.setdefault(name, p)
    return out


def best_match(name: str, apps: dict[str, str], shortcuts: dict[str, Path]) -> tuple[str, str] | None:
    """Return (how, target): ('config'|'builtin'|'shortcut', path or command). Pure, unit-tested."""
    key = name.strip().lower()
    key = ALIASES.get(key, key)
    for k, v in apps.items():
        if k.lower() == key:
            return ("config", v)
    if key in BUILTIN_COMMANDS:
        return ("builtin", BUILTIN_COMMANDS[key])
    if shortcuts:
        hit = process.extractOne(key, list(shortcuts), scorer=fuzz.WRatio, score_cutoff=80)
        if hit:
            return ("shortcut", str(shortcuts[hit[0]]))
    return None


def _start(target: str) -> None:
    if target.endswith(":") or target.endswith(".lnk") or os.path.isfile(target):
        os.startfile(target)  # type: ignore[attr-defined]  (Windows only)
    else:
        subprocess.Popen(target, shell=False, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


def launch(name: str, apps: dict[str, str], wait_window: Callable[[str, float], int],
           shortcuts: dict[str, Path] | None = None) -> ActionResult:
    """wait_window(name, timeout) returns the hwnd of a new/front window matching the name, or 0."""
    if sys.platform != "win32":
        return ActionResult(ok=False, detail="launch_app needs Windows")
    hit = best_match(name, apps, shortcuts if shortcuts is not None else index_shortcuts())
    method = "start-search"
    if hit:
        method, target = hit
        try:
            _start(target)
        except OSError as e:
            hit, method = None, f"start-search (after {e})"
    if not hit:
        inp.key_combo("win")
        time.sleep(0.6)
        inp.type_unicode(name)
        time.sleep(0.9)
        inp.key_combo("enter")
    hwnd = wait_window(name, 8.0)
    if hwnd:
        win32.bring_to_front(hwnd)
        return ActionResult(ok=True, method_used=method, verified=True, detail=win32.title(hwnd), target=name)
    return ActionResult(ok=False, method_used=method, detail="started, but no matching window appeared within 8 s",
                        target=name)


def find_window(title_contains: str) -> int:
    needle = title_contains.casefold()
    for w in win32.app_windows():
        if needle in w.title.casefold():
            return w.hwnd
    return 0


def focus(title_contains: str) -> ActionResult:
    hwnd = find_window(title_contains)
    if not hwnd:
        return ActionResult(ok=False, detail=f"no open window title contains '{title_contains}'")
    win32.bring_to_front(hwnd)
    time.sleep(0.2)
    ok = win32.foreground() == hwnd
    return ActionResult(ok=ok, method_used="SetForegroundWindow", verified=ok, detail=win32.title(hwnd),
                        target=title_contains)
