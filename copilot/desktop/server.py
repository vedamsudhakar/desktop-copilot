"""Step 2.4 (+ 3.x handlers): answers req.<tool> on port 7702. All UIA work runs on one UIA thread."""
from __future__ import annotations

import concurrent.futures as cf
import time
from typing import Any, Callable

from pydantic import ValidationError
from rapidfuzz import fuzz

from copilot import bus
from copilot.desktop import ocr, win32
from copilot.desktop.actions import drawing, launcher, uia_actions, verify
from copilot.desktop.actions import input as inp
from copilot.desktop.state import ScreenStateStore
from copilot.desktop.uia_reader import Node
from copilot.log import get_logger
from copilot.schemas import ActionResult, Condition, Stroke
from copilot.tooldefs import BY_NAME

log = get_logger("desktop", "server")


class ToolError(Exception):
    """A problem the agent can act on; the message says what to try next."""


class Handlers:
    def __init__(self, store: ScreenStateStore, uia: cf.Executor, cfg: Any, apps: dict[str, str],
                 read_deep: Callable[[int], list[Node]], stopped: Callable[[], bool] = lambda: False) -> None:
        self.store, self.uia, self.cfg, self.apps = store, uia, cfg, apps
        self.read_deep = read_deep
        self.stopped = stopped
        self._shortcuts: dict | None = None

    # -- helpers --
    def on_uia(self, fn: Callable[..., Any], *a: Any, timeout: float = 10) -> Any:
        return self.uia.submit(fn, *a).result(timeout=timeout)

    def refresh(self) -> None:
        self.on_uia(self.store.refresh, timeout=self.cfg.request_timeout_s)

    def node(self, element_id: str) -> Node:
        n = self.store.element(element_id)
        if n is None:
            raise ToolError(f"unknown element id {element_id!r}; ids change after every screen read, "
                            "call get_screen_state or find_elements again")
        return n

    def _expect(self, data: dict[str, Any], res: ActionResult) -> ActionResult:
        if data.get("expect") and res.ok:
            ok, _ = verify.wait_for(Condition(**data["expect"]), self.store.condition_met, 3.0, self.refresh)
            res.verified = ok
        return res

    # -- read tools --
    def get_screen_state(self, d: dict) -> dict:
        if self.store.dirty_at is not None or not self.store.fg_hwnd:
            self.refresh()  # something changed since the last read: read now, don't wait for the debounce
        return self.store.snapshot().model_dump()

    def find_elements(self, d: dict) -> dict:
        query, ctype, limit = d["query"].casefold(), (d.get("control_type") or "").casefold(), d.get("limit", 10)

        def search(nodes: list[Node]) -> list[tuple[float, Node]]:
            hits = []
            for n in nodes:
                if not n.name or (ctype and n.control_type.casefold() != ctype):
                    continue
                score = fuzz.WRatio(query, n.name.casefold())
                if score >= 70:
                    hits.append((score + (5 if n.interactive else 0), n))
            return sorted(hits, key=lambda h: -h[0])

        if not self.store.nodes:
            self.refresh()
        hits = search(self.store.nodes)
        if not hits and self.store.fg_hwnd:
            deep = self.on_uia(self.read_deep, self.store.fg_hwnd, timeout=4)
            hits = search(deep)
        out = []
        for _, n in hits[:limit]:
            eid = self.store.id_for(n)
            out.append(self.store.to_element(eid, n).model_dump())
        return {"elements": out}

    def look(self, d: dict) -> dict:
        t = d["target"]
        if t == "screen":
            rect = ocr.full_screen_rect()
        elif t == "window":
            rect = win32.rect(win32.foreground())
        else:
            rect = self.node(t).rect
        img = ocr.capture(rect)
        return {"image_png_b64": ocr.to_png_b64(img, self.cfg.look_max_side_px), "rect": list(rect)}

    def read_text(self, d: dict) -> dict:
        if d.get("element_id"):
            n = self.node(d["element_id"])
            if n.is_password:
                raise ToolError("that is a password field; I don't read those")
            text = self.on_uia(uia_actions.full_text, n, timeout=5)
            if text:                      # the full document from UI Automation, not only the visible part
                return {"text": text, "source": "uia", "chars": len(text)}
            rect = n.rect
        elif d.get("rect"):
            rect = tuple(d["rect"])
        else:
            raise ToolError("give element_id or rect")
        return {"text": ocr.ocr(ocr.capture(rect)), "source": "ocr (visible part only)"}

    def wait_for(self, d: dict) -> dict:
        cond = Condition(**d["condition"])
        ok, waited = verify.wait_for(cond, self.store.condition_met, float(d.get("timeout_s", 5)), self.refresh)
        return {"ok": ok, "waited_s": waited}

    def watch(self, d: dict) -> dict:
        return {"watch_id": self.store.add_watch(Condition(**d["condition"]), d["message"])}

    def unwatch(self, d: dict) -> dict:
        return {"ok": self.store.remove_watch(d["watch_id"])}

    # -- action tools --
    def _wait_window(self, name: str, timeout: float) -> int:
        needle = name.casefold().split()[0]
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            fg = win32.foreground()
            if fg and (needle in win32.title(fg).casefold() or needle in win32.info(fg).process.casefold()):
                return fg
            hwnd = launcher.find_window(needle)
            if hwnd:
                return hwnd
            time.sleep(0.25)
        return 0

    def launch_app(self, d: dict) -> dict:
        if self._shortcuts is None:
            self._shortcuts = launcher.index_shortcuts()
        res = launcher.launch(d["name"], self.apps, self._wait_window, self._shortcuts)
        self.store.mark_dirty()
        return res.model_dump()

    def focus_window(self, d: dict) -> dict:
        res = launcher.focus(d["title_contains"])
        self.store.mark_dirty()
        return res.model_dump()

    def click(self, d: dict) -> dict:
        n = self.node(d["element_id"])
        res = self.on_uia(uia_actions.click, n, bool(d.get("double")))
        self.store.mark_dirty()
        return self._expect(d, res).model_dump()

    def set_text(self, d: dict) -> dict:
        n = self.node(d["element_id"])
        res = self.on_uia(uia_actions.set_text, n, d["text"], bool(d.get("submit")))
        if res.ok and not d.get("submit"):
            back = self.on_uia(uia_actions.read_back, n)
            res.verified = back is not None and back.strip() == d["text"].strip()
        self.store.mark_dirty()
        return res.model_dump()

    def type_text(self, d: dict) -> dict:
        inp.type_unicode(d["text"], should_stop=self.stopped)
        self.store.mark_dirty()
        return ActionResult(ok=True, method_used="keyboard").model_dump()

    def press_keys(self, d: dict) -> dict:
        try:
            inp.key_combo(d["keys"])
        except ValueError as e:
            raise ToolError(str(e)) from e
        self.store.mark_dirty()
        return ActionResult(ok=True, method_used="keyboard", target=d["keys"]).model_dump()

    def scroll(self, d: dict) -> dict:
        at = uia_actions.center(self.node(d["element_id"]).rect) if d.get("element_id") else None
        inp.scroll(int(d["clicks"]), at)
        self.store.mark_dirty()
        return ActionResult(ok=True, method_used="wheel").model_dump()

    def draw(self, d: dict) -> dict:
        canvas = self.node(d["canvas_id"])
        strokes = [Stroke(**s) for s in d["strokes"]]
        res = drawing.draw(strokes, canvas.rect,
                           drag=lambda pts: inp.drag(pts, should_stop=self.stopped),
                           set_color=self._paint_color, select_tool=self._paint_tool)
        self.store.mark_dirty()
        return res.model_dump()

    # Paint helpers (best effort; other apps simply keep their current tool and colour)
    def _click_named(self, *names: str) -> bool:
        for name in names:
            found = self.find_elements({"query": name, "limit": 1})["elements"]
            if found and fuzz.WRatio(name.casefold(), found[0]["name"].casefold()) >= 85:
                return self.on_uia(uia_actions.click, self.node(found[0]["id"])).ok
        return False

    def _paint_tool(self) -> bool:
        return self._click_named("Pencil", "Brushes", "Brush")

    def _paint_color(self, color: str) -> bool:
        if not self._click_named("Edit colors", "Edit colours"):
            return False
        time.sleep(0.5)
        self.refresh()
        hexfield = self.find_elements({"query": "Hex", "control_type": "Edit", "limit": 1})["elements"]
        if hexfield:
            self.on_uia(uia_actions.set_text, self.node(hexfield[0]["id"]), color.lstrip("#"), False)
        else:
            r, g, b = drawing.hex_to_rgb(color)
            for label, val in (("Red", r), ("Green", g), ("Blue", b)):
                f = self.find_elements({"query": label, "control_type": "Edit", "limit": 1})["elements"]
                if not f:
                    inp.key_combo("esc")
                    return False
                self.on_uia(uia_actions.set_text, self.node(f[0]["id"]), str(val), False)
        ok = self._click_named("OK")
        time.sleep(0.3)
        self.refresh()
        return ok


def serve(handlers: Handlers, port: int, stop: Callable[[], bool]) -> None:
    sock = bus.rep(port)
    pool = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="handler")
    log.info("request server up", extra={"data": {"port": port}})
    try:
        while not stop():
            try:
                msg = bus.recv(sock, 0.5)
            except bus.BusTimeout:
                continue
            except bus.BadMessage as e:
                bus.send(sock, bus.make("resp.get_screen_state", "desktop", ok=False, detail=f"bad request: {e}"))
                continue
            name = msg.type.removeprefix("req.")
            bus.send(sock, bus.make(f"resp.{name}", "desktop", **_dispatch(handlers, pool, name, msg.data)))
    finally:
        sock.close()
        pool.shutdown(wait=False, cancel_futures=True)


def _dispatch(h: Handlers, pool: cf.Executor, name: str, data: dict) -> dict:
    td = BY_NAME.get(name)
    fn = getattr(h, name, None)
    if td is None or td.runs_in != "desktop" or fn is None:
        return {"ok": False, "detail": f"the desktop process has no tool {name!r}"}
    t0 = time.monotonic()
    try:
        out = pool.submit(fn, data).result(timeout=td.timeout_s)
        out.setdefault("ok", True)
    except cf.TimeoutError:
        out = {"ok": False, "detail": f"{name} took longer than {td.timeout_s}s; the app may be busy, try again"}
    except ToolError as e:
        out = {"ok": False, "detail": str(e)}
    except (ValidationError, KeyError, TypeError) as e:
        out = {"ok": False, "detail": f"bad arguments for {name}: {e}"}
    except InterruptedError as e:
        out = {"ok": False, "detail": str(e) or "stopped by the user (kill switch)"}
    except Exception as e:  # noqa: BLE001  report, never crash the server
        log.exception("handler failed", extra={"data": {"tool": name}})
        out = {"ok": False, "detail": f"{name} failed: {type(e).__name__}: {e}"}
    log.info("tool", extra={"data": {"tool": name, "ok": out.get("ok"), "ms": round((time.monotonic() - t0) * 1000)}})
    return out
