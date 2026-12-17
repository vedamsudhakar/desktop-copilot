"""Typed commands (Step 3.8). Run while the supervisor (or desktop + agent) is running:

    python -m copilot.agent.cli
"""
from __future__ import annotations

import threading
import time
import uuid

import zmq

from copilot import bus
from copilot.config import settings


def _printer(stop: threading.Event) -> None:
    s = bus.sub(settings.ports.agent_pub, ("out.speak",))
    while not stop.is_set():
        try:
            m = bus.recv(s, 0.3)
        except (bus.BusTimeout, bus.BadMessage):
            continue
        print(f"\n  copilot: {m.data.get('text', '')}" + ("" if not m.data.get("final") else "\n> "), end="", flush=True)
    s.close()


def main() -> None:
    stop = threading.Event()
    threading.Thread(target=_printer, args=(stop,), daemon=True).start()
    push = bus.push(settings.ports.agent_pull)
    time.sleep(0.3)  # let the connection come up before the first send
    print("Type a command (empty line cancels the running one, Ctrl+C quits).")
    try:
        while True:
            text = input("> ").strip()
            try:
                if not text:
                    bus.send(push, bus.make("cmd.cancel", "cli", turn_id=""))
                else:
                    bus.send(push, bus.make("cmd.user_text", "cli", text=text, turn_id=uuid.uuid4().hex[:8],
                                            source="typed"))
            except zmq.Again:
                print("  (the agent is not running: start python -m copilot.supervisor)")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        stop.set()
        push.close()


if __name__ == "__main__":
    main()
