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

## Progress
- All steps 1.1-6.6 have code (written by Claude in the cloud, Dec 17 2026). 64 unit tests pass on Linux.
- NOTHING has run on Windows yet. Work now = verify on Windows in README order ("Check it on Windows"),
  fix what breaks, and tick steps in docs/PLAN.md only when their Done-when check passes on Windows.
- Changes from the original spec are listed in docs/PLAN.md, section "Implementation notes".
- Phase 7 (wake word "Hey Veda", Dec 17 2026): steps 7.1-7.3, 7.5 tool and 7.6 have code and unit tests.
  Step 7.4 (training hey_veda.onnx in Colab) is for the user; until then the stand-in "Hey Jarvis" is used.
- Phase 8 (bubble, Smart Turn, conversation mode, short replies, Dec 18 2026): steps 8.1-8.3, 8.5-8.7, 8.9-8.11
  have code and unit tests (94 pass on Linux); tools/turn_test.py is the 8.4 check. The bubble (tkinter) and
  Smart Turn model download have NOT run yet: verify on Windows (README "Phase 8").
- Talk box (Alt+V, Dec 18 2026): live transcript box, edit + Enter, 5 s pause sends, busy animation, reply shown.
  Unit-tested on Linux (102 pass); the tkinter window and the tiny.en live model have NOT run yet on Windows.
