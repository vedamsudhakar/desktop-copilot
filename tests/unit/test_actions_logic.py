from pathlib import Path

import pytest

from copilot.desktop.actions import drawing, launcher, verify
from copilot.desktop.actions.input import parse_combo, utf16_units
from copilot.schemas import Condition, Stroke


def test_parse_combo():
    assert parse_combo("ctrl+shift+s") == [0x11, 0x10, ord("S")]
    assert parse_combo("Alt + F4") == [0x12, 0x73]
    assert parse_combo("win") == [0x5B]
    with pytest.raises(ValueError):
        parse_combo("ctrl+banana")


def test_utf16_units_surrogates():
    assert utf16_units("a") == [0x61]
    assert len(utf16_units("😀")) == 2
    assert utf16_units("తె") == [0x0C24, 0x0C46]


def test_best_match(tmp_path: Path):
    d = tmp_path / "Programs" / "Visual Studio 2022"
    d.mkdir(parents=True)
    (d / "Visual Studio 2022.lnk").write_text("x")
    (tmp_path / "Programs" / "Uninstall Foo.lnk").write_text("x")
    (tmp_path / "Programs" / "Google Chrome.lnk").write_text("x")
    sc = launcher.index_shortcuts([tmp_path / "Programs"])
    assert "uninstall foo" not in sc
    assert launcher.best_match("visual studio", {}, sc)[0] == "shortcut"
    assert launcher.best_match("chrome", {}, sc)[1].endswith("Google Chrome.lnk")
    assert launcher.best_match("paint", {"paint": "C:/x/mspaint.exe"}, sc) == ("config", "C:/x/mspaint.exe")
    assert launcher.best_match("calculator", {}, sc) == ("builtin", "calc.exe")
    assert launcher.best_match("zzzz unknown", {}, sc) is None


def test_stroke_points_and_plan():
    pts = drawing.stroke_points(Stroke(circle=(500, 500, 100)))
    assert len(pts) == 49 and pts[0] == pts[-1]
    plan = drawing.plan_pixels([Stroke(points=[(0, 0), (1000, 1000)], color="#FF0000")], (0, 0, 1000, 1000))
    assert plan == [("#ff0000", [(50, 50), (950, 950)])]


def test_draw_calls_helpers_once_per_colour():
    calls = {"color": [], "drag": 0}
    strokes = [Stroke(circle=(500, 500, 50), color="#00ff00"), Stroke(points=[(1, 1), (2, 2)], color="#00ff00"),
               Stroke(points=[(1, 1), (2, 2)], color="#000000")]
    res = drawing.draw(strokes, (0, 0, 100, 100), drag=lambda p: calls.__setitem__("drag", calls["drag"] + 1),
                       set_color=lambda c: calls["color"].append(c) or True, select_tool=lambda: True)
    assert res.ok and calls["drag"] == 3 and calls["color"] == ["#00ff00", "#000000"]


def test_verify_wait_for():
    seen = iter([False, False, True])
    ok, waited = verify.wait_for(Condition(text_contains="x"), lambda c: next(seen), 2, every_s=0.01)
    assert ok
    ok, waited = verify.wait_for(Condition(text_contains="x"), lambda c: False, 0.1, every_s=0.02)
    assert not ok and waited >= 0.1


def test_takes_direct_text():
    from copilot.desktop.actions.input import takes_direct_text as ok

    assert ok("RichEditD2DPT", 0x0004, "two\nlines") and ok("Edit", 0, "file name")
    assert not ok("Edit", 0, "one\ntwo")            # Enter in a one-line box presses the dialog button
    assert not ok("Edit", 0x0020, "x")              # password
    assert not ok("Edit", 0x0804, "x")              # read-only
    assert not ok("Chrome_RenderWidgetHostHWND", 0x0004, "x")
