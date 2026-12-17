"""Thin ZeroMQ helpers. Every message is a validated Msg sent as UTF-8 JSON. Every receive has a timeout."""
from __future__ import annotations

import threading
from typing import Any

import zmq
from pydantic import ValidationError

from copilot.schemas import Msg

HOST = "127.0.0.1"
_ctx: zmq.Context | None = None


class BusTimeout(TimeoutError):
    """No message arrived within the timeout."""


class BadMessage(ValueError):
    """A message failed validation; the socket stays usable."""


def context() -> zmq.Context:
    global _ctx
    if _ctx is None:
        _ctx = zmq.Context.instance()
    return _ctx


def _addr(port: int) -> str:
    return f"tcp://{HOST}:{port}"


def _sock(kind: int, port: int, bind: bool) -> zmq.Socket:
    s = context().socket(kind)
    s.setsockopt(zmq.LINGER, 0)
    (s.bind if bind else s.connect)(_addr(port))
    return s


def pub(port: int) -> zmq.Socket:
    return _sock(zmq.PUB, port, bind=True)


def sub(port: int, prefixes: tuple[str, ...] = ("",)) -> zmq.Socket:
    """Subscribe to messages whose JSON starts with {"type": "<prefix>... . "" means all."""
    s = _sock(zmq.SUB, port, bind=False)
    for p in prefixes:
        s.setsockopt_string(zmq.SUBSCRIBE, f'{{"type":"{p}' if p else "")
    return s


def rep(port: int) -> zmq.Socket:
    return _sock(zmq.REP, port, bind=True)


def req(port: int) -> zmq.Socket:
    s = _sock(zmq.REQ, port, bind=False)
    # A REQ socket that timed out can still be used for the next request.
    s.setsockopt(zmq.REQ_RELAXED, 1)
    s.setsockopt(zmq.REQ_CORRELATE, 1)
    return s


def push(port: int) -> zmq.Socket:
    return _sock(zmq.PUSH, port, bind=False)


def pull(port: int) -> zmq.Socket:
    return _sock(zmq.PULL, port, bind=True)


def encode(msg: Msg) -> bytes:
    return msg.model_dump_json().encode("utf-8")


def decode(raw: bytes) -> Msg:
    try:
        return Msg.model_validate_json(raw)
    except ValidationError as e:
        raise BadMessage(str(e)) from e


def send(s: zmq.Socket, msg: Msg) -> None:
    s.send(encode(msg), flags=zmq.NOBLOCK if s.type in (zmq.PUB, zmq.PUSH) else 0)


def recv(s: zmq.Socket, timeout_s: float) -> Msg:
    if not s.poll(int(timeout_s * 1000), zmq.POLLIN):
        raise BusTimeout(f"no message within {timeout_s}s")
    return decode(s.recv())


def request(s: zmq.Socket, msg: Msg, timeout_s: float) -> Msg:
    """Send on a REQ socket and wait for the reply."""
    send(s, msg)
    return recv(s, timeout_s)


def make(type_: str, source: str, /, **data: Any) -> Msg:
    """Build a Msg. type_ and source are positional-only, so data may hold its own "source" key."""
    return Msg(type=type_, source=source, data=data)


class Heartbeat:
    """Background thread that PUSHes a heartbeat to the supervisor every interval."""

    def __init__(self, process: str, port: int, interval_s: float) -> None:
        self.process, self.port, self.interval_s = process, port, interval_s
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, name=f"heartbeat-{process}", daemon=True)

    def start(self) -> "Heartbeat":
        self._t.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        s = push(self.port)
        try:
            while not self._stop.is_set():
                try:
                    send(s, make("heartbeat", self.process))
                except zmq.Again:
                    pass  # supervisor not listening yet
                self._stop.wait(self.interval_s)
        finally:
            s.close()
