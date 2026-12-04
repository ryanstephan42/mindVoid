import json
from datetime import datetime, timezone

import httpx
import pytest

from action_integrations import ActionRouter
from action_proposals import bind_destination
from duplicate_checks import provider_candidates


@pytest.mark.parametrize("kind", ["family_task", "grocery_item", "budget_entry", "github_issue", "calendar_event"])
def test_provider_checks_use_bounded_approved_read_scopes_and_report_evidence(monkeypatch, kind):
    settings = {"url": "http://127.0.0.1:5123", "username": "synthetic", "list_types": ["GIFT"]}
    config = {"family_task": settings, "grocery_item": settings,
              "budget_entry": {"url": "http://127.0.0.1:5500", "categories": ["Groceries"]},
              "github_issue": {"repositories": ["synthetic/repo"]},
              "calendar_event": {"url": "https://calendar.invalid", "calendar": "family",
                                 "accounts": {"synthetic": "not-a-live-secret"}},
              "timezone": "America/New_York"}
    details = {
        "family_task": {"list_type": "GIFT"},
        "grocery_item": {"name": "Milk", "quantity": "2", "details": None},
        "budget_entry": {"date": "2026-12-04", "amount": "5.00", "currency": "USD", "category": "Groceries"},
        "github_issue": {"repository": "synthetic/repo"},
        "calendar_event": {"start_at": "2026-12-05T21:00:00+00:00", "end_at": "2026-12-05T22:00:00+00:00",
                           "timezone": "America/New_York", "location": ""},
    }
    proposal = bind_destination({"kind": kind, "title": "Synthetic item", "description": "Synthetic purchase",
                                 "due_at": None, "reason": "Synthetic explicit request", "details": details[kind]}, config)
    calls = []
    client_type = httpx.Client
    def respond(request):
        calls.append(request)
        assert request.method in ("GET", "REPORT")
        if kind == "family_task":
            assert request.url.params["type"] == "GIFT" and "assignedToMe" not in request.url.params
            return httpx.Response(200, json=[{"id": "candidate", "type": "GIFT", "title": "SYNTHETIC ITEM!",
                                             "dueDate": None, "status": "TODO"}]
                                  if "status" not in request.url.params else [])
        if kind == "grocery_item":
            return httpx.Response(200, json=[{"id": "candidate", "name": "milk", "completed": False},
                                             {"id": "purchased", "name": "milk", "completed": True}])
        if kind == "budget_entry":
            assert request.url.params["startDate"] == "2026-12-04"
            return httpx.Response(200, json=[{"id": "candidate", "date": "2026-12-04", "amount": 5,
                                             "description": "Synthetic purchase", "category": "Groceries"}])
        if kind == "github_issue":
            assert request.url.path == "/repos/synthetic/repo/issues" and request.url.params["per_page"] == "100"
            return httpx.Response(200, json=[{"number": 7, "title": "Synthetic item", "state": "open"}])
        assert request.method == "REPORT" and request.url.path == "/remote.php/dav/calendars/synthetic/family/"
        assert b'20261205T210000Z' in request.content
        from icalendar import Calendar, Event
        calendar = Calendar()
        event = Event()
        event.add("uid", "candidate"); event.add("summary", "Synthetic item")
        event.add("dtstart", datetime(2026, 12, 5, 21, tzinfo=timezone.utc))
        calendar.add_component(event)
        return httpx.Response(207, content=(
            '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            '<d:response><d:propstat><d:prop><c:calendar-data><![CDATA[' +
            calendar.to_ical().decode() + ']]></c:calendar-data></d:prop></d:propstat></d:response></d:multistatus>'))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client_type(
        transport=httpx.MockTransport(respond), **kwargs))
    matches, coverage = provider_candidates(ActionRouter(config), proposal,
        {"synthetic": "not-a-live-secret"} if kind == "calendar_event" else "synthetic-token")
    assert len(matches) == 1 and coverage and calls
    assert matches[0]["provider_id"] == ("synthetic/repo#7" if kind == "github_issue" else "candidate")
