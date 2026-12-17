"""The tool list, handlers and message types must agree with each other (docs/PLAN.md contracts)."""
import pytest

from copilot.desktop.server import Handlers
from copilot.schemas import TOOL_NAMES
from copilot.tooldefs import TOOLS


def test_tool_names_match_schema_list():
    assert {t.name for t in TOOLS} == set(TOOL_NAMES)


def test_every_desktop_tool_has_a_handler():
    for t in TOOLS:
        if t.runs_in == "desktop":
            assert callable(getattr(Handlers, t.name, None)), t.name


def test_schemas_are_objects_with_descriptions():
    for t in TOOLS:
        assert t.schema["type"] == "object" and len(t.description) > 20


def test_entry_point_rejects_unknown_role():
    from copilot.__main__ import main

    with pytest.raises(SystemExit):
        main(["banana"])
