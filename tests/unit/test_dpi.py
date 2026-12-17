from copilot.dpi import to_canvas


def test_to_canvas_square_with_margin() -> None:
    rect = (100, 200, 1100, 1200)  # 1000 x 1000
    assert to_canvas(0, 0, rect) == (150, 250)
    assert to_canvas(1000, 1000, rect) == (1050, 1150)


def test_to_canvas_keeps_aspect() -> None:
    rect = (0, 0, 2000, 1000)
    x0, y0 = to_canvas(0, 0, rect)
    x1, y1 = to_canvas(1000, 1000, rect)
    assert (x1 - x0) == (y1 - y0) == 900
