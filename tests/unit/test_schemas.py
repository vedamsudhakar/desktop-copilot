import pytest
from pydantic import ValidationError

from copilot.schemas import Condition, Element, Msg, ScreenState, Stroke


def test_unknown_type_rejected() -> None:
    with pytest.raises(ValidationError):
        Msg(type="event.nope", source="x")


def test_password_value_masked() -> None:
    e = Element(id="e1", name="Password", control_type="Edit", rect=(0, 0, 1, 1), value="secret", is_password=True)
    assert e.value is None


def test_condition_needs_a_key() -> None:
    with pytest.raises(ValidationError):
        Condition()
    assert Condition(text_contains="Completed").text_contains == "Completed"


def test_stroke_rules() -> None:
    Stroke(points=[(0, 0), (1000, 1000)])
    Stroke(circle=(500, 500, 100))
    with pytest.raises(ValidationError):
        Stroke(points=[(0, 0), (1001, 5)])
    with pytest.raises(ValidationError):
        Stroke(points=[(0, 0), (1, 1)], circle=(1, 1, 1))
    with pytest.raises(ValidationError):
        Stroke(color="green", circle=(1, 1, 1))


def test_screenstate_caps_elements() -> None:
    els = [Element(id=f"e{i}", control_type="Button", rect=(0, 0, 1, 1)) for i in range(61)]
    with pytest.raises(ValidationError):
        ScreenState(ts=0, elements=els)
