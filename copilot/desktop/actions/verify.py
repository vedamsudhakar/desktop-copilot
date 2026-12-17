"""Step 3.4: wait until a condition holds on screen."""
from __future__ import annotations

import time
from typing import Callable

from copilot.schemas import Condition


def wait_for(cond: Condition, check: Callable[[Condition], bool], timeout_s: float,
             refresh: Callable[[], None] | None = None, every_s: float = 0.2) -> tuple[bool, float]:
    """Poll check(cond) every `every_s` (calling refresh() first) until true or timeout. Returns (ok, waited_s)."""
    t0 = time.monotonic()
    while True:
        if refresh:
            refresh()
        if check(cond):
            return True, round(time.monotonic() - t0, 2)
        if time.monotonic() - t0 >= timeout_s:
            return False, round(time.monotonic() - t0, 2)
        time.sleep(every_s)
