"""Dispatch validated, destination-bound actions without model-driven execution."""

import ipaddress
import json
from pathlib import Path
from urllib.parse import quote
from datetime import datetime
from decimal import Decimal, InvalidOperation

import httpx
from icalendar import Calendar, Event

from action_proposals import ProposalInvalid, bind_destination, destination, family_task_payload


class IntegrationUnavailable(RuntimeError):
    pass


class DeliveryUncertain(RuntimeError):
    pass


class ApprovalChanged(RuntimeError):
    pass


def checked_url(value, *, authenticated):
    url = httpx.URL(value)
    if (url.scheme not in ("https", "http") or not url.host or url.username or url.password
            or url.query or url.fragment):
        raise IntegrationUnavailable("Integration URL is invalid")
    if url.scheme == "http":
        if authenticated and url.host not in ("127.0.0.1", "localhost", "::1"):
            raise IntegrationUnavailable("Integration credentials require HTTPS or server loopback")
        if not authenticated:
            try:
                if not ipaddress.ip_address(url.host).is_private:
                    raise IntegrationUnavailable("Unauthenticated API must stay on the private server network")
            except ValueError as error:
                raise IntegrationUnavailable("Private API needs a configured literal network address") from error
    return value.rstrip("/")


def private_token(path):
    file = Path(path)
    if file.stat().st_mode & 0o077:
        raise IntegrationUnavailable("Integration token must be owner-only")
    value = file.read_text().strip()
    if not value or any(c.isspace() for c in value):
        raise IntegrationUnavailable("Integration token is invalid")
    return value


def read_json(response):
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict):
        raise ValueError("Invalid response object")
    return result


class ActionRouter:
    def __init__(self, config):
        self.config = config

    def duplicate_candidates(self, proposal, credential):
        from duplicate_checks import provider_candidates
        return provider_candidates(self, proposal, credential)

    def bind(self, proposal):
        try:
            return bind_destination(proposal, self.config)
        except ProposalInvalid as error:
            raise IntegrationUnavailable(str(error)) from error
        except (KeyError, TypeError) as error:
            raise IntegrationUnavailable("Action configuration is incomplete; server attention required") from error

    def prepare(self, proposal):
        try:
            if proposal.get("destination") != destination(proposal, self.config):
                raise ApprovalChanged("Destination changed; a new proposal approval is required")
        except (KeyError, ProposalInvalid) as error:
            raise ApprovalChanged("Approved destination is no longer configured") from error
        kind = proposal["kind"]
        settings = self.config[kind]
        try:
            checked_url(settings.get("url", "https://api.github.com"), authenticated=kind != "budget_entry")
            if kind in ("family_task", "grocery_item"):
                with httpx.Client(timeout=15, follow_redirects=False) as client:
                    body = read_json(client.post(settings["url"].rstrip("/") + "/api/users/login",
                                                json={"username": settings["username"],
                                                      "password": settings["password"]}))
                    token = body.get("token")
                    if not isinstance(token, str) or not token:
                        raise IntegrationUnavailable("Task-board login returned an invalid token")
                    if "list_type" in proposal["destination"]:
                        user = body.get("user")
                        if not isinstance(user, dict) or user.get("username") != settings["username"]:
                            raise ApprovalChanged("Configured list account changed; review the destination")
                        path = "/api/grocery" if kind == "grocery_item" else "/api/tasks"
                        params = {} if kind == "grocery_item" else {"type": proposal["destination"]["list_type"]}
                        response = client.get(settings["url"].rstrip("/") + path, params=params,
                                              headers={"Authorization": "Bearer " + token})
                        response.raise_for_status()
                        records = response.json()
                        if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
                            raise ValueError("Invalid shared list response")
                        if kind == "family_task" and any(record.get("type") != params["type"] for record in records):
                            raise ApprovalChanged("Task-board list filter changed; review the destination")
                    assignee = proposal["destination"].get("assignee")
                    if assignee is not None:
                        response = client.get(settings["url"].rstrip("/") + "/api/users",
                                              headers={"Authorization": "Bearer " + token})
                        response.raise_for_status()
                        members = response.json()
                        if not isinstance(members, list) or any(not isinstance(member, dict) for member in members):
                            raise ValueError("Invalid task-board member list")
                        matches = [member for member in members if member.get("id") == assignee["id"]]
                        if len(matches) != 1 or matches[0].get("name") != assignee["name"]:
                            raise ApprovalChanged("Configured task assignee changed; review the destination")
                return token
            if kind == "calendar_event":
                if sorted(settings["accounts"]) != proposal["destination"]["accounts"]:
                    raise ApprovalChanged("Calendar recipients changed; refresh before approving")
                return settings["accounts"]
            if kind in ("github_issue", "reminder"):
                return private_token(settings["token_file"])
            if kind == "budget_entry":
                if proposal["details"]["category"] not in settings["categories"]:
                    raise ApprovalChanged("Expense category changed; a new approval is required")
                return None
        except (httpx.HTTPError, ValueError, OSError, KeyError) as error:
            raise IntegrationUnavailable("Integration authentication/configuration needs attention") from error
        raise IntegrationUnavailable("Unsupported integration")

    def send(self, proposal, credential, action_id, approved_at):
        kind = proposal["kind"]
        settings = self.config[kind]
        try:
            with httpx.Client(timeout=20, follow_redirects=False) as client:
                if kind == "family_task":
                    payload = family_task_payload(proposal)
                    body = read_json(client.post(settings["url"].rstrip("/") + "/api/tasks", json=payload,
                                                headers={"Authorization": "Bearer " + credential}))
                    result = body.get("id")
                    if proposal.get("details") and (body.get("type") != payload["type"]
                                                    or body.get("assigneeId") != payload.get("assigneeId")):
                        raise ValueError("Receiver did not confirm the approved task list/assignee")
                elif kind == "grocery_item":
                    response = client.post(settings["url"].rstrip("/") + "/api/grocery",
                                           json={"items": [proposal["details"]]},
                                           headers={"Authorization": "Bearer " + credential})
                    response.raise_for_status()
                    records = response.json()
                    if (not isinstance(records, list) or len(records) != 1
                            or not self.grocery_matches(records[0], proposal) or records[0].get("completed") is not False):
                        raise ValueError("Receiver did not confirm exactly one approved grocery item")
                    result = records[0].get("id")
                elif kind == "budget_entry":
                    detail = proposal["details"]
                    payload = {"date": detail["date"], "description": proposal["description"],
                               "amount": detail["amount"], "category": detail["category"]}
                    body = read_json(client.post(settings["url"].rstrip("/") + "/api/transactions", json=payload))
                    result = body.get("id")
                elif kind == "github_issue":
                    repository = proposal["destination"]["repository"]
                    body = read_json(client.post(
                        f"https://api.github.com/repos/{repository}/issues",
                        json={"title": proposal["title"], "body": proposal["description"]},
                        headers={"Authorization": "Bearer " + credential,
                                 "Accept": "application/vnd.github+json",
                                 "X-GitHub-Api-Version": "2022-11-28"}))
                    number = body.get("number")
                    if type(number) is not int or number <= 0 or "pull_request" in body:
                        raise ValueError("Invalid issue response")
                    result = f"{repository}#{number}"
                elif kind == "calendar_event":
                    cal = Calendar()
                    cal.add("prodid", "-//MindVoid//Approved events//EN")
                    cal.add("version", "2.0")
                    event = Event()
                    event.add("uid", action_id + "@mindvoid")
                    event.add("dtstamp", approved_at)
                    event.add("dtstart", datetime.fromisoformat(proposal["details"]["start_at"]))
                    event.add("dtend", datetime.fromisoformat(proposal["details"]["end_at"]))
                    event.add("summary", proposal["title"])
                    event.add("description", proposal["description"])
                    if proposal["details"]["location"]:
                        event.add("location", proposal["details"]["location"])
                    cal.add_component(event)
                    for account, password in credential.items():
                        url = (settings["url"].rstrip("/") + "/remote.php/dav/calendars/"
                               + quote(account, safe="") + "/" + quote(settings["calendar"], safe="")
                               + "/" + action_id + ".ics")
                        response = client.put(url, content=cal.to_ical(), auth=(account, password),
                                              headers={"Content-Type": "text/calendar; charset=utf-8",
                                                       "If-None-Match": "*"})
                        response.raise_for_status()
                    result = action_id
                else:
                    raise IntegrationUnavailable("This action must be scheduled, not dispatched immediately")
                if not isinstance(result, str) or not 1 <= len(result) <= 250:
                    raise ValueError("Receiver did not identify its record")
                return result
        except (httpx.HTTPError, ValueError) as error:
            raise DeliveryUncertain("Delivery may have completed; verify the destination before recovery") from error

    def send_notice(self, proposal, token, action_id):
        settings = self.config["reminder"]
        room = quote(proposal["destination"]["room_id"], safe="")
        url = settings["url"].rstrip("/") + f"/_matrix/client/v3/rooms/{room}/send/m.room.message/{action_id}"
        try:
            with httpx.Client(timeout=20, follow_redirects=False) as client:
                body = read_json(client.put(url, json={
                    "msgtype": "m.notice", "body": proposal["title"] + "\n" + proposal["description"],
                }, headers={"Authorization": "Bearer " + token}))
            event = body.get("event_id")
            if not isinstance(event, str) or not event:
                raise ValueError("Invalid Matrix event")
            return event
        except (httpx.HTTPError, ValueError) as error:
            raise DeliveryUncertain("Reminder delivery needs verification; do not change its transaction/session") from error

    def verify_delivery(self, proposal, reference):
        credential = self.prepare(proposal)
        kind, settings = proposal["kind"], self.config[proposal["kind"]]
        try:
            with httpx.Client(timeout=20, follow_redirects=False) as client:
                if kind == "family_task":
                    records = []
                    for params in ({}, {"status": "DONE"}):
                        if proposal.get("details"):
                            params = dict(params, type=proposal["details"]["list_type"])
                        response = client.get(settings["url"].rstrip("/") + "/api/tasks", params=params,
                                              headers={"Authorization": "Bearer " + credential})
                        response.raise_for_status()
                        page = response.json()
                        if not isinstance(page, list) or any(not isinstance(item, dict) for item in page):
                            raise ValueError("Invalid task list")
                        records.extend(page)
                    record = next((r for r in records if r.get("id") == reference), None)
                    due_matches = record is not None and record.get("dueDate") is None and proposal["due_at"] is None
                    if record and record.get("dueDate") and proposal["due_at"]:
                        due_matches = (datetime.fromisoformat(record["dueDate"].replace("Z", "+00:00"))
                                       == datetime.fromisoformat(proposal["due_at"]))
                    return bool(record and record.get("title") == proposal["title"]
                                and record.get("description") == proposal["description"]
                                and record.get("type") == family_task_payload(proposal)["type"]
                                and record.get("priority") == "MEDIUM"
                                and record.get("isRepeating") is False
                                and "assigneeId" in record
                                and record["assigneeId"] == family_task_payload(proposal).get("assigneeId")
                                and due_matches)
                if kind == "grocery_item":
                    response = client.get(settings["url"].rstrip("/") + "/api/grocery",
                                          headers={"Authorization": "Bearer " + credential})
                    response.raise_for_status()
                    records = response.json()
                    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
                        raise ValueError("Invalid grocery list")
                    matches = [record for record in records if record.get("id") == reference]
                    return len(matches) == 1 and self.grocery_matches(matches[0], proposal)
                if kind == "budget_entry":
                    detail = proposal["details"]
                    response = client.get(settings["url"].rstrip("/") + "/api/transactions", params={
                        "startDate": detail["date"], "endDate": detail["date"],
                        "categoryFilter": detail["category"]})
                    response.raise_for_status()
                    records = response.json()
                    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
                        raise ValueError("Invalid expense list")
                    record = next((r for r in records if r.get("id") == reference), None)
                    return bool(record and record.get("description") == proposal["description"]
                                and Decimal(str(record.get("amount"))) == Decimal(detail["amount"])
                                and record.get("category") == detail["category"]
                                and str(record.get("date", ""))[:10] == detail["date"]
                                and record.get("debt_id") is None and record.get("group_id") is None)
                if kind == "github_issue":
                    repository, number = reference.rsplit("#", 1)
                    if repository != proposal["destination"]["repository"] or not number.isdecimal():
                        return False

                    record = read_json(client.get(f"https://api.github.com/repos/{repository}/issues/{number}",
                                                  headers={"Authorization": "Bearer " + credential}))
                    return ("pull_request" not in record and record.get("title") == proposal["title"]
                            and record.get("body") == proposal["description"])
                if kind == "calendar_event":
                    for account, password in credential.items():
                        url = (settings["url"].rstrip("/") + "/remote.php/dav/calendars/"
                               + quote(account, safe="") + "/" + quote(settings["calendar"], safe="")
                               + "/" + reference + ".ics")
                        response = client.get(url, auth=(account, password))
                        response.raise_for_status()
                        events = Calendar.from_ical(response.content).walk("VEVENT")
                        if len(events) != 1:
                            return False
                        event = events[0]
                        if (str(event.get("uid")) != reference + "@mindvoid"
                                or str(event.get("summary")) != proposal["title"]
                                or str(event.get("description", "")) != proposal["description"]
                                or event.decoded("dtstart") != datetime.fromisoformat(proposal["details"]["start_at"])
                                or event.decoded("dtend") != datetime.fromisoformat(proposal["details"]["end_at"])
                                or str(event.get("location", "")) != proposal["details"]["location"]):
                            return False
                    return True
                if kind == "reminder":
                    room, event = quote(proposal["destination"]["room_id"], safe=""), quote(reference, safe="")
                    record = read_json(client.get(
                        settings["url"].rstrip("/") + f"/_matrix/client/v3/rooms/{room}/event/{event}",
                        headers={"Authorization": "Bearer " + credential}))
                    content = record.get("content")
                    return (record.get("sender") == settings["user_id"] and isinstance(content, dict)
                            and content.get("msgtype") == "m.notice"
                            and content.get("body") == proposal["title"] + "\n" + proposal["description"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError, InvalidOperation) as error:
            raise IntegrationUnavailable("Could not verify the exact delivered action; no retry was performed") from error
        return False

    @staticmethod
    def grocery_matches(record, proposal):
        return (isinstance(record, dict) and all(field in record and record[field] == value
                                                for field, value in proposal["details"].items()))
