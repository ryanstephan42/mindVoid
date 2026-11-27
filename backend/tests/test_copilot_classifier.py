import json
from unittest.mock import patch

import pytest

from copilot_classifier import ClassificationError, classify_thought, parse_response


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
