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
- Done (first commit, written and unit-tested on Linux, not yet run on Windows):
  Step 1.1 skeleton/config/logging, Step 1.2 schemas/bus, Step 1.3 supervisor,
  Step 1.4 code (dpi.py, tools/dump_tree.py). Step 1.4's Done-when check must be run on Windows.
- Next: verify Phase 1 on Windows (see README "First run"), then Step 2.1.
