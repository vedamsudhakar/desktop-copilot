# Desktop copilot

A Windows voice copilot that keeps a live picture of your screen (Windows UI Automation first, pixels and OCR as backup) and acts on spoken commands: open apps, click, type, draw, and speak up when something you asked it to watch happens.

Design and build guide: [docs/PLAN.md](docs/PLAN.md). Rules for Claude Code: [CLAUDE.md](CLAUDE.md).

## Status

All six phases are written. 64 unit tests pass on Linux (logic, contracts, an end-to-end agent loop with a fake brain and desktop, the voice state machine with a fake mic). **Nothing has run on Windows yet**: the Windows-only parts (UI Automation, SendInput, the mic and speakers, Windows OCR, the tray) need the checks below on a real PC.

## Install (Windows 10/11)

You need Python 3.11 (64-bit), Git, and Claude Code signed in with your Claude subscription (`claude` once in a terminal).

```powershell
git clone https://github.com/vedamsudhakar/desktop-copilot.git
cd desktop-copilot
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pytest                       # 64 unit tests
```

The first voice start downloads the Piper voice (about 60 MB, from huggingface.co) into `data\voices\` and the Whisper model (about 250 MB) into your user cache.

## Run

```powershell
python -m copilot            # supervisor + tray icon; starts desktop, agent and voice
python -m copilot cli        # in a second terminal: type commands instead of speaking
```

| Key | Does |
| --- | --- |
| "Hey Veda" | start listening; say the command in the same breath or after the tone. Until you train your own model (Step 7.4 in docs/PLAN.md), say **"Hey Jarvis"** instead |
| Ctrl+Alt+Space | start listening (press again to cancel) |
| Ctrl+Alt+Esc | stop whatever it is doing |
| Tray icon | colour shows idle / thinking / acting; menu: Stop, Pause watching, Wake word on/off, Quit |

Use headphones: the copilot can hear itself on speakers (no echo cancelling yet). Logs are in `logs\*.jsonl`.

## Check it on Windows, in this order

1. `pytest` — all unit tests pass.
2. `python tools\dump_tree.py` on Notepad, Paint, File Explorer, Chrome, Settings — each under 300 ms. Note results in `docs/notes/tree-dumps.md`.
3. `pytest tests\gui -m gui` — event hook, UIA reader, Unicode typing, clicking by name.
4. `python -m copilot --no-tray --only desktop,agent` and in another terminal `python -m copilot cli`: try "open notepad and write hello".
5. `python -m tests.bench.run --repeat 5` — target: 20 of 30 tasks (Phase 3), then 26 of 30 (Phase 5).
6. Full voice: `python -m copilot`, speak 20 commands, then `python -m tests.bench.latency` — target: first audio within 1.5 s.
7. The failure drills in `docs/notes/drills.md`.

When something fails, open Claude Code in this folder and say, for example: `Read docs/PLAN.md and CLAUDE.md. Step 2.2's GUI test fails with <error>. Fix it, run the test again, and report.`

## Wake word "Hey Veda"

1. Out of the box the stand-in model listens for "Hey Jarvis" (downloaded once, about 4 MB). The voice log says which model is loaded.
2. Train your own: open openWakeWord's training notebook in Google Colab, target phrase `hey veda`, and save the result as `data\wake\hey_veda.onnx`. Restart the copilot.
3. Measure it (copilot stopped): `python tools\wake_test.py --record 20`, then `python tools\wake_test.py --idle 60`. Adjust `[wake] threshold` in `config.toml`; `--replay` re-scores saved clips at several thresholds.
4. Turn it off any time from the tray menu, or set `[wake] engine = "off"`.

## Phase 8: bubble, conversation mode, short replies

- **Bubble:** a small animated orb in the bottom-right corner. Blue and moving with your voice while it listens, "Go on…" when you pause mid-sentence, amber while thinking, pink while working, a caption while speaking. Drag it anywhere; tray menu "Show bubble" hides it. Needs tkinter, which the python.org installer includes (keep "tcl/tk and IDLE" ticked). Preview it alone: `python -m copilot.voice.bubble --demo`.
- **Knowing when you've finished:** the Smart Turn model (about 8 MB, downloaded once into `data\turn\`) listens to how you speak. A short thinking pause won't cut you off; 5 s of silence always ends the command (`[turn] max_pause_ms`). Check it: `python tools\turn_test.py --record 20`.
- **Conversation mode:** after "Hey Veda" (or the hotkey) Veda keeps listening after every reply until you say "go to sleep", "that's all" or "bye Veda". Pressing the hotkey while it listens also sends it to sleep. While awake it ignores very short or unclear speech, and Claude stays silent for talk that isn't meant for it.
- **Questions:** when Veda asks something, just answer; it re-asks once after 15 s and the question stays open for 60 s.
- **Short replies:** one short sentence by default; say "tell me more" or "explain" for detail. There is no length cut-off, so "read the Notepad text aloud" reads all of it. Simple commands use the faster Haiku model.

## Talk box (Alt+V)

Press **Alt+V**: a small box opens near the bottom of the screen and your words appear in it live as you speak.
- Pause to think as long as you like: it sends after **5 s of silence**, or straight away when you press **Enter**.
- Misheard a word? Click in the box and fix it; it then waits for Enter (Shift+Enter adds a new line).
- While Veda works, the box shows **Thinking… / Working… / Speaking…** with moving dots, and Veda's reply appears underneath (long replies scroll) as well as being spoken.
- After the reply it listens again for a follow-up. **Esc** or Alt+V again closes it; "Hey Veda" works as usual when it's closed.
- The live text comes from a small, fast Whisper model (`[popup] live_model = "tiny.en"`, about 75 MB, downloaded once). It is display only; the command itself is transcribed by the main model. The same live text also appears under the bubble when the box is closed (`live_captions_in_bubble`).
- Note: Alt+V still reaches the app in front too (most apps ignore it). Change `[popup] hotkey` if one of yours uses it.

## Settings

Everything is in `config.toml`: ports, hotkeys, models (`[agent] brain = "claude_code"` or `"api"`), voice, and safety lists (`deny_processes`, `confirm_actions`). The API brain needs `ANTHROPIC_API_KEY` and is required before you share the app with anyone else.

## Package and auto-start (optional)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1             # dist\copilot\copilot.exe
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 # start at sign-in (-Remove to undo)
```

## Layout

```
copilot/__main__.py        python -m copilot [supervisor|desktop|agent|voice|cli]
copilot/supervisor.py      starts and restarts the processes; tray.py: icon + kill switch
copilot/desktop/           screen monitor (winevents, uia_reader, state, pixels, ocr) + server.py + actions/
copilot/agent/             runtime (tools, safety, confirm), brain_claude_code, brain_api, memory, recipes
copilot/voice/             loop.py (state machine), mic, vad, stt, tts, hotkey
copilot/tooldefs.py        the tool list (one place); schemas.py: every message and data shape
tests/unit  tests/gui  tests/bench
```
