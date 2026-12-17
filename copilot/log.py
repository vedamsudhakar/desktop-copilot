"""JSON-lines logging: one object per line in logs/<process>.jsonl."""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from copilot.config import ROOT

LOG_DIR = ROOT / "logs"
_configured: set[str] = set()


class _JsonFormatter(logging.Formatter):
    def __init__(self, process: str) -> None:
        super().__init__()
        self.process = process

    def format(self, record: logging.LogRecord) -> str:
        obj: dict[str, Any] = {
            "ts": round(record.created, 3),
            "process": self.process,
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "data", None)
        if isinstance(extra, dict):
            obj["data"] = extra
        if record.exc_info:
            obj["exc"] = self.formatException(record.exc_info)
        return json.dumps(obj, ensure_ascii=False, default=str)


def get_logger(process: str, name: str | None = None, log_dir: Path | None = None) -> logging.Logger:
    """Logger for a process. Pass structured fields with logger.info("text", extra={"data": {...}})."""
    root_name = f"copilot.{process}"
    if root_name not in _configured:
        d = log_dir or LOG_DIR
        d.mkdir(parents=True, exist_ok=True)
        base = logging.getLogger(root_name)
        base.setLevel(logging.INFO)
        base.propagate = False
        fh = logging.FileHandler(d / f"{process}.jsonl", encoding="utf-8")
        fh.setFormatter(_JsonFormatter(process))
        base.addHandler(fh)
        sh = logging.StreamHandler(sys.stderr)
        sh.setLevel(logging.WARNING)
        sh.setFormatter(_JsonFormatter(process))
        base.addHandler(sh)
        _configured.add(root_name)
    return logging.getLogger(f"{root_name}.{name}" if name else root_name)


def now() -> float:
    return time.time()
