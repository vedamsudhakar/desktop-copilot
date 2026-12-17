"""Step 3.9 / 5.5: run the benchmark through the typed-command path. Needs the supervisor running.

    python -m tests.bench.run --repeat 5 [--only notepad-open,paint-open]
Writes logs/bench-<date>.csv and prints a summary. Tasks with an empty success condition count as passed
when the copilot answers (they test talking, not acting).
"""
from __future__ import annotations

import argparse
import csv
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

import yaml

from copilot import bus
from copilot.config import ROOT, settings


def run_one(task: dict, push, sub, req_port: int) -> tuple[bool, float]:
    for cmd in task.get("setup", []):
        subprocess.run(cmd, shell=True, capture_output=True, timeout=15)
    time.sleep(1.0)
    tid = uuid.uuid4().hex[:8]
    t0 = time.monotonic()
    bus.send(push, bus.make("cmd.user_text", "bench", text=task["command"], turn_id=tid, source="typed"))
    deadline = t0 + task.get("timeout_s", 60)
    done = False
    while time.monotonic() < deadline and not done:
        try:
            m = bus.recv(sub, 0.5)
        except (bus.BusTimeout, bus.BadMessage):
            continue
        done = m.data.get("turn_id") == tid and m.data.get("final", False)
    secs = round(time.monotonic() - t0, 1)
    if not done:
        bus.send(push, bus.make("cmd.cancel", "bench", turn_id=tid))
        return False, secs
    cond = {k: v for k, v in (task.get("success") or {}).items() if v}
    if not cond:
        return True, secs
    q = bus.req(req_port)
    try:
        r = bus.request(q, bus.make("req.wait_for", "bench", condition=cond, timeout_s=3), 8)
        return bool(r.data.get("ok")), secs
    except bus.BusTimeout:
        return False, secs
    finally:
        q.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    tasks = yaml.safe_load((ROOT / "tests" / "bench" / "tasks.yaml").read_text(encoding="utf-8"))["tasks"]
    if args.only:
        keep = set(args.only.split(","))
        tasks = [t for t in tasks if t["id"] in keep]
    push = bus.push(settings.ports.agent_pull)
    sub = bus.sub(settings.ports.agent_pub, ("out.speak",))
    time.sleep(0.5)
    out = ROOT / "logs" / f"bench-{datetime.now():%Y%m%d-%H%M}.csv"
    out.parent.mkdir(exist_ok=True)
    passed_tasks = 0
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["task", "run", "ok", "seconds"])
        for t in tasks:
            oks = 0
            for i in range(args.repeat):
                ok, secs = run_one(t, push, sub, settings.ports.desktop_rep)
                w.writerow([t["id"], i + 1, ok, secs])
                f.flush()
                oks += ok
                print(f"{t['id']:<22} run {i + 1}: {'ok ' if ok else 'FAIL'} {secs:>6}s")
            passed_tasks += oks >= max(1, round(args.repeat * 0.8))
    print(f"\n{passed_tasks} of {len(tasks)} tasks passed at least 80% of runs. Results: {out}")


if __name__ == "__main__":
    main()
