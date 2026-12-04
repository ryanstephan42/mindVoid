import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from copilot_classifier import (ClassificationError, classify_thought, parse_response, date_context,
                                validate_proposal, validate_interpretation)


def response(proposal, *, requests=None):
    return "\n".join(json.dumps(event) for event in [
        {"type": "assistant.message", "data": {
            "content": json.dumps(proposal), "toolRequests": requests or [],
        }},
        {"type": "result", "exitCode": 0},
    ])


def task(**changes):
    return {
        "kind": "family_task", "title": "Renew books", "description": "Library renewal",
        "due_at": "2026-12-01T10:00:00Z", "reason": "An explicit family reminder",
        **changes,
    }


def test_accepts_complete_task_or_non_actionable_result():
    assert parse_response(response(task()))["due_at"] == "2026-12-01T10:00:00+00:00"
    none = {"kind": "none", "title": "", "description": "", "due_at": None,
            "reason": "A reflection, not a task"}
    assert parse_response(response(none)) == none
    clarification = dict(none, kind="clarification", reason="What time should the appointment start?")
    assert parse_response(response(clarification)) == clarification
    assert parse_response(response(clarification), forced=True) == clarification
    with pytest.raises(ClassificationError):
        parse_response(response(none), forced=True)


@pytest.mark.parametrize("output", [
    response(task(kind="shell")),
    response(task(due_at="2026-12-01T10:00:00")),
    response(task(title="x" * 201)),
    response(task(), requests=[{"name": "shell", "arguments": "create task"}]),
    '{"type":"tool.execution_start","data":{}}',
    '{"type":"result","exitCode":0}',
    response(task()).splitlines()[0],
    response(task(kind="none")),
    "not json",
    response(task(kind="clarification")),
])
def test_rejects_unsafe_or_incomplete_classifier_output(output):
    with pytest.raises(ClassificationError):
        parse_response(output)


def test_invocation_disables_tools_and_does_not_forward_connector_secrets():
    def invoke(command, **kwargs):
        assert "--available-tools=" in command
        assert "--deny-tool=shell" in command and "--deny-tool=write" in command
        assert "--disable-builtin-mcps" in command
        assert command[command.index("--mode") + 1] == "plan"
        assert kwargs["env"]["COPILOT_ALLOW_ALL"] == "0"
        assert "TASKBOARD_PASSWORD" not in kwargs["env"]
        assert "MINDVOID_PASSWORD" not in kwargs["env"]
        assert kwargs["timeout"] == 90
        kwargs["stdout"].write(response(task()).encode())
        return type("Completed", (), {"returncode": 0})()

    with patch.dict("os.environ", {"TASKBOARD_PASSWORD": "synthetic", "MINDVOID_PASSWORD": "synthetic"}):
        with patch("copilot_classifier.subprocess.run", side_effect=invoke):
            assert classify_thought("", "Remember to renew library books")["kind"] == "family_task"


def test_relative_dates_use_capture_day_in_new_york_across_month_boundary():
    reference = datetime(2026, 11, 28, 2, tzinfo=timezone.utc)
    context = date_context("Meet next Tuesday; on the 15th; tomorrow", reference, "America/New_York")
    assert context["reference_local"].startswith("2026-11-27T21:00")
    assert context["relative_date_hints"] == {
        "next tuesday": "2026-12-01", "the 15th": "2026-12-15", "tomorrow": "2026-11-28"}
    assert date_context("the 31st", datetime(2026, 4, 30, 12, tzinfo=timezone.utc),
                        "America/New_York")["relative_date_hints"] == {"the 31st": "2026-05-31"}
    assert date_context("the 15th of March 2027", reference,
                        "America/New_York")["relative_date_hints"] == {}


@pytest.mark.parametrize("inferences,valid", [
    ({"time_of_day": {"value": "PM", "reason": "Daytime clinic"},
      "duration": {"minutes": 60, "reason": "One-hour fallback"}}, True),
    ({"time_of_day": {"value": "AM", "reason": "Wrong meridiem"}}, False),
    ({"duration": {"minutes": 30, "reason": "Does not match end"}}, False),
    ({"duration": {"minutes": True, "reason": "Not integer minutes"}}, False),
    ({"location": {"value": "Clinic", "reason": "Not authorized"}}, False),
])
def test_calendar_inferences_are_bounded_and_match_exact_event(inferences, valid):
    value = task(kind="calendar_event", due_at=None, details={
        "start_at": "2026-12-02T21:00:00Z", "end_at": "2026-12-02T22:00:00Z",
        "timezone": "America/New_York", "location": "", "inferences": inferences})
    if valid:
        assert validate_proposal(value)["details"]["inferences"] == inferences
    else:
        with pytest.raises(ClassificationError):
            validate_proposal(value)


@pytest.mark.parametrize("detail", [
    {"name": "", "quantity": None, "details": None},
    {"name": "Milk", "quantity": 2, "details": None},
    {"name": "Milk", "quantity": None, "details": None, "assigneeId": "invented"},
])
def test_grocery_contract_rejects_empty_items_and_invented_fields(detail):
    with pytest.raises(ClassificationError):
        validate_proposal(task(kind="grocery_item", due_at=None, details=detail))


@pytest.mark.parametrize("list_type", ["GIFT", "TRAVEL", "MAINTENANCE", "CHORE"])
def test_named_task_lists_are_explicit_and_never_implicit_family_destinations(list_type):
    result = validate_proposal(task(details={"list_type": list_type}))
    assert result["details"] == {"list_type": list_type}
    for unsupported in ("PRIVATE", "FAMILY", "HOME", "SHOPPING", [], None):
        with pytest.raises(ClassificationError):
            validate_proposal(task(details={"list_type": unsupported}))


def test_multi_interpretation_bounds_and_empty_dump_are_strict():
    assert parse_response(response({"actions": []})) == {"actions": []}
    assert len(validate_interpretation({"actions": [task(), task(title="Different request") ]})["actions"]) == 2
    for invalid in ({"actions": [task()] * 9}, {"actions": [], "approval": True},
                    {"actions": [task(kind="none", title="", description="", due_at=None)]}):
        with pytest.raises(ClassificationError):
            validate_interpretation(invalid)
    with pytest.raises(ClassificationError):
        validate_interpretation({"actions": []}, forced=True)
