"""Placeholder process body: sends heartbeats until ctl.stop_all. Replaced step by step (2.x, 3.x, 4.x)."""
from __future__ import annotations

import zmq

from copilot import bus
from copilot.config import settings
from copilot.log import get_logger


def run_stub(process: str) -> None:
    log = get_logger(process)
    hb = bus.Heartbeat(process, settings.ports.heartbeat_pull, settings.supervisor.heartbeat_interval_s).start()
    ctl = bus.sub(settings.ports.control_pub, ("ctl.",))
    log.info("stub running")
    try:
        while True:
            try:
                msg = bus.recv(ctl, 1.0)
            except (bus.BusTimeout, bus.BadMessage):
                continue
            if msg.type == "ctl.stop_all":
                break
    except KeyboardInterrupt:
        pass
    finally:
        hb.stop()
        ctl.close()
        log.info("stub stopped")
