# Desktop copilot build plan

Dec 17, 2026 · @Sudhakar Vedam

## Vision and goals

Build a Windows voice copilot that always knows what is on screen and can act on it within a second of being asked. It runs in the background, listens for your voice, reads the screen through Windows UI Automation (with pixels only as a fallback), and clicks, types and draws for you.

Example commands it must handle:

- “Open Visual Studio and create a new console project.”
- “Open Paint and draw a frog.”
- “What’s that error in the terminal?”
- “Tell me when the download finishes.” (a proactive alert from a screen event)

Success criteria for version 1:

| Measure | Target |
| --- | --- |
| Screen context ready when you finish speaking | under 50 ms (already cached) |
| Voice reply starts after you stop talking | under 1.2 s |
| Simple app task (open app, click a menu item) | under 3 s, 95% success |
| Multi-step task (new VS project, save a file) | 85% success without help |
| Idle CPU use of the background monitor | under 3% |
| Crashes per 8-hour day | zero; every part restarts itself |

## Architecture overview

Four processes (supervisor; desktop, which holds the screen monitor and action engine; agent; voice) share one local message bus: the screen monitor keeps state ready, the agent decides, and the action engine does and checks the work.

*Diagram: The agent reads cached screen state and acts through one verified engine (copilot architecture · 6 processes on one local bus)*

When you speak, the agent already has the screen state, so the only waits are speech recognition and the model. Screen events also reach the agent unprompted, which is how alerts like “your build failed” work.

## Screen monitor

The monitor keeps a live “screen state” in memory so the agent never waits for a screenshot. It has three layers, cheapest first.

**Layer 1 — UI Automation (primary eyes).** Windows exposes every window, button, menu and text box with its name, type, position and state.

- Subscribe to UIA events instead of polling: focus changed, window opened/closed, structure changed, property changed (name, value, toggle state).
- Keep a cached tree of the foreground window only, 4–6 levels deep; refresh a subtree when an event touches it.
- Store each element as: id, name, control type, automation id, bounding box, enabled/visible, value text.
- Library: `uiautomation` (Python, event support) or `pywinauto` with the `uia` backend; move hot paths to C# or Rust later if needed.
- Run UIA calls on a dedicated thread: UIA is COM-based and slow apps can block a call for seconds. Every call gets a timeout.

**Layer 2 — Pixel change detection (OpenCV).** For apps that expose nothing useful (games, canvases, Electron apps with thin trees, remote desktops).

- Capture with `dxcam` (Desktop Duplication API, 60+ fps, GPU) or `mss` as fallback.
- Sample at 2–5 fps normally; downscale to 1/4 size and compare with `cv2.absdiff` + threshold + contour grouping.
- Changed regions above a size threshold become “region changed” events with a bounding box.
- Hash each region (perceptual hash) to ignore blinking cursors, clocks and spinners.

**Layer 3 — OCR and vision on demand.** Only for changed regions or when the agent asks.

- OCR: Windows built-in OCR (`Windows.Media.Ocr`, fast, offline) first; PaddleOCR or EasyOCR for harder text.
- Vision model: send one cropped region, never the full screen, unless the agent explicitly needs the whole picture.

**Screen state object** (what the agent reads):

| Field | Example |
| --- | --- |
| Foreground app and window title | `mspaint.exe` — “Untitled - Paint” |
| Focused element | Edit box “File name” |
| Visible interactive elements | top 50 buttons/menus with names and boxes |
| Open windows list | VS Code, Chrome, Paint |
| Recent events (last 30 s) | “Download complete” toast appeared |
| OCR text of changed regions | terminal: “error CS1002: ; expected” |

**Event bus.** Every change is published as a typed event (`window.opened`, `focus.changed`, `text.changed`, `region.changed`, `notification.shown`). The agent subscribes with filters, so “tell me when the download finishes” becomes a watch rule, not a loop.

## Action engine

The agent never moves the mouse blindly: every action targets an element from the screen state, and every action is checked afterwards.

Action order of preference (most reliable first):

1. **Direct launch / command** — start apps with `os.startfile`, a known path, or the Start-menu search (`Win`, type name, `Enter`). Use app-specific APIs when they exist (VS: `devenv /command`, VS Code: CLI, Office: COM).
2. **UIA patterns** — `Invoke` (press a button), `Value` (set text), `SelectionItem`, `ExpandCollapse`, `Toggle`. No mouse needed, works even if the window is partly hidden.
3. **Keyboard shortcuts** — `Ctrl+S`, `Alt` menus, via `SendInput`.
4. **Mouse at element centre** — click the bounding box of a named element.
5. **Mouse at pixel coordinates from vision** — last resort, always followed by a screenshot check.

**Drawing (Paint, whiteboards).** The model returns a drawing plan as strokes in a 0–1000 coordinate space: lines, polylines, circles, ellipses, fills, each with a colour and brush. The engine:

- finds the canvas rectangle through UIA, maps 0–1000 to canvas pixels;
- selects tool and colour via UIA buttons;
- draws each stroke with press, many small moves (every 3–5 px), release — using `SendInput` for smooth paths;
- takes one screenshot of the canvas at the end, sends it to the vision model, and applies up to two rounds of corrections.

**Verification after every step.** Each action declares an expected result (“window titled *New Project* appears”, “text box contains *hello*”). The engine waits for the matching event, up to a timeout (default 3 s). No match → retry once with the next method down the list → then report the failure to the agent with the current screen state.

**Safety rails in the engine itself:** a global hotkey (`Ctrl+Alt+Esc`) stops all actions instantly; the mouse cursor moving by hand pauses the agent; an allow-list of apps it may control.

## Voice loop

The voice loop streams every stage so the copilot starts speaking before it has finished thinking.

1. **Wake / push-to-talk** — a hotkey (simplest, most reliable) plus an optional wake word with openWakeWord or Porcupine.
2. **Microphone capture** — `sounddevice`, 16 kHz mono, 20–30 ms frames into a ring buffer.
3. **Voice activity detection** — Silero VAD decides speech start and end; end-of-turn after \~500–700 ms of silence (tunable).
4. **Speech to text** — `faster-whisper` locally (small or medium model on GPU) or a streaming cloud STT (Deepgram, AssemblyAI) for lowest latency. Stream partial transcripts.
5. **Agent** — receives the transcript plus the cached screen state at the moment you stopped talking.
6. **Text to speech** — streamed sentence by sentence: Piper or Kokoro locally, or ElevenLabs / OpenAI / Cartesia in the cloud.
7. **Playback** — through an audio queue that can be cut instantly.

**Barge-in.** If VAD hears you while the copilot is speaking, playback stops within 200 ms and the agent’s current turn is cancelled. Use echo cancellation (WebRTC AEC, or headphones in v1) so it does not hear itself.

**Shortcut.** Pipecat or LiveKit Agents provide steps 2–7 as a ready pipeline. Version 1 builds its own small loop instead (Build guide, Phase 4), because Pipecat’s model services expect an API key; Pipecat stays an option for later.

**Latency budget (target \~1.2 s to first audio):**

| Stage | Budget |
| --- | --- |
| End-of-turn detection | 500 ms |
| Final transcript | 150 ms |
| Screen state lookup | under 50 ms |
| Model first token | 350 ms |
| First sentence of speech synthesised | 150 ms |

## Agent brain

The agent is an LLM with tool calling that runs an observe → plan → act → verify loop, with the screen state already in its context.

**Tools it gets (summary; the Build guide’s tool table is the final list):**

| Tool | What it does |
| --- | --- |
| `get_screen_state()` | Returns the cached state: active app, focused element, visible controls, recent events |
| `find_element(query)` | Fuzzy search of the UIA tree by name, type or role |
| `launch_app(name)` | Opens an app by name or path |
| `click(element_id)` / `type_text(element_id, text)` / `press_keys(keys)` | Act on a specific element |
| `draw(strokes)` | Draws a stroke plan on the active canvas |
| `look(region?)` | Screenshot of a region or window, sent to the vision model |
| `read_text(region)` | OCR of a region |
| `watch(condition, message)` | Registers an event rule, e.g. notify when a window titled “Download complete” appears |
| `speak(text)` | Says something mid-task (“Opening Visual Studio now”) |

**Two speeds of model.** A fast model (Claude Haiku-class) handles chat and single-step commands. A stronger model (Claude Sonnet / Opus-class) takes multi-step tasks and drawing plans. A router picks by task type. In version 1 the brain is one Claude Code session on your subscription; the two-model API brain comes in Step 6.4.

**Context discipline.** Send the compact screen state (≤ 2–3k tokens: top elements only) with every turn, not the full tree. Images only when `look` is called.

**Skills / recipes.** Store successful action sequences per app (“new C# console project in VS 2022”) as recipes. Next time the agent replays the recipe and only falls back to reasoning if a step fails. This is the biggest speed win after UIA.

**Memory.** Short-term: last 20 turns + last 30 s of screen events. Long-term: user preferences, app paths, recipes, in SQLite.

## Robustness, safety and permissions

Each part runs as its own process under a small supervisor, so one crash never takes down the rest.

**Robustness**

- **Process isolation:** desktop (screen monitor + action engine), agent and voice are separate processes talking over a local message bus (ZeroMQ or a localhost WebSocket). The supervisor restarts any that die or stop sending heartbeats (every 2 s).
- **Timeouts everywhere:** every UIA call, model call and action has one. A hung app never freezes the copilot.
- **Degraded modes:** no internet → local STT/TTS, typed input still works, and the copilot says it can’t reach Claude; UIA tree empty → switch to pixel + OCR for that window; mic missing → typed input in the tray window.
- **DPI and multi-monitor:** declare per-monitor DPI awareness at start-up; convert all coordinates through one function; test at 100%, 125%, 150% scaling.
- **Elevated apps:** a normal process cannot control admin windows (UIPI). Detect this and say so out loud instead of failing silently.
- **Logging:** structured JSON logs of every event, decision and action, plus an optional screen snapshot on failures, for replay and debugging.

**Safety and privacy**

- Confirm out loud before irreversible actions: sending messages or email, deleting files, purchases, submitting forms, closing unsaved work.
- Never type passwords or payment details; mask password fields (UIA `IsPassword`) out of the screen state and OCR.
- App deny-list (banking, password managers) where the monitor records nothing.
- Screen data stays in memory and is not saved to disk by default; images go to a cloud model only on `look`.
- Visible indicator: a tray icon that changes colour when listening, watching or acting.
- Kill switch hotkey, and a “pause watching” toggle.

## Tech stack and project structure

Python 3.11+ for everything in v1; move only measured hot spots to C# or Rust later.

| Area | Choice | Fallback |
| --- | --- | --- |
| UI tree + events | `uiautomation` | `pywinauto` (uia backend), `comtypes` direct |
| Screen capture | `dxcam` | `mss` |
| Change detection | OpenCV (`opencv-python`), `imagehash` | — |
| OCR | Windows.Media.Ocr via `winsdk` | PaddleOCR |
| Input | `SendInput` via `pywin32` / `ctypes` | `pyautogui` |
| Voice pipeline | Own loop (Build guide, Phase 4) | Pipecat (later) |
| VAD | Silero VAD | WebRTC VAD |
| STT | `faster-whisper` | Deepgram streaming |
| TTS | Piper / Kokoro | ElevenLabs, Cartesia |
| LLM | Claude Code session via claude-agent-sdk (subscription) | Claude API with an API key (Step 6.4) |
| Process bus | ZeroMQ | localhost WebSocket |
| Storage | SQLite | — |
| Tray UI | `pystray` + a small PySide6 window | — |
| Packaging | PyInstaller or Nuitka, auto-start via Task Scheduler | — |

The repository layout is defined once, in the Build guide below.

## Phased roadmap

Twelve weeks for one developer working part-time, in six two-week phases; each phase ends with a measurable gate.

*Diagram: A usable voice copilot by week 8, hardened by week 12 (roadmap · 6 phases over 12 weeks, one gate each)*

Build the eyes before the voice: a fast, correct screen state is what everything else depends on, and it can be tested with typed commands long before speech works.

## Build guide for Claude Code

This section is the executable spec: Claude Code can build the copilot by doing the steps below in order, one per session, and checking each step’s “Done when” before moving on. Every decision is fixed here; where this section and earlier sections differ, this section wins.

### How to use this guide

1. Export this doc as Markdown and save it in the repo as `docs/PLAN.md`.
2. Open a terminal in the repo folder and start Claude Code.
3. Give it one step at a time, for example: `Read docs/PLAN.md and CLAUDE.md. Implement Step 2.3 only. Run its tests and its Done-when check, then stop and report.`
4. Tick the step here when its check passes. Never start a step whose earlier steps are unticked.

### Fixed decisions

| Topic | Decision |
| --- | --- |
| OS | Windows 10 or 11, 64-bit only |
| Language | Python 3.11 (64-bit), type hints everywhere, `asyncio` for I/O |
| Brain (v1) | Claude Code session through the Python `claude-agent-sdk`, signed in with your Claude subscription. Personal use on your own PC only |
| Brain (later) | Claude API with an API key (`ApiBrain`), same tools. Required before sharing the app with anyone |
| Reading the screen | `SetWinEventHook` (ctypes) for change triggers + `uiautomation` to read elements |
| Pixels | `dxcam` capture, OpenCV diff; Windows OCR via `winsdk` |
| Input | `SendInput` via `ctypes`; UIA patterns first |
| Voice | Own loop: `sounddevice` + `silero-vad` + `faster-whisper` + `piper-tts`. No Pipecat in v1 |
| Process links | ZeroMQ on `127.0.0.1`, JSON messages validated with `pydantic` v2 |
| Storage | SQLite file `data/copilot.db` |
| Tests | `pytest`; tests that need a real desktop are marked `@pytest.mark.gui` |
| Logs | JSON lines in `logs/<process>.jsonl`, one object per event |

### Processes

Four processes, started and watched by the supervisor. The screen monitor and the action engine share one process (“desktop”), because UI Automation element handles cannot cross processes.

| Process | Entry command | Holds |
| --- | --- | --- |
| supervisor | `python -m copilot.supervisor` | starts the others, heartbeats, restarts, tray icon, kill switch |
| desktop | `python -m copilot.desktop` | screen monitor (events, UIA cache, pixels, OCR) + action engine |
| agent | `python -m copilot.agent` | Claude brain, tools, recipes, memory, safety policy |
| voice | `python -m copilot.voice` | hotkey, mic, VAD, speech-to-text, text-to-speech, barge-in |

### Ports and messages

| Port | Socket | Owner → users | Carries |
| --- | --- | --- | --- |
| 7700 | PULL | supervisor ← all | `heartbeat` every 2 s |
| 7701 | PUB | desktop → agent | `event.*` screen events |
| 7702 | REP | desktop ↔ agent | `req.*` / `resp.*` (state, actions, look, OCR) |
| 7703 | PULL | agent ← voice, CLI | `cmd.user_text`, `cmd.cancel` |
| 7704 | PUB | agent → voice, tray | `out.speak`, `out.status` |
| 7705 | PUB | supervisor → all | `ctl.stop_all`, `ctl.pause_watch`, `ctl.resume_watch` |

Every message is one JSON object: `{"type": str, "ts": float, "source": str, "data": object}`. Message types: `heartbeat`; `event.foreground_changed`, `event.window_opened`, `event.window_closed`, `event.focus_changed`, `event.name_changed`, `event.value_changed`, `event.region_changed`, `event.notification`, `event.watch_fired`; `cmd.user_text {text, turn_id, source: "voice"|"typed"}`, `cmd.cancel {turn_id}`; `out.speak {text, turn_id, final}`, `out.status {state: "idle"|"listening"|"thinking"|"acting"}`; `req.<tool name>` / `resp.<tool name>` matching the tool table below; `ctl.*` as above.

### ScreenState (what the agent sees)

```json
{
  "ts": 1765969200.12,
  "foreground": {"hwnd": 132456, "pid": 8120, "process": "mspaint.exe", "title": "Untitled - Paint", "rect": [0, 0, 1920, 1040]},
  "focused": {"id": "e7", "name": "Canvas", "control_type": "Pane"},
  "elements": [
    {"id": "e3", "name": "Brushes", "control_type": "Button", "automation_id": "", "rect": [412, 70, 470, 106],
     "enabled": true, "value": null, "patterns": ["Invoke"], "is_password": false}
  ],
  "windows": [{"hwnd": 132456, "process": "mspaint.exe", "title": "Untitled - Paint", "minimized": false}],
  "recent_events": [{"type": "event.window_opened", "ts": 1765969199.8, "data": {"title": "Untitled - Paint"}}],
  "dpi_scale": 1.25
}
```

Rules: at most 60 elements (visible, on-screen, interactive or named panes first); `value` cut to 200 characters; password fields keep their name but `value` is always null; rects in physical pixels; `recent_events` covers the last 30 seconds, at most 30 items; element ids (`e1`, `e2` …) are valid until the next snapshot, and the desktop process keeps the id → UIA element map.

### Agent tools (MCP server “desktop”)

Each tool is an `@tool` in `copilot/agent/tools.py`; its handler sends `req.<name>` to port 7702 and returns the reply. Action tools return an ActionResult: `{ok, method_used, verified, detail}`.

| Tool | Arguments | Returns |
| --- | --- | --- |
| `get_screen_state` | — | ScreenState |
| `find_elements` | `query`, `control_type?`, `limit=10` | elements matching by fuzzy name (searches the full foreground tree, not just the top 60) |
| `launch_app` | `name` | ActionResult + `hwnd`, `title` |
| `focus_window` | `title_contains` | ActionResult |
| `click` | `element_id`, `double=false` | ActionResult |
| `set_text` | `element_id`, `text`, `submit=false` | ActionResult |
| `type_text` | `text` | ActionResult (types into the focused element) |
| `press_keys` | `keys` like `"ctrl+s"` | ActionResult |
| `scroll` | `element_id?`, `clicks` (+ down, − up) | ActionResult |
| `draw` | `canvas_id`, `strokes` | ActionResult |
| `look` | `target`: `"window"`, `"screen"` or an element id | PNG image, long side ≤ 1280 px |
| `read_text` | `element_id` or `rect` | OCR text |
| `wait_for` | `condition`, `timeout_s=5` | `{ok, waited_s}` |
| `watch` / `unwatch` | `condition`, `message` / `watch_id` | `watch_id` / `{ok}` |
| `speak` | `text` | `{ok}` (sends `out.speak` at once) |
| `confirm` | `question` | \`{answer: "yes" |

`condition` is an object with any of `window_title_contains`, `element_name`, `text_contains`, `process`; all given keys must match. A stroke is `{"color": "#2e8b3e", "width": 3, "points": [[x, y], …]}` with x and y from 0 to 1000 across the canvas; `{"circle": [cx, cy, r]}` and `{"ellipse": [cx, cy, rx, ry]}` are also accepted and turned into points by the engine.

### Repository layout

```
desktop-copilot/
  CLAUDE.md               rules for Claude Code (text below)
  README.md
  requirements.txt
  config.toml             all settings; no settings hard-coded elsewhere
  docs/PLAN.md            this document
  copilot/
    config.py             loads config.toml into a pydantic Settings object
    log.py                JSON-lines logger: get_logger(process_name)
    schemas.py            Msg, ScreenState, Element, ActionResult, Condition, Stroke
    bus.py                ZeroMQ helpers: pub, sub, req, rep, push, pull, heartbeat()
    dpi.py                per-monitor DPI awareness, coordinate helpers
    supervisor.py         process manager, tray icon, kill switch hotkey
    desktop/
      __main__.py         starts monitor threads + request server
      winevents.py        SetWinEventHook thread -> raw events
      uia_reader.py       reads a window's UIA tree -> list[Element]
      state.py            ScreenStateStore: snapshot, id map, history, watches
      pixels.py           dxcam + OpenCV region-change detector
      ocr.py              Windows.Media.Ocr wrapper
      server.py           REP on 7702: dispatches req.* to handlers
      actions/
        launcher.py       launch_app, focus_window
        uia_actions.py    click, set_text via UIA patterns
        input.py          SendInput keyboard, mouse, scroll
        drawing.py        stroke plan -> mouse drags on a canvas
        verify.py         wait_for(condition, timeout)
    agent/
      __main__.py         PULL 7703 loop -> Brain -> PUB 7704
      cli.py              typed REPL: python -m copilot.agent.cli
      tools.py            @tool definitions, create_sdk_mcp_server("desktop")
      brain.py            Brain protocol + BrainEvent types
      brain_claude_code.py  Claude Agent SDK implementation
      brain_api.py        Claude API implementation (Step 6.4)
      prompt.md           system prompt
      safety.py           allow/deny lists, actions needing confirm
      recipes.py          save and replay working action sequences
      memory.py           SQLite: preferences, app paths, recipes
    voice/
      __main__.py         voice loop
      hotkey.py, mic.py, vad.py, stt.py, tts.py
  tools/dump_tree.py      prints the UIA tree of the front window
  tests/unit/  tests/gui/  tests/bench/tasks.yaml
  data/  logs/            git-ignored
```

### CLAUDE.md (create this file exactly)

```markdown
# Desktop copilot — rules for Claude Code
- The spec is docs/PLAN.md, section "Build guide for Claude Code". Follow it exactly.
- Do one step per session. Do not start a step unless asked.
- A step is finished only when its tests pass and its "Done when" check passes. Report the evidence.
- Never change a contract (ports, message types, ScreenState, tool names, arguments)
  without asking first. If the spec is unclear, stop and ask.
- Windows only. Python 3.11. Type hints on every function. No module over 400 lines.
- New dependency: add it to requirements.txt with a minimum version, and say why.
- Settings live in config.toml and copilot/config.py only.
- Log with copilot.log.get_logger; never print() outside CLIs and tools/.
- Every external call (UIA, COM, ZeroMQ request, model call, subprocess) has a timeout.
- Never type, read or log password fields. Never send screenshots except through the look tool.
- Run: pytest tests/unit before finishing any step; tests/gui when the step says so.
```

### Phase 0 — Set up the PC (about 1 hour, by you)

- [ ] **0.1 Install the basics.** Python 3.11 64-bit from python.org (tick “Add to PATH”), Git for Windows, VS Code. Check: `py -3.11 --version` and `git --version` both print versions.
- [ ] **0.2 Install Claude Code and sign in.** In PowerShell: `irm https://claude.ai/install.ps1 | iex`, then run `claude` and sign in with your Claude subscription. Check: `claude -p "reply with OK"` prints OK.
- [ ] **0.3 Create the repo.** `mkdir desktop-copilot`, `cd desktop-copilot`, `git init`, `py -3.11 -m venv .venv`, `.venv\Scripts\activate`. Save this doc as `docs/PLAN.md` and create `CLAUDE.md` from the block above.
- [ ] **0.4 Hand over to Claude Code.** Start `claude` in the folder and give it Step 1.1.

### Phase 1 — Foundations (weeks 1–2)

- [ ] **1.1 Skeleton, config, logging.** Create every folder and empty module from the layout, `requirements.txt` (pydantic>=2.7, pyzmq>=26, uiautomation>=2.0.20, pywin32>=306, pytest>=8, rapidfuzz>=3, tomli-w>=1.0), `config.toml` with sections `[ports]`, `[monitor]`, `[agent]`, `[voice]`, `[safety]` holding every value named in this guide, `copilot/config.py`, `copilot/log.py`. Test: `pytest tests/unit/test_config.py` (loads config, missing key raises a clear error). Done when: `python -c "import copilot.config as c; print(c.settings.ports.desktop_rep)"` prints `7702`.
- [ ] **1.2 Message schemas and bus.** `schemas.py` with pydantic models for Msg, Element, ScreenState, ActionResult, Condition, Stroke exactly as specified above. `bus.py` with thin wrappers; every receive takes a timeout; JSON in and out. Test: `tests/unit/test_bus.py` runs PUB/SUB, REQ/REP and PUSH/PULL round trips in one process. Done when: tests pass and a bad message is rejected with a validation error, not a crash.
- [ ] **1.3 Supervisor.** `supervisor.py` starts desktop, agent and voice as subprocesses (each may be a stub that only sends heartbeats for now), restarts any process that exits or misses 3 heartbeats (6 s), with back-off 1 s, 2 s, 4 s up to 30 s, and logs every restart. Test: `tests/unit/test_supervisor.py` with a dummy child that crashes. Done when: killing the desktop stub in Task Manager makes it come back within 8 s, shown in `logs/supervisor.jsonl`.
- [ ] **1.4 DPI and the tree dump tool.** `dpi.py` calls `SetProcessDpiAwareness(2)` at import in every process. `tools/dump_tree.py` waits 3 s, then prints the front window’s UIA tree (control type, name, automation id, rect) to depth 6 and the time taken. Uses `uiautomation`, one `UIAutomationInitializerInThread` per thread. Done when: run on Notepad, Paint, File Explorer, Chrome and Settings; each prints a sensible tree in under 300 ms; results noted in `docs/notes/tree-dumps.md`.

### Phase 2 — Eyes: the screen monitor (weeks 3–4)

- [ ] **2.1 Window event hook.** `desktop/winevents.py` runs a thread with `SetWinEventHook(..., WINEVENT_OUTOFCONTEXT)` and a Windows message loop, for `EVENT_SYSTEM_FOREGROUND` (0x0003), `EVENT_OBJECT_CREATE` (0x8000), `EVENT_OBJECT_DESTROY` (0x8001), `EVENT_OBJECT_SHOW` (0x8002), `EVENT_OBJECT_FOCUS` (0x8005), `EVENT_OBJECT_NAMECHANGE` (0x800C), `EVENT_OBJECT_VALUECHANGE` (0x800E). It puts raw events on a `queue.Queue`; it does no UIA work itself. Done when: a test script prints a line within 100 ms each time you switch windows or open Notepad.
- [ ] **2.2 UIA reader.** `desktop/uia_reader.py`: `read_window(hwnd, max_depth=6, max_nodes=800, timeout_s=1.5) -> list[Element]` on a dedicated UIA thread; skips offscreen elements; fills `patterns` from the supported patterns; masks password values. Element ids are assigned by the store, not here. Test: `tests/gui/test_uia_reader.py` opens Notepad, finds the edit area and the “File” menu. Done when: the test passes and Paint reads in under 300 ms.
- [ ] **2.3 State store and debounce.** `desktop/state.py`: `ScreenStateStore` turns raw events into `event.*` messages, re-reads only the foreground window, debounced 100 ms after the last event, and keeps `recent_events` (30 s, 30 items) and the id → element map. It publishes events on 7701. Test: unit tests with fake events for debounce and history trimming. Done when: `get_screen_state` returns in under 50 ms at any time, measured over 200 calls while switching apps.
- [ ] **2.4 Request server.** `desktop/server.py`: REP on 7702 with handlers `get_screen_state`, `find_elements` (rapidfuzz over the full foreground tree, read on demand), `read_text`, `look`; unknown requests return `{ok: false, detail}`; each handler has a 3 s timeout. Done when: `python -m copilot.desktop` runs and a small client prints the ScreenState JSON of whatever app is in front.
- [ ] **2.5 Pixel watcher.** `desktop/pixels.py`: `dxcam.create(output_color="BGR")`, 3 frames per second (`[monitor] pixel_fps`), downscale ×0.25, grayscale, `cv2.absdiff`, threshold 25, dilate, contours; regions smaller than 0.5% of the screen are ignored; a perceptual hash per region suppresses repeats within 2 s (cursor blink, clocks). Publishes `event.region_changed {rect}`. Falls back to `mss` if dxcam fails. Paused by `ctl.pause_watch`. Done when: playing a video gives region events only for the video area, and idle CPU of the desktop process stays under 3% in Task Manager over 5 minutes.
- [ ] **2.6 OCR and look.** `desktop/ocr.py` with `winsdk` `Windows.Media.Ocr` (language from Windows settings). `look` captures the window, screen or element rect, resizes to long side 1280 px, PNG. Done when: `read_text` on a Command Prompt window returns its visible text, and `look` returns a PNG under 1 MB.
- [ ] **2.7 Notifications and watches.** Toasts are detected as new top-level windows of class `Windows.UI.Core.CoreWindow` from `ShellExperienceHost.exe` and published as `event.notification {title, text}`. `watch(condition, message)` is stored in `ScreenStateStore`; every new event is checked against active watches; a match publishes `event.watch_fired {watch_id, message}` and removes the watch. Done when: a watch on `text_contains: "Completed"` fires within 1 s when a download finishes in Chrome.

### Phase 3 — Hands and brain, typed commands (weeks 5–6)

- [ ] **3.1 Input layer.** `actions/input.py`: `key_combo("ctrl+s")`, `type_unicode(text)` (KEYEVENTF\_UNICODE, 5 ms between characters), `move(x, y)`, `click(x, y, button, double)`, `drag(points, step_px=4, step_ms=6)`, `scroll(clicks)` — all via `SendInput` in physical pixels. Done when: a GUI test types “hello తెలుగు” into Notepad exactly.
- [ ] **3.2 UIA actions.** `actions/uia_actions.py`: `click(id)` uses InvokePattern, else Toggle, else SelectionItem, else ExpandCollapse, else mouse click at the rect centre; `set_text(id, text, submit)` uses ValuePattern, else focus + select all + `type_unicode`; then Enter if `submit`. Each returns ActionResult with `method_used`. Done when: GUI tests press Notepad’s File menu by name and set text in the Save dialog’s file name box.
- [ ] **3.3 Launcher.** `actions/launcher.py`: `launch_app(name)` tries, in order: the `[agent.apps]` map in config (name → path), an index of Start-menu `.lnk` files (both `%ProgramData%` and `%AppData%` Start Menu folders, fuzzy match), then Win key + type name + Enter. It then waits for `event.window_opened` from that process (8 s). `focus_window` uses `SetForegroundWindow` with the Alt-key workaround. Done when: “paint”, “notepad”, “visual studio”, “chrome” each open and the window is focused.
- [ ] **3.4 Verify.** `actions/verify.py`: `wait_for(condition, timeout_s)` subscribes to events and also re-checks the current state every 200 ms. Every action handler accepts an optional `expect` condition and sets `verified`. Done when: unit tests with fake state pass for match, timeout and partial match.
- [ ] **3.5 Tools.** `agent/tools.py` defines every tool in the tool table with `@tool`, each sending `req.<name>` to 7702 with a 10 s timeout and returning text JSON (or an image block for `look`); errors come back with `is_error: True` and a message saying what to try next. Wrap them with `create_sdk_mcp_server(name="desktop", version="1.0.0", tools=[...])`. Done when: a unit test calls each handler against a fake REP server.
- [ ] **3.6 Brain on Claude Code.** `agent/brain.py` defines `Brain` with `async def turn(text: str, turn_id: str) -> AsyncIterator[BrainEvent]` and `async def cancel()`, where BrainEvent is `TextDelta`, `ToolCall`, `TurnDone` or `TurnError`. `agent/brain_claude_code.py` keeps one `ClaudeSDKClient` open for the whole run with `ClaudeAgentOptions(system_prompt=<prompt.md>, mcp_servers={"desktop": server}, allowed_tools=["mcp__desktop__*"], disallowed_tools=["Bash", "Write", "Edit", "WebFetch", "WebSearch"], include_partial_messages=True, model=<[agent] model>)`. Each turn sends the user text prefixed with a compact screen summary (foreground app, focused element, last 5 events). `cancel()` calls `interrupt()`. No API key is set; the SDK uses your Claude Code sign-in. Done when: a 10-message conversation keeps context, and time to the first text is logged for each turn.
- [ ] **3.7 System prompt.** `agent/prompt.md` says: you control a Windows PC for the user by voice; always act through tools on element ids from the screen state; prefer `launch_app` and UIA tools over mouse; after each action check `verified`, and on failure try once another way, then explain; keep spoken replies to one or two short sentences; say what you are doing before long tasks; call `confirm` before anything listed in `[safety] confirm_actions`; never read or type passwords. Done when: reviewed by you and saved.
- [ ] **3.8 Agent process and typed CLI.** `agent/__main__.py` pulls `cmd.user_text` from 7703, runs one turn at a time (a new command cancels the running one), publishes `out.status` and streams `out.speak` sentence by sentence (split on `. ! ?` and newlines). `agent/cli.py` sends typed lines to 7703 and prints `out.speak`. Done when: typing “open notepad and write hello” works end to end.
- [ ] **3.9 Benchmark.** `tests/bench/tasks.yaml` holds 30 tasks, each `{id, command, setup?, success: condition, timeout_s}` — for example open Notepad and type a sentence; save it to the Desktop as test.txt; open Paint; open Settings > Bluetooth; new VS console project; rename a file in Explorer; find a word in Chrome. `python -m tests.bench.run --repeat 5` runs them through the CLI path and writes `logs/bench-<date>.csv` with success and seconds. Done when: at least 20 of 30 tasks pass 4 of 5 runs.

### Phase 4 — Voice (weeks 7–8)

- [ ] **4.1 Hotkey and mic.** `voice/hotkey.py` with `pynput`: `[voice] talk_hotkey` (default Ctrl+Alt+Space) starts listening; a tone plays. `voice/mic.py` with `sounddevice`: 16 kHz mono, 32 ms frames into a ring buffer that always keeps the last 0.5 s, so the first word is never cut. Done when: pressing the hotkey records a WAV in `data/debug/` that starts before you began speaking.
- [ ] **4.2 End of speech.** `voice/vad.py` with `silero-vad`: speech starts at probability > 0.5; the turn ends after `[voice] end_silence_ms` (default 600) of silence, or 15 s at most. Done when: on 20 recorded clips the end is detected within 800 ms of your last word every time.
- [ ] **4.3 Speech to text.** `voice/stt.py` with `faster-whisper`: `WhisperModel([voice] stt_model)`, default `small.en` with `device="cpu", compute_type="int8"`; `medium.en` with `device="cuda"` if an NVIDIA GPU is present. The model loads once at start. Sends `cmd.user_text` to 7703. Done when: a 5-second command transcribes in under 700 ms on your PC and 45 of 50 test clips are word-perfect on the command words.
- [ ] **4.4 Text to speech.** `voice/tts.py` with `piper-tts` and voice `[voice] tts_voice` (default `en_US-lessac-medium`, downloaded into `data/voices/`). Subscribes to `out.speak`; synthesises each sentence as it arrives and plays it through a queue. Done when: the first sentence starts playing within 200 ms of arriving.
- [ ] **4.5 Barge-in and status.** While speaking, the mic keeps listening; if VAD hears speech for 300 ms, playback stops at once and `cmd.cancel` goes to the agent. Use headphones in v1; echo cancellation is out of scope. The tray icon colour follows `out.status`. Done when: interrupting a long answer stops it in under 300 ms and the new command runs.
- [ ] **4.6 Latency check.** Log timestamps at end of speech, transcript ready, first `TextDelta`, first audio. `python -m tests.bench.latency` reports the median over 20 spoken commands. Done when: median time from end of speech to first audio is 1.5 s or less. If the Claude Code brain alone takes over 0.8 s to the first text, note it; Step 6.4 is the fix.

### Phase 5 — Drawing, alerts, recipes (weeks 9–10)

- [ ] **5.1 Drawing.** `actions/drawing.py`: find the canvas rect from the element id; map 0–1000 to canvas pixels keeping aspect ratio and a 5% margin; turn circles and ellipses into 48-point polylines; select the brush (`find_elements("Brushes")`) and the colour (Paint’s “Edit colours” dialog, typing the hex) once per colour; drag each stroke with `input.drag`. The prompt tells the model to plan simple drawings as 5–30 strokes. Done when: “draw a frog”, “draw a house” and “draw a sun” each produce a recognisable picture in Paint.
- [ ] **5.2 Draw-check loop.** After `draw`, the prompt has the model call `look(canvas_id)` once, compare with what was asked, and send at most two rounds of correction strokes. Done when: the frog run shows one look and at most two corrections in the log.
- [ ] **5.3 Alerts.** The agent subscribes to 7701 and, on `event.watch_fired`, speaks the watch message without a user turn (it waits if a turn is running). Done when: “tell me when the download finishes” works with the screen locked off and on.
- [ ] **5.4 Recipes.** `agent/recipes.py` + `memory.py`: after a turn where every action was verified, save `{intent, app, steps: [tool calls with element names instead of ids]}` in SQLite. On a new command, the 3 closest recipes by intent (rapidfuzz) go into the turn’s context with the instruction to replay them and resolve names to fresh ids. Done when: the second run of the VS project task takes at least 30% less time than the first.
- [ ] **5.5 Benchmark again.** Done when: `tests.bench.run --repeat 5` passes 26 of 30 tasks (85%).

### Phase 6 — Safety and hardening (weeks 11–12)

- [ ] **6.1 Safety policy.** `agent/safety.py` checks every action tool call before it is sent: `[safety] deny_processes` (default: password managers, banking apps you list) are never read or acted on; `[safety] confirm_actions` (send message or email, delete, buy or pay, submit a form, close a window with unsaved changes, any Run dialog command) need `confirm` first; the Claude Code permission callback denies everything not in `mcp__desktop__*`. Done when: unit tests cover each rule, and “delete this file” asks before acting.
- [ ] **6.2 Kill switch and pause.** `[safety] kill_hotkey` (default Ctrl+Alt+Esc) makes the supervisor publish `ctl.stop_all`: the agent cancels its turn, the desktop releases all keys and mouse buttons, the voice stops playback. Moving the mouse by hand during an action pauses the agent and it asks whether to continue. Tray menu: Pause watching, Resume, Quit. Done when: the kill hotkey stops a drawing mid-stroke within 200 ms.
- [ ] **6.3 Failure drills.** `tests/gui/test_chaos.py`: kill each process during a task (it restarts and the agent says the task was interrupted); freeze the target app (timeouts fire, no hang); unplug the mic (voice logs it and typed input still works); go offline (the agent says it can’t reach Claude); switch display scaling to 150% (clicks still land). Done when: all five drills pass.
- [ ] **6.4 API brain (do before sharing, or if latency misses its target).** `agent/brain_api.py` implements `Brain` with the `anthropic` SDK and `ANTHROPIC_API_KEY`: streaming Messages API, the same tool definitions exported from `tools.py` as JSON schemas, a tool loop of at most 25 steps, `[agent] fast_model` for one-step commands and `[agent] model` for multi-step ones. `[agent] brain = "claude_code" | "api"` picks the backend. Done when: the benchmark passes with either backend set.
- [ ] **6.5 Soak test.** Run the copilot through a normal 8-hour working day. Done when: zero crashes in the logs, memory of each process grows less than 100 MB, no handle leak in Task Manager.
- [ ] **6.6 Package and auto-start.** PyInstaller one-folder build `dist/copilot/`; a Task Scheduler entry starts the supervisor at log-on (not as admin); README covers install, settings, hotkeys and uninstall. Done when: the app starts on a clean user account from the README alone.

### Phase 7 — Wake word “Hey Veda”

The assistant is renamed Veda and starts listening when you say “Hey Veda”, with Ctrl+Alt+Space kept as a backup. Detection runs on your PC only: audio before the wake word is never saved or sent anywhere.

| Topic | Decision |
| --- | --- |
| Engine | [openWakeWord](https://github.com/dscripka/openWakeWord): free, open source, offline, ONNX on Windows |
| Model | A custom `hey_veda.onnx`, trained once with openWakeWord’s Google Colab notebook (under 1 hour, synthetic voices). Until it exists, the built-in `hey_jarvis` model stands in so the code can be built and tested |
| Backup engine | [Picovoice Porcupine](https://picovoice.ai/docs/quick-start/porcupine-python/) custom keyword (`.ppn` from Picovoice Console, needs an AccessKey; check the Free plan terms first). Chosen by one config value |
| Audio | The existing mic stream (16 kHz). Frames are collected into 80 ms chunks of 16-bit PCM for the detector |
| Trigger | Score ≥ `[wake] threshold` (start 0.5) and Silero VAD ≥ `[wake] vad_threshold` (0.5); then ignore new detections for 2 s |
| One breath | “Hey Veda, open Paint” works without a pause: listening starts right after the wake word, and “hey veda” is removed from the transcript |
| Pause | “Hey Veda” … (pause) … “open Paint” also works: a tone plays, and it waits up to 5 s for the command |
| While Veda talks | “Hey Veda” interrupts it (stop speaking, cancel the turn). The threshold rises to 0.7 during playback so its own voice doesn’t trigger it |
| Privacy | Tray menu “Wake word on/off”; the tray icon shows when it is listening for the wake word |
| Targets | ≥ 9 of 10 wake-ups at 1 m in a normal voice; ≤ 1 false wake per hour with a video playing; voice process idle CPU < 5% |

- [ ] **7.1 Wake detector interface.** `copilot/voice/wake.py`: `WakeDetector` with `feed(pcm16: np.ndarray) -> float` (score) and `reset()`; `OpenWakeWordDetector(model_path, threshold, vad_threshold)` using `openwakeword.Model(wakeword_models=[path], vad_threshold=...)`; `PorcupineDetector(keyword_path, access_key)` using `pvporcupine.create(access_key=..., keyword_paths=[...])`; `make_detector(cfg)` picks by `[wake] engine = "openwakeword" | "porcupine" | "off"`. Add `[wake]` to `config.toml` and `copilot/config.py`: `engine`, `model_path` (default `data/wake/hey_veda.onnx`, falls back to `hey_jarvis` if missing, with a log warning), `threshold`, `threshold_while_speaking`, `vad_threshold`, `refractory_s`, `command_wait_s`, `porcupine_keyword_path`; the Porcupine key comes from the `PICOVOICE_ACCESS_KEY` environment variable, never from the config file. Add `openwakeword>=0.6` to requirements; `pvporcupine` stays optional. Test: unit tests with a fake detector for chunking (512-sample frames in, 1280-sample chunks out), threshold and refractory period. Done when: `pytest tests/unit` passes and `python -c "from copilot.voice.wake import make_detector"` works on Windows.
- [ ] **7.2 Wire it into the voice loop.** In `VoiceLoop.step`: while idle and not speaking, convert each frame to int16, feed the detector; on a hit, play the start tone, set state to listening **without** pre-roll, and use `command_wait_s` (5 s) as the no-speech timeout. While speaking, use `threshold_while_speaking`; a hit acts as barge-in (same as the existing path). Skip the detector entirely while listening. Test: unit tests with fake detector scores for: hit → listening; hit during playback → cut speech + `cmd.cancel`; no hit for 2 s after a hit. Done when: with the stand-in model, “Hey Jarvis, open Notepad” works 9 of 10 times.
- [ ] **7.3 Clean the transcript.** `copilot/voice/stt.py` gets `strip_wake(text) -> str`: removes a leading wake phrase and close mishearings (“hey veda”, “hey vida”, “hey vader”, “hey veta”, “a veda”, “hey jarvis”), fuzzy match ≥ 80, plus trailing commas. If nothing is left, keep listening for the command instead of sending an empty one. Test: unit tests for each variant and for “Hey Veda” alone. Done when: tests pass.
- [ ] **7.4 Train “hey veda” (by you, about 1 hour).** Open openWakeWord’s training notebook in Google Colab, set the target phrase to `hey veda` (add `hey vay da` as a spelling hint if early tests miss), run it, and download the `.onnx` file to `data/wake/hey_veda.onnx` on your PC. Done when: the file is in place and the voice log says it loaded `hey_veda`.
- [ ] **7.5 Measure it.** `tools/wake_test.py`: (a) `--record 20` records 20 clips of you saying “Hey Veda” into `data/wake/tests/` and reports how many were detected; (b) `--idle 60` listens for 60 minutes while you play a YouTube video or work normally and counts false wakes. Tune `threshold` in `config.toml` from the results. Done when: ≥ 18 of 20 detected and ≤ 1 false wake in the hour.
- [ ] **7.6 Name and tray.** The system prompt starts “You are Veda, a voice assistant on the user’s Windows PC”; the tray title becomes “Veda: idle / listening / thinking / acting”; tray menu gains “Wake word on/off”. New control messages `ctl.wake_on` and `ctl.wake_off` (add to `CTL_TYPES` in `schemas.py`; the voice process obeys them). Done when: turning the wake word off in the tray stops wake-ups, and the hotkey still works.
- [ ] **7.7 Everyday check.** Use it for a normal working session. Done when: 18 of 20 real commands that start with “Hey Veda” do the right thing, and voice process idle CPU stays under 5% in Task Manager.

If the custom openWakeWord model can’t reach the targets after two rounds of training, switch `[wake] engine` to `porcupine` with a “Hey Veda” keyword from Picovoice Console and repeat 7.5.

### Phase 8 — Feels like a conversation: bubble, smart end of turn, short replies

Veda gets an animated bubble that shows it is listening, decides from your voice whether you have finished instead of stopping at the first pause, and answers in a few words straight after acting.

| Topic | Decision |
| --- | --- |
| Bubble | A round, animated overlay drawn with `tkinter` (comes with Python, no new install): no frame, always on top, never takes focus or appears in Alt+Tab, bottom-right by default, draggable, position remembered |
| Bubble states | Ready: small dim orb, slow breathing. Listening: blue, its ring grows and shrinks with your live voice level (20 times a second). Still listening (you paused mid-sentence): blue with a gentle wait pulse. Thinking: amber, turning arc. Working: pink. Speaking: soft wave, with a caption |
| Captions | Up to two lines under the orb: what it heard (“open Paint”), then what it says; they fade 4 s after the turn ends. On by default, switchable |
| End of turn | [Smart Turn v3](https://github.com/pipecat-ai/smart-turn) (open source, 8 MB ONNX, about 12 ms on a modern CPU, 23 languages including Hindi; not Telugu) listens to how you speak, not just to silence. After 300 ms of quiet it is asked “finished?”; yes → send now; no → keep listening |
| Safety limits | Always stop after 5 s of silence (your choice; change it in config.toml) or 60 s of speech. If the model is missing, fall back to silence plus a word check (a pause after “and”, “the”, “to”, “um”, “so”, “because” waits longer) |
| Short replies | The prompt says: act first, then confirm in one short sentence (“Done.”, “Paint’s open.”); questions get at most two sentences; no “Sure!”, no repeating the request, no step-by-step narration; speak before acting only if the task will take more than about 5 s |
| Hard limit | The agent speaks at most `[agent] max_spoken_words` (default 35) per turn, cut at a sentence end; anything longer is logged so the prompt can be tuned |
| Faster replies | Each turn picks its model: short single-step commands use the fast model (`haiku`), anything multi-step the strong one, switched with the Agent SDK’s `set_model` on the same session |
| Targets | Not cut off mid-sentence in 19 of 20 natural commands with pauses; reply starts within 1.5 s of your last word for simple commands; spoken replies to actions average 8 words or fewer |

- [ ] **8.1 Bubble window.** `copilot/voice/bubble.py`: `Bubble` runs its own `tkinter` main loop on a thread inside the voice process. Round shape via a transparent window colour; `overrideredirect`, `-topmost`; Windows extended styles `WS_EX_NOACTIVATE`, `WS_EX_TOOLWINDOW`, `WS_EX_LAYERED` set through `ctypes` so clicks on other windows never move focus to it. Public, thread-safe API: `set_state(state)`, `set_level(0..1)`, `set_caption(text)`, `show()`, `hide()`. Drag with the left mouse button; position saved to `data/bubble.json`. Add `[bubble]`: `enabled`, `size_px` (72), `captions`, `corner` (“bottom-right”). Test: a unit test for the state-to-colour/animation table and position save/load; `python -m copilot.voice.bubble --demo` cycles through every state for visual review. Done when: the demo shows all states, typing in Notepad keeps working while it animates, and it never appears in Alt+Tab.
- [ ] **8.2 Feed the bubble.** The voice loop calls the bubble directly: listening/still-listening, live level from each mic frame (RMS, smoothed), speaking and its caption. It also subscribes to `out.status` (thinking, working) and `out.speak` (caption). Tray menu gains “Show bubble”; new control messages `ctl.bubble_on` / `ctl.bubble_off`. Done when: during a real command you see listening → thinking → working → speaking in order, and the ring visibly follows your voice.
- [ ] **8.3 Smart end of turn.** `copilot/voice/turn.py`: `TurnDetector.finished(audio: np.ndarray) -> float` running the Smart Turn v3 ONNX model (downloaded once to `data/turn/`) on the last 8 s at 16 kHz. `Endpointer` changes: after `[turn] min_silence_ms` (300) of quiet it asks the detector; probability ≥ `[turn] complete_threshold` (0.5) ends the turn, otherwise it waits and asks again after each further 300 ms; `[turn] max_pause_ms` (5000) always ends it, and max\_utterance\_s rises to 60 (Whisper transcribes long audio in 30 s pieces, so this works). `[turn] engine = "smart_turn" | "silence"`. Fallback word check in `turn.py` when the model can’t load. Test: unit tests with a fake detector for: complete → ends at 300 ms; incomplete then complete → waits; never complete → ends at 5 s; fallback word list. Done when: unit tests pass and the turn model loads on Windows in under 2 s.
- [ ] **8.4 Measure end of turn.** `tools/turn_test.py --record 20`: you say 20 natural commands with pauses in them (“open notepad … and write hello”); it reports how many were cut off early and the average wait after you really finished. Tune `complete_threshold` and `min_silence_ms`. Done when: at most 1 of 20 cut off, and average wait after the real end under 700 ms.
- [ ] **8.5 Short-reply prompt.** Rewrite the “How to talk” part of `copilot/agent/prompt.md` with the rules in the table, plus 6 example exchanges (command → “Done.”, question → one sentence, unclear request → one short question, long task → “Drawing a frog, give me a moment.” then “Done.”). Done when: the 30 benchmark tasks average 8 spoken words or fewer per action turn (count from `logs/agent.jsonl`).
- [ ] **8.6 Spoken-word limit.** `Agent.run_turn` counts words sent to `out.speak`; past `max_spoken_words` it stops speaking at the end of the current sentence and logs `long reply` with the full text. Test: unit test with a fake brain that talks too much. Done when: tests pass.
- [ ] **8.7 Per-turn model.** `ClaudeCodeBrain.turn` calls `choose_model` (already in `brain.py`) and `await client.set_model(...)` before each query, only when the model changes. Log the model per turn. Done when: “open paint” turns log `haiku`, “open paint and draw a frog” logs `sonnet`, and `python -m tests.bench.latency` shows the median first-audio time for simple commands at 1.5 s or less.
- [ ] **8.8 Everyday check.** A normal working session with the bubble on. Done when: you are not cut off mid-sentence, replies feel short, and the bubble never gets in the way of clicking or typing.

#### Conversation mode: awake until “go to sleep”

After “Hey Veda”, Veda stays awake: when it finishes replying it listens again by itself, so follow-up commands need no wake word, and it stays awake for as long as you keep the conversation going, like a voice call, until you send it to sleep.

| Topic | Decision |
| --- | --- |
| Staying awake | After each reply has finished playing (plus 300 ms, so it doesn’t hear its own last word), it listens again automatically. Interrupting Veda while it is talking works best with headphones; echo cancelling for speakers is a later step |
| Going to sleep | Any of “go to sleep”, “sleep”, “that’s all”, “stop listening”, “bye Veda”, “thank you, that’s all” (fuzzy match, handled on the PC, never sent to Claude): it says “Okay, going to sleep.” and plays the sleep tone. Also `from the hotkey or tray. idle_timeout_s is 0 by default, meaning it never dozes off by itself; set it (for example 300) if you want it to` |
| Not meant for Veda | While awake it may hear other people or a video. Very short or unclear speech (Whisper’s no-speech score high, fewer than 2 words except “yes”, “no”, “stop”) is dropped. If Claude judges the words weren’t meant for Veda, it answers with the marker `(silent)` and nothing is spoken |
| Unclear but maybe meant for Veda | Claude asks one short question, such as “Want me to open that?” |
| Bubble | Awake: a soft blue glow between turns, for as long as it is awake; asleep: dim orb. The tray icon shows “awake” too |
| Privacy | While awake, everything said near the mic is transcribed and sent to Claude; say “go to sleep” when you are done, or set idle\_timeout\_s so it dozes off by itself. `[conversation] enabled = false` turns the mode off |
| Settings | `[conversation]`: `enabled`, `idle_timeout_s` (0 = stay awake until told), `sleep_phrases`, `min_words` (2), `no_speech_max` (0.6) |

**Questions wait for your answer.** When Veda asks something (“Should I send this?”, “What should I call it?”), it stays awake even if conversation mode is off: it listens for 15 s (`[conversation] answer_wait_s`), and if you say nothing it asks once more, shorter (“Yes or no?”). The question then stays open for 60 s in total, so a plain “yes” or “no” answers it without “Hey Veda” (the agent’s `confirm_timeout_s` becomes 60). Step 8.9 includes this, with unit tests for: answer within 15 s; silence → one re-ask → answer; no answer at all → “Okay, I won’t.” and the action is not done.

- [ ] **8.9 Awake state.** `VoiceLoop` gets `awake` (bool) and `awake_until` (time). “Hey Veda” or the hotkey sets awake; each new utterance pushes `awake_until` ahead by idle\_timeout\_s (no limit when it is 0). When the last clip of a turn finishes playing (`out.speak` with `final = true`; the player passes `final` in its clip info), an awake loop starts listening after 300 ms with `no_speech_s` set to the time left. When it runs out, play the sleep tone and set asleep. Test: unit tests with fake player and clock for: reply ends → listens again; with a timeout set, that long with nothing → asleep; with 0, still awake after 10 minutes of silence; a new command resets the timer; asleep → does not listen after a reply. Done when: tests pass.
- [ ] **8.10 Sleep phrases.** `copilot/voice/conversation.py`: `is_sleep_phrase(text) -> bool` (fuzzy match ≥ 85 on the phrases in config, after `strip_wake`). A match is not sent to the agent: Veda says “Okay, going to sleep.” through its own text-to-speech and goes asleep. Test: unit tests for each phrase and near-misses (“go to sleep mode settings” is a real command, not a sleep phrase). Done when: tests pass.
- [ ] **8.11 Not-meant-for-me filter.** `Stt.transcribe` also returns Whisper’s highest `no_speech_prob`; while awake, utterances above `no_speech_max` or under `min_words` (except yes/no/stop) are dropped and logged as `ignored`. The prompt gains: “In conversation mode you may hear speech that is not for you. If it is clearly not a request to you, reply with exactly (silent). If it might be, ask one short question.” `Agent.run_turn` speaks nothing when the reply is `(silent)` and skips the final “Done.”. `cmd.user_text` gains `awake: bool` so the agent can add one line of context. Test: unit tests for the filter and the `(silent)` path with a fake brain. Done when: tests pass.
- [ ] **8.12 Conversation check.** A 10-minute session. Done when: 5 follow-up commands in a row work without repeating “Hey Veda”; it is still awake after a few minutes of silence, and “go to sleep” puts it to sleep; with a video talking in the background, at most 1 unwanted reply.

### Claude subscription vs API key

Your Claude subscription covers the copilot only while it runs through your own Claude Code sign-in on your own PC (Steps 3.6 to 6.3). Each turn counts toward your plan’s usage limits, and Claude Code’s agent loop adds some delay per turn. Anthropic does not let third-party products use claude.ai sign-in, so before you give the app to anyone else, switch to the API brain (Step 6.4) with a key from the [Claude Console](https://platform.claude.com), billed separately by usage. Do not run Claude Code with `--bare` for the subscription path: bare mode ignores your sign-in and needs an API key.

Sources: [Run Claude Code programmatically](https://code.claude.com/docs/en/headless), [Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview), [Agent SDK custom tools](https://code.claude.com/docs/en/agent-sdk/custom-tools).

## Testing, metrics and risks

A fixed benchmark of 30 tasks, run after every change, is what keeps the copilot reliable.

**Testing**

- **Unit tests** for state building, coordinate maths, recipe replay, safety policy.
- **Task benchmark:** 30 scripted voice-free tasks (open Notepad and type, new VS project, draw a house in Paint, find a setting, rename a file in Explorer). Each runs 5 times; record success rate and time.
- **Recorded audio set:** 50 voice clips (accents, background noise, short and long commands) to measure STT accuracy and end-of-turn timing.
- **Chaos tests:** kill each process mid-task; freeze a target app; unplug the mic; switch DPI; go offline.
- **Soak test:** run 8 hours with normal work; watch memory, CPU and handle leaks.

**Metrics on a local dashboard:** time to first audio, task success rate, retries per task, fallback-to-vision rate, idle CPU and RAM.

**Risks**

| Risk | Mitigation |
| --- | --- |
| Some apps expose poor UIA trees (Electron, games, custom canvases) | Pixel + OCR + vision fallback; per-app recipes |
| UIA calls hang on busy apps | Dedicated thread, timeouts, cached state |
| Model clicks the wrong thing | Act only on element ids; verify every step; confirm risky actions |
| Drawing quality is childlike | Stroke plans in normalised space, one vision correction pass; accept simple style in v1 |
| Copilot hears itself | Headphones in v1, echo cancellation in v2 |
| Cloud API cost and latency | Fast-model routing, compact state, recipes, local fallbacks |
| Privacy concerns from always watching | Memory-only state, deny-list, visible indicator, pause toggle |

## Implementation notes

Written Dec 17, 2026 with the first full implementation. These refine the Build guide; the code is the reference.

| Topic | What the code does | Why |
| --- | --- | --- |
| Tool list | Defined once in `copilot/tooldefs.py` (name, description, JSON schema, process, time budget) | Desktop handlers, the Claude Code brain and the API brain share it |
| `speak`, `confirm` | Run inside the agent process, not the desktop | They talk to the user, not to the screen |
| Shared tool path | `copilot/agent/runtime.py` `Runtime.run_tool` does safety, confirm, desktop call, recipe recording | Both brains behave the same |
| ActionResult | Extra field `target` (element name acted on) | Recipes store names, not ids |
| out.speak | Extra field `listen_after` | Voice listens right after a question without the hotkey |
| New files | `desktop/win32.py`, `agent/runtime.py`, `voice/loop.py`, `tray.py`, `copilot/__main__.py` | Win32 helpers; testable state machines; one entry point for the packaged app |
| Tray | `copilot/tray.py`, run by the supervisor (not `ui/tray.py`) | The supervisor owns the kill switch |
| Watches | Also checked inside background windows every 2 s while a watch is active | "Tell me when the download finishes" while you work in another app |
| Safety | A "yes" to the model's own `confirm` lets the next risky action through once (30 s) | No double questions |
| Mouse | Drawing stops if you move the mouse during a drag | Hands on the mouse means you are taking over |
| Typing (3.1) | Standard edit boxes get text with `EM_REPLACESEL`; other controls get `KEYEVENTF_UNICODE` at 5 ms as specified | Windows 11 Notepad garbles Unicode key events whenever it is busy, at any speed |
| UIA reads (2.2) | One cached call per element fetches all its children's properties | Property-by-property reads of Notepad took about as long as the 1.5 s limit, which cut off the menu bar |
| Supervisor (1.3) | Children are in a Windows job and end with the supervisor, even if it is killed; voice sends heartbeats while its models load | Orphans kept the ports and broke the next start; voice was restarted in a loop while loading |
| Config | `[agent] api_model`, `api_fast_model` added | The API brain needs full model ids |
| Piper | Imports `piper_tts` (new name) or `piper` | piper-tts 1.9 renamed the package |
| Wake word (Phase 7) | `copilot/voice/wake.py` (Chunker, WakeGate, openWakeWord/Porcupine detectors), wired into `VoiceLoop`; `strip_wake` in `stt.py`; `[wake]` in config; `ctl.wake_on` / `ctl.wake_off`; tray toggle; `tools/wake_test.py` | openWakeWord is told `inference_framework="onnx"`: its default (tflite) is not available on Windows |
| Phase 8 | `voice/bubble.py` (tkinter overlay), `voice/turn.py` (Smart Turn v3.2 CPU ONNX, features from faster-whisper's numpy extractor, last-word fallback), `voice/conversation.py`, conversation mode in `VoiceLoop`, `SpeechLimiter` + `wants_detail` in `agent/brain.py`, per-turn `set_model`, questions re-asked once and open 60 s; `tools/turn_test.py` | Smart Turn's reference code uses transformers' WhisperFeatureExtractor; faster-whisper's extractor gives the same 80 x 800 log-mel input without the extra dependency. The word limit is 5x when the user asks for detail |
| Spoken-word limit removed (Dec 18) | `SpeechLimiter` only handles `(silent)`; `[agent] max_spoken_words` is gone. Brevity comes from the prompt alone, which now also says to read text aloud in full | The 35-word cut stopped "read this aloud" after the first line (user decision: no limit at all) |
| Talk box (Dec 18) | `voice/talkbox.py` (Toplevel on the bubble's Tk thread + `BoxModel`), `voice/boxmode.py` (VoiceLoop mixin), `voice/live.py` (tiny.en live transcript, newest snapshot wins), `[popup]` settings, Alt+V | User request: see the words live, edit, Enter or a 5 s pause sends, visible "working" state. In the box the turn never ends on a short pause |
| read_text (Dec 18) | Returns the whole document through UIA (Value, then Text pattern), OCR only as fallback | Screen-state values are cut at 200 characters, so "read it aloud" only had the first line |
