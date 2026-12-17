"""Step 1.4: print the UI Automation tree of the front window and how long it took.

Usage (Windows): python tools/dump_tree.py [--depth 6] [--delay 3]
Switch to the app you want during the delay.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import copilot.dpi  # noqa: E402,F401  (sets DPI awareness before any window call)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--depth", type=int, default=6)
    ap.add_argument("--delay", type=float, default=3.0)
    args = ap.parse_args()
    if sys.platform != "win32":
        sys.exit("dump_tree runs on Windows only.")
    import uiautomation as auto

    time.sleep(args.delay)
    with auto.UIAutomationInitializerInThread():
        t0 = time.perf_counter()
        win = auto.GetForegroundControl().GetTopLevelControl()
        lines, count = [], 0
        for ctrl, depth in auto.WalkControl(win, includeTop=True, maxDepth=args.depth):
            r = ctrl.BoundingRectangle
            lines.append(f"{'  ' * depth}{ctrl.ControlTypeName} {ctrl.Name!r} id={ctrl.AutomationId!r} "
                         f"[{r.left},{r.top},{r.right},{r.bottom}]")
            count += 1
        ms = (time.perf_counter() - t0) * 1000
    print("\n".join(lines))
    print(f"\n{count} elements in {ms:.0f} ms  (window: {win.Name!r})")


if __name__ == "__main__":
    main()
