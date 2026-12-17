"""Step 2.6: screen capture for `look`, and Windows built-in OCR for `read_text`."""
from __future__ import annotations

import asyncio
import base64
from typing import Any

import numpy as np

Rect = tuple[int, int, int, int]


def capture(rect: Rect) -> np.ndarray:
    """BGR pixels of a screen rectangle (physical pixels)."""
    import mss

    l, t, r, b = rect
    with mss.mss() as m:
        shot = m.grab({"left": l, "top": t, "width": max(1, r - l), "height": max(1, b - t)})
    return np.asarray(shot)[:, :, :3].copy()


def full_screen_rect() -> Rect:
    import mss

    with mss.mss() as m:
        mon = m.monitors[0]  # all monitors together
    return (mon["left"], mon["top"], mon["left"] + mon["width"], mon["top"] + mon["height"])


def to_png_b64(img: np.ndarray, max_side: int) -> str:
    """Resize so the long side is at most max_side, then PNG + base64 (no data: prefix)."""
    import cv2

    h, w = img.shape[:2]
    s = min(1.0, max_side / max(h, w))
    if s < 1.0:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if not ok:
        raise RuntimeError("PNG encoding failed")
    return base64.b64encode(buf.tobytes()).decode("ascii")


_engine: Any = None


async def _ocr_async(bgr: np.ndarray) -> str:
    global _engine
    from winsdk.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.storage.streams import DataWriter

    if _engine is None:
        _engine = OcrEngine.try_create_from_user_profile_languages()
        if _engine is None:
            raise RuntimeError("No Windows OCR language installed (Settings > Time & language > Language)")
    h, w = bgr.shape[:2]
    bgra = np.dstack([bgr, np.full((h, w), 255, np.uint8)])
    writer = DataWriter()
    writer.write_bytes(bgra.tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                    BitmapAlphaMode.PREMULTIPLIED)
    result = await _engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def ocr(bgr: np.ndarray) -> str:
    """Text in an image. Small images are upscaled x2 first, which helps Windows OCR a lot."""
    import cv2

    if max(bgr.shape[:2]) < 600:
        bgr = cv2.resize(bgr, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    return asyncio.run(_ocr_async(bgr))
