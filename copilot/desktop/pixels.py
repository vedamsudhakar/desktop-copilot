"""Step 2.5: region-change detector. diff_regions() is pure (numpy + OpenCV) and unit-tested."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

import numpy as np

Rect = tuple[int, int, int, int]


def ahash(gray: np.ndarray) -> int:
    """8x8 average hash of a grayscale image."""
    import cv2

    small = cv2.resize(gray, (8, 8), interpolation=cv2.INTER_AREA)
    bits = (small > small.mean()).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def diff_regions(prev: np.ndarray, cur: np.ndarray, scale: float, threshold: int, min_area_pct: float) -> list[Rect]:
    """Changed regions between two full-size BGR frames, in full-size pixel coordinates."""
    import cv2

    def prep(f: np.ndarray) -> np.ndarray:
        small = cv2.resize(f, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small

    a, b = prep(prev), prep(cur)
    d = cv2.absdiff(a, b)
    _, mask = cv2.threshold(d, threshold, 255, cv2.THRESH_BINARY)
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8), iterations=2)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_area = a.shape[0] * a.shape[1] * min_area_pct / 100
    out: list[Rect] = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w * h >= min_area:
            out.append((int(x / scale), int(y / scale), int((x + w) / scale), int((y + h) / scale)))
    return out


class RepeatFilter:
    """Drops a region whose content hash was already reported within `window_s` (blinking cursor, clock)."""

    def __init__(self, window_s: float) -> None:
        self.window_s = window_s
        self.seen: dict[int, float] = {}

    def fresh(self, gray_crop: np.ndarray, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        h = ahash(gray_crop)
        self.seen = {k: t for k, t in self.seen.items() if now - t < self.window_s}
        if h in self.seen:
            return False
        self.seen[h] = now
        return True


class Grabber:
    """dxcam (Desktop Duplication) with mss as fallback. grab() returns a BGR frame or None if unchanged."""

    def __init__(self) -> None:
        self.kind = "none"
        self.cam: Any = None
        try:
            import dxcam
            self.cam = dxcam.create(output_color="BGR")
            self.kind = "dxcam"
        except Exception:
            import mss
            self.cam = mss.mss()
            self.kind = "mss"

    def grab(self) -> np.ndarray | None:
        if self.kind == "dxcam":
            return self.cam.grab()
        shot = self.cam.grab(self.cam.monitors[1])
        return np.asarray(shot)[:, :, :3].copy()


class PixelWatcher:
    def __init__(self, cfg: Any, on_region: Callable[[Rect], None]) -> None:
        self.cfg, self.on_region = cfg, on_region
        self.paused = threading.Event()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, name="pixels", daemon=True)

    def start(self) -> "PixelWatcher":
        self._t.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._t.join(3)

    def _run(self) -> None:
        import cv2

        grabber = Grabber()
        repeats = RepeatFilter(self.cfg.pixel_repeat_suppress_s)
        period = 1.0 / self.cfg.pixel_fps
        prev: np.ndarray | None = None
        while not self._stop.wait(period):
            if self.paused.is_set():
                prev = None
                continue
            try:
                cur = grabber.grab()
            except Exception:
                continue
            if cur is None:
                continue  # dxcam: nothing changed on screen
            if prev is not None and prev.shape == cur.shape:
                for r in diff_regions(prev, cur, self.cfg.pixel_scale, self.cfg.pixel_threshold,
                                      self.cfg.pixel_min_area_pct):
                    l, t, rr, b = r
                    crop = cv2.cvtColor(cur[t:b, l:rr], cv2.COLOR_BGR2GRAY)
                    if crop.size and repeats.fresh(crop):
                        self.on_region(r)
            prev = cur
