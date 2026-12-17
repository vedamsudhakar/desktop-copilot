# Failure drills (Step 6.3)

Automated: `pytest tests/gui/test_chaos.py -m gui` (each process killed and restarted).

Manual, with the copilot running (`python -m copilot supervisor`):

| Drill | How | Expected |
| --- | --- | --- |
| Frozen app | Open a big file in an app, start a command on it, then make the app hang (e.g. a long Save) | The tool times out (`... took longer than Ns`), the copilot says so; nothing else freezes |
| Mic unplugged | Unplug the mic while idle, press the hotkey | `logs/voice.jsonl` shows the error and the process restarts; typed commands (`python -m copilot cli`) still work |
| Offline | Turn Wi-Fi off, give a command | Spoken: "I can't reach Claude right now..." |
| 150% scaling | Settings > Display > Scale 150%, ask it to click something | The click lands on the element |
| Kill switch | Ask it to draw a frog, press Ctrl+Alt+Esc mid-stroke | Drawing stops within 200 ms, it says "Stopped." |
| Hands on mouse | While it draws, move the mouse | It stops and says you moved the mouse |

Record date, result and notes below.

| Date | Drill | Result | Notes |
| --- | --- | --- | --- |
