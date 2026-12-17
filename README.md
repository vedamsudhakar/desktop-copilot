# Desktop copilot

A Windows voice copilot that keeps a live picture of your screen (through Windows UI Automation, with pixels and OCR as backup) and acts on spoken commands: open apps, click, type, draw, and speak up when something changes.

The full design and the step-by-step build guide are in [docs/PLAN.md](docs/PLAN.md). Rules for Claude Code are in [CLAUDE.md](CLAUDE.md).

## Status

| Phase | State |
| --- | --- |
| 1 Foundations (config, logging, schemas, bus, supervisor, DPI, tree dump) | Written; unit tests pass on Linux; needs the Windows checks below |
| 2 Eyes, 3 Hands and brain, 4 Voice, 5 Drawing and alerts, 6 Hardening | Not started: placeholder modules name their step |

## First run on Windows

```powershell
git clone https://github.com/vedamsudhakar/desktop-copilot.git
cd desktop-copilot
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pytest                                 # unit tests, should all pass
python -m copilot.supervisor           # starts desktop, agent and voice stubs; Ctrl+C to stop
```

While the supervisor runs, end one `python.exe` child in Task Manager: it should come back within 8 seconds, and `logs\supervisor.jsonl` shows `restart scheduled` then `started`.

Then the Step 1.4 check: run `python tools\dump_tree.py`, switch to Notepad within 3 seconds, and repeat for Paint, File Explorer, Chrome and Settings. Record element counts and times in `docs/notes/tree-dumps.md`. Each should be under 300 ms.

## Continuing with Claude Code

Open Claude Code in this folder and give it one step at a time:

```
Read docs/PLAN.md and CLAUDE.md. Implement Step 2.1 only. Run its tests and its Done-when check, then stop and report.
```

## Layout

```
copilot/            config, log, schemas, bus, dpi, supervisor, stub
copilot/desktop/    screen monitor + action engine (Phase 2-3, 5)
copilot/agent/      Claude brain, tools, safety, recipes (Phase 3, 5, 6)
copilot/voice/      hotkey, mic, VAD, speech-to-text, text-to-speech (Phase 4)
tools/dump_tree.py  prints the UIA tree of the front window
tests/unit/         run with: pytest
tests/gui/          need a real desktop: pytest tests/gui -m gui
config.toml         every setting
```
