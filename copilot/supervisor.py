"""Starts desktop, agent and voice; restarts any that exit or stop sending heartbeats.

Run: python -m copilot.supervisor
Tray icon and kill-switch hotkey are added in Step 6.2.
"""
from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from copilot import bus
from copilot.config import ROOT, Settings, settings
from copilot.log import get_logger

log = get_logger("supervisor")


@dataclass
class Child:
    name: str
    argv: list[str]
    proc: subprocess.Popen | None = None
    started_at: float = 0.0
    last_beat: float = 0.0
    backoff_s: float = 0.0
    next_start_at: float = 0.0
    restarts: int = 0
    history: list[str] = field(default_factory=list)


def default_argv(name: str) -> list[str]:
    if getattr(sys, "frozen", False):          # packaged app (PyInstaller): the exe takes the role name
        return [sys.executable, name]
    return [sys.executable, "-m", f"copilot.{name}"]


def _child_job() -> Any:
    """Windows job that ends the children when the supervisor dies, even if it is killed.

    Silent breakaway keeps programs the copilot opens for the user out of the job, so they stay open.
    """
    if sys.platform != "win32":
        return None
    import win32job

    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] = (win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                                                   | win32job.JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK)
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    return job


class Supervisor:
    def __init__(self, children: list[Child], cfg: Settings = settings) -> None:
        self.cfg = cfg.supervisor
        self.children = {c.name: c for c in children}
        self.beats = bus.pull(cfg.ports.heartbeat_pull)
        self.ctl = bus.pub(cfg.ports.control_pub)
        self.running = True
        self._job = _child_job()
        self._ctl_lock = threading.Lock()

    def control(self, type_: str) -> None:
        """Publish a ctl.* message (tray menu, kill switch)."""
        with self._ctl_lock:
            try:
                bus.send(self.ctl, bus.make(type_, "supervisor"))
            except Exception:
                log.exception("control publish failed")

    # ---- process control ----
    def _start(self, c: Child) -> None:
        c.proc = subprocess.Popen(c.argv, cwd=ROOT)
        self._tie_to_job(c.proc)
        c.started_at = c.last_beat = time.monotonic()
        c.history.append("start")
        log.info("started", extra={"data": {"process": c.name, "pid": c.proc.pid}})

    def _tie_to_job(self, proc: subprocess.Popen) -> None:
        if self._job is None:
            return
        import win32job

        try:
            win32job.AssignProcessToJobObject(self._job, int(proc._handle))  # type: ignore[attr-defined]
        except Exception:  # it may have exited already; the tick loop handles that
            log.warning("child not tied to the supervisor", extra={"data": {"pid": proc.pid}})

    def _stop(self, c: Child, timeout_s: float = 3.0) -> None:
        if c.proc and c.proc.poll() is None:
            c.proc.terminate()
            try:
                c.proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                c.proc.kill()
                c.proc.wait(timeout=timeout_s)

    def _schedule_restart(self, c: Child, reason: str) -> None:
        self._stop(c)
        c.proc = None
        c.backoff_s = self.cfg.backoff_start_s if c.backoff_s == 0 else min(c.backoff_s * 2, self.cfg.backoff_max_s)
        c.next_start_at = time.monotonic() + c.backoff_s
        c.restarts += 1
        c.history.append(f"restart:{reason}")
        log.warning("restart scheduled", extra={"data": {"process": c.name, "reason": reason, "in_s": c.backoff_s}})

    # ---- main loop ----
    def _drain_heartbeats(self, wait_s: float) -> None:
        deadline = time.monotonic() + wait_s
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return
            try:
                msg = bus.recv(self.beats, left)
            except bus.BusTimeout:
                return
            except bus.BadMessage as e:
                log.warning("bad heartbeat", extra={"data": {"error": str(e)}})
                continue
            c = self.children.get(msg.source)
            if msg.type == "heartbeat" and c:
                c.last_beat = time.monotonic()

    def tick(self, wait_s: float = 0.5) -> None:
        self._drain_heartbeats(wait_s)
        now = time.monotonic()
        limit = self.cfg.heartbeat_interval_s * self.cfg.missed_heartbeats
        for c in self.children.values():
            if c.proc is None:
                if now >= c.next_start_at:
                    self._start(c)
                continue
            code = c.proc.poll()
            if code is not None:
                self._schedule_restart(c, f"exit:{code}")
            elif now - c.last_beat > limit:
                self._schedule_restart(c, "heartbeat")
            elif now - c.started_at > 60 and c.backoff_s:
                c.backoff_s = 0.0  # healthy for a minute: reset back-off

    def run(self) -> None:
        log.info("supervisor up", extra={"data": {"children": list(self.children)}})
        try:
            while self.running:
                self.tick()
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        self.control("ctl.stop_all")
        for c in self.children.values():
            self._stop(c)
        self.beats.close()
        self.ctl.close()
        log.info("supervisor down")


def _on_term(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def main() -> None:
    ap = argparse.ArgumentParser(description="Start and watch the copilot processes.")
    ap.add_argument("--no-tray", action="store_true", help="no tray icon or kill hotkey (tests, servers)")
    ap.add_argument("--only", default="", help="comma list of processes to run, e.g. desktop,agent")
    args, _ = ap.parse_known_args(sys.argv[2:] if len(sys.argv) > 1 and sys.argv[1] == "supervisor" else None)
    signal.signal(signal.SIGTERM, _on_term)
    names = [n for n in settings.supervisor.processes if not args.only or n in args.only.split(",")]
    sup = Supervisor([Child(n, default_argv(n)) for n in names])
    if args.no_tray or sys.platform != "win32":
        sup.run()
        return
    from copilot.tray import Tray

    def quit_() -> None:
        sup.running = False

    # The supervisor keeps the main thread: Python delivers Ctrl+C only there, and the tray's message loop blocks it.
    tray = Tray(sup.control, quit_, settings.ports.agent_pub, settings.safety.kill_hotkey)
    tray.start()
    try:
        sup.run()
    finally:
        tray.stop()


if __name__ == "__main__":
    main()
