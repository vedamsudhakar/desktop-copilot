import asyncio
from pathlib import Path

from copilot.agent import recipes
from copilot.agent.brain import SentenceBuffer, choose_model
from copilot.agent.brain_api import to_api_content, trim_history
from copilot.agent.memory import Memory
from copilot.agent.runtime import Runtime, ToolOutput
from copilot.agent.safety import SafetyPolicy, ScreenContext, parse_answer

CONFIRM = ["send", "delete", "purchase", "submit_form", "close_unsaved", "run_command"]


def test_sentence_buffer():
    b = SentenceBuffer()
    assert b.add("Opening Paint now. Then I'll dr") == ["Opening Paint now."]
    assert b.add("aw a frog.\nOK. Done with the whole thing.") == ["Then I'll draw a frog."]
    assert b.add(" Last bit") == ["OK. Done with the whole thing."]  # "OK." is too short alone, joins the next
    assert b.flush() == "Last bit"


def test_choose_model():
    assert choose_model("open paint", "fast", "strong") == "fast"
    assert choose_model("open paint and draw a frog", "fast", "strong") == "strong"


def test_parse_answer():
    assert parse_answer("Yes please") == "yes"
    assert parse_answer("go ahead") == "yes"
    assert parse_answer("no, don't") == "no"
    assert parse_answer("what?") == "unclear"


def test_safety_rules():
    pol = SafetyPolicy(["KeePass.exe"], CONFIRM)
    ctx = ScreenContext(process="OUTLOOK.EXE", title="RE: Budget - Message", names={"e1": "Send", "e2": "Bold"})
    assert pol.check("click", {"element_id": "e1"}, ctx).kind == "confirm"
    assert pol.check("click", {"element_id": "e2"}, ctx).kind == "allow"
    assert pol.check("get_screen_state", {}, ctx).kind == "allow"
    assert pol.check("press_keys", {"keys": "ctrl + enter"}, ctx).kind == "confirm"
    run = ScreenContext(process="explorer.exe", title="Run")
    assert pol.check("type_text", {"text": "cmd"}, run).category == "run_command"
    unsaved = ScreenContext(process="notepad.exe", title="*notes.txt - Notepad")
    assert pol.check("press_keys", {"keys": "alt+f4"}, unsaved).category == "close_unsaved"
    kp = ScreenContext(process="keepass.exe", title="db")
    assert pol.check("look", {"target": "screen"}, kp).kind == "deny"
    assert pol.check("launch_app", {"name": "paint"}, kp).kind == "allow"


def test_safety_grant_skips_one_question():
    pol = SafetyPolicy([], CONFIRM)
    ctx = ScreenContext(names={"e1": "Delete"})
    pol.grant()
    assert pol.check("click", {"element_id": "e1"}, ctx).kind == "allow"
    assert pol.check("click", {"element_id": "e1"}, ctx).kind == "confirm"


def test_memory_and_recipes(tmp_path: Path):
    mem = Memory(tmp_path / "m.db")
    rec = recipes.Recorder("make a new console project in visual studio", "devenv.exe")
    rec.add("launch_app", {"name": "visual studio"}, {"ok": True, "target": "visual studio"})
    rec.add("click", {"element_id": "e4"}, {"ok": True, "target": "Create a new project"})
    rec.add("get_screen_state", {}, {"ok": True})
    assert rec.worth_saving() and len(rec.steps) == 2 and "element_id" not in rec.steps[1]["args"]
    rid = recipes.save_if_good(mem, rec)
    found = mem.similar_recipes("new console project in visual studio")
    assert found and found[0]["id"] == rid
    text = recipes.as_context(found)
    assert 'click on "Create a new project"' in text
    # saving again replaces the near-duplicate
    recipes.save_if_good(mem, rec)
    assert len(mem.similar_recipes("make a new console project in visual studio", limit=5)) == 1
    bad = recipes.Recorder("x", "y")
    bad.add("click", {"element_id": "e1"}, {"ok": False})
    assert not bad.worth_saving()
    mem.set_pref("name", "Sudhakar")
    assert mem.get_pref("name") == "Sudhakar"
    mem.close()


class FakeDesktop:
    def __init__(self):
        self.calls = []

    async def call(self, name, data):
        self.calls.append((name, data))
        if name == "get_screen_state":
            return {"foreground": {"process": "OUTLOOK.EXE", "title": "RE: hi"},
                    "elements": [{"id": "e1", "name": "Send"}], "recent_events": []}
        return {"ok": True, "method_used": "uia:Invoke", "target": "Send"}


def test_runtime_confirm_flow():
    async def go():
        said = []
        desk = FakeDesktop()

        async def say(text, listen):
            said.append((text, listen))

        rt = Runtime(desk, SafetyPolicy([], CONFIRM), say, confirm_timeout_s=1)
        await rt.screen_summary()
        # user says no
        task = asyncio.create_task(rt.run_tool("click", {"element_id": "e1"}))
        await asyncio.sleep(0.05)
        assert rt.waiting_for_answer and said[-1][1] is True
        rt.give_answer("no")
        out = await task
        assert out.is_error and not [c for c in desk.calls if c[0] == "click"]
        # user says yes
        task = asyncio.create_task(rt.run_tool("click", {"element_id": "e1"}))
        await asyncio.sleep(0.05)
        rt.give_answer("yes send it")
        out = await task
        assert not out.is_error and desk.calls[-1][0] == "click"
        # no answer
        out = await rt.run_tool("click", {"element_id": "e1"})
        assert out.is_error and "timeout" in out.content[0]["text"]

    asyncio.run(go())


def test_runtime_formats_image_and_errors():
    img = Runtime._format("look", {"ok": True, "image_png_b64": "AAAA", "rect": [0, 0, 1, 1]})
    assert img.content[0]["type"] == "image"
    err = Runtime._format("click", {"ok": False, "detail": "unknown element id"})
    assert err.is_error and "unknown element" in err.content[0]["text"]
    api = to_api_content(img)
    assert api[0]["source"]["media_type"] == "image/png"


def test_trim_history():
    msgs = []
    for i in range(20):
        msgs += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": [{"type": "text", "text": "a"}]}]
    out = trim_history(msgs, 3)
    assert out[0] == {"role": "user", "content": "q17"} and len(out) == 6


def test_tools_server_builds():
    from copilot.agent.tools import ALLOWED, build_server
    from copilot.tooldefs import TOOLS

    srv = build_server(Runtime(FakeDesktop(), SafetyPolicy([], []), None))
    assert srv and len(ALLOWED) == len(TOOLS) and ALLOWED[0] == "mcp__desktop__get_screen_state"
