import numpy as np

from copilot.desktop.pixels import RepeatFilter, diff_regions


def test_diff_finds_changed_block_only():
    a = np.zeros((400, 800, 3), np.uint8)
    b = a.copy()
    b[100:200, 300:500] = 255
    regions = diff_regions(a, b, 0.25, 25, 0.5)
    assert len(regions) == 1
    l, t, r, bt = regions[0]
    assert l <= 300 and t <= 100 and r >= 496 and bt >= 196
    assert r - l < 300 and bt - t < 160


def test_small_changes_ignored():
    a = np.zeros((400, 800, 3), np.uint8)
    b = a.copy()
    b[10:12, 10:12] = 255
    assert diff_regions(a, b, 0.25, 25, 0.5) == []


def test_repeat_filter():
    f = RepeatFilter(2.0)
    img = np.tile(np.arange(64, dtype=np.uint8).reshape(8, 8), (4, 4))
    assert f.fresh(img, now=0)
    assert not f.fresh(img, now=1)
    assert f.fresh(img, now=3)
