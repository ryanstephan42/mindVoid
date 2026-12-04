"""Strict proposal details and public destination binding for optional integrations."""

import json
import os
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo
from uuid import UUID


class ProposalInvalid(ValueError):
    pass


TASK_LISTS = {"GIFT": "Gift Ideas", "TRAVEL": "Travel",
              "MAINTENANCE": "Home Maintenance", "CHORE": "Chore Board"}


def task_list_types(settings):
    values = settings.get("list_types", [])
    if (not isinstance(values, list) or any(not isinstance(value, str) or value not in TASK_LISTS
                                           for value in values) or len(values) != len(set(values))):
        raise ProposalInvalid("Task list types must be distinct supported shared board views")
    return sorted(values)


def instant(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ProposalInvalid("Action time must be an ISO8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ProposalInvalid("Action time is invalid") from error
    if parsed.tzinfo is None:
        raise ProposalInvalid("Action time needs a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def details(kind, value):
    fields = {
        "family_task": {"list_type"},
        "grocery_item": {"name", "quantity", "details"},
        "calendar_event": {"start_at", "end_at", "timezone", "location"},
        "budget_entry": {"date", "amount", "currency", "category"},
        "github_issue": {"repository"},
        "reminder": {"timezone"},
    }
    if kind not in fields or not isinstance(value, dict):
        raise ProposalInvalid("Action details have an invalid shape")
    allowed = (fields[kind], fields[kind] | {"inferences"}) if kind == "calendar_event" else (fields[kind],)
    if set(value) not in allowed:
        raise ProposalInvalid("Action details have an invalid shape")
    result = dict(value)
    if kind == "family_task" and (not isinstance(value["list_type"], str) or value["list_type"] not in TASK_LISTS):
        raise ProposalInvalid("Task list must be a supported shared board view")
    if kind == "grocery_item":
        if not isinstance(value["name"], str) or not 1 <= len(value["name"].strip()) <= 200:
            raise ProposalInvalid("Grocery item needs a bounded nonempty name")
        for field, maximum in (("quantity", 200), ("details", 2000)):
            text = value[field]
            if text is not None and (not isinstance(text, str) or not 1 <= len(text.strip()) <= maximum):
                raise ProposalInvalid("Grocery quantity/details must be nonempty text or null")
        result["name"] = value["name"].strip()
    if kind in ("calendar_event", "reminder"):
        if not isinstance(value["timezone"], str) or len(value["timezone"]) > 80:
            raise ProposalInvalid("Action timezone is invalid")
        try:
            ZoneInfo(value["timezone"])
        except (ValueError, KeyError) as error:
            raise ProposalInvalid("Action timezone is unknown") from error
    if kind == "calendar_event":
        result["start_at"], result["end_at"] = instant(value["start_at"]), instant(value["end_at"])
        if datetime.fromisoformat(result["end_at"]) <= datetime.fromisoformat(result["start_at"]):
            raise ProposalInvalid("Calendar end must be after start")
        if not isinstance(value["location"], str) or len(value["location"]) > 500:
            raise ProposalInvalid("Calendar location is invalid")
        if "inferences" in value:
            inferred = value["inferences"]
            if (not isinstance(inferred, dict) or not inferred
                    or not set(inferred) <= {"time_of_day", "duration"}):
                raise ProposalInvalid("Calendar inference metadata is invalid")
            for field, entry in inferred.items():
                keys = {"value", "reason"} if field == "time_of_day" else {"minutes", "reason"}
                if (not isinstance(entry, dict) or set(entry) != keys or not isinstance(entry["reason"], str)
                        or not 1 <= len(entry["reason"].strip()) <= 200):
                    raise ProposalInvalid("Calendar inference needs a bounded explanation")
                if field == "time_of_day":
                    expected = "AM" if datetime.fromisoformat(result["start_at"]).astimezone(
                        ZoneInfo(value["timezone"])).hour < 12 else "PM"
                    if entry["value"] != expected:
                        raise ProposalInvalid("Inferred AM/PM must match the event start")
                else:
                    minutes = entry["minutes"]
                    actual = (datetime.fromisoformat(result["end_at"]) -
                              datetime.fromisoformat(result["start_at"])).total_seconds() / 60
                    if type(minutes) is not int or not 1 <= minutes <= 720 or minutes != actual:
                        raise ProposalInvalid("Inferred duration must match the event and be 1-720 minutes")
    if kind == "budget_entry":
        try:
            if not isinstance(value["date"], str) or date.fromisoformat(value["date"]).isoformat() != value["date"]:
                raise ProposalInvalid("Expense date must be YYYY-MM-DD")
            if not isinstance(value["amount"], str) or len(value["amount"]) > 32:
                raise ProposalInvalid("Expense amount must be decimal text")
            amount = Decimal(value["amount"])
            if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
                raise ProposalInvalid("USD expense needs positive whole cents")
            if Decimal(str(float(amount))) != amount:
                raise ProposalInvalid("Expense amount exceeds receiver precision")
        except (ValueError, InvalidOperation, OverflowError) as error:
            raise ProposalInvalid("Expense amount or date is invalid") from error
        if value["currency"] != "USD":
            raise ProposalInvalid("Only the approved USD expense ledger is supported")
        if not isinstance(value["category"], str) or not 1 <= len(value["category"]) <= 200:
            raise ProposalInvalid("Expense needs an existing category")
        result["amount"] = format(amount, ".2f")
    if kind == "github_issue":
        repository = value["repository"]
        if (not isinstance(repository, str) or len(repository) > 200 or repository.count("/") != 1
                or any(not part or not all(c.isalnum() or c in "-_." for c in part)
                       for part in repository.split("/"))):
            raise ProposalInvalid("Issue repository is invalid")
    return result


def configuration():
    path = os.getenv("MINDVOID_ACTION_CONFIG_FILE")
    if not path:
        return {}
    file = Path(path)
    if file.stat().st_mode & 0o077:
        raise ProposalInvalid("Action configuration must be owner-only")
    value = json.loads(file.read_text())
    if not isinstance(value, dict):
        raise ProposalInvalid("Action configuration must be an object")
    ZoneInfo(value.get("timezone", "America/New_York"))
    return value


def destination(proposal, config):
    kind = proposal["kind"]
    settings = config.get(kind)
    if not isinstance(settings, dict):
        raise ProposalInvalid("This action integration is not configured")
    if kind == "family_task":
        result = {"kind": kind, "url": settings["url"], "label": "Family task board"}
        if proposal.get("details") is not None:
            list_type = details(kind, proposal["details"])["list_type"]
            if list_type not in task_list_types(settings):
                raise ProposalInvalid("Requested task list is not configured; review available destinations")
            result.update(list_type=list_type, label=TASK_LISTS[list_type], username=settings["username"])
        if "default_assignee" in settings:
            assignee = settings["default_assignee"]
            if (not isinstance(assignee, dict) or set(assignee) != {"id", "name"}
                    or not isinstance(assignee["id"], str) or not isinstance(assignee["name"], str)
                    or not 1 <= len(assignee["name"].strip()) <= 200):
                raise ProposalInvalid("Default task assignee needs a validated member ID and name")
            try:
                identifier = UUID(assignee["id"])
            except ValueError as error:
                raise ProposalInvalid("Default task assignee ID is invalid") from error
            if not identifier.int or str(identifier) != assignee["id"]:
                raise ProposalInvalid("Default task assignee ID must be a canonical member UUID")
            result["assignee"] = dict(assignee)
        return result
    if kind == "grocery_item":
        return {"kind": kind, "url": settings["url"], "label": "Grocery List",
                "list_type": "GROCERY", "username": settings["username"]}
    if kind == "calendar_event":
        accounts = sorted(settings["accounts"])
        if not accounts:
            raise ProposalInvalid("Calendar has no approved accounts")
        return {"kind": kind, "url": settings["url"], "calendar": settings["calendar"],
                "accounts": accounts, "label": "Nextcloud family calendars"}
    if kind == "budget_entry":
        return {"kind": kind, "url": settings["url"], "currency": "USD",
                "label": "Shared BudgetApp expense ledger"}
    if kind == "github_issue":
        repository = proposal["details"]["repository"]
        allowed = {name.lower(): name for name in settings["repositories"]}
        if repository.lower() not in allowed:
            raise ProposalInvalid("Issue repository is outside the approved allowlist")
        return {"kind": kind, "repository": allowed[repository.lower()], "label": "GitHub issue"}
    if kind == "reminder":
        return {"kind": kind, "url": settings["url"], "room_id": settings["room_id"],
                "label": "Matrix family inbox", "timezone": config["timezone"]}
    raise ProposalInvalid("Unsupported action destination")


def bind_destination(proposal, config):
    if proposal["kind"] in ("none", "clarification"):
        return proposal
    result = dict(proposal, destination=destination(proposal, config))
    if result["kind"] == "budget_entry":
        allowed = {name.lower(): name for name in config["budget_entry"]["categories"] if name.lower() != "uncategorized"}
        category = result["details"]["category"].lower()
        if category not in allowed:
            raise ProposalInvalid("Expense category is not an explicit configured category")
        result["details"] = dict(result["details"], category=allowed[category])
    if "details" in result and result["kind"] in ("calendar_event", "reminder"):
        if result["details"]["timezone"] != config.get("timezone"):
            raise ProposalInvalid("Proposal timezone differs from the approved timezone")
    return result


def public_action(proposal):
    if proposal is None or proposal["kind"] in ("none", "clarification"):
        return None
    return {"kind": proposal["kind"], "title": proposal["title"], "description": proposal["description"],
            "due_at": proposal["due_at"], "details": proposal.get("details"),
            "destination": proposal.get("destination")}


def family_task_payload(proposal):
    if proposal["kind"] != "family_task":
        return None
    payload = {"title": proposal["title"], "description": proposal["description"],
               "type": proposal.get("details", {}).get("list_type", "FAMILY"),
               "priority": "MEDIUM", "dueDate": proposal["due_at"],
               "isRepeating": False}
    assignee = proposal.get("destination", {}).get("assignee")
    if assignee is not None:
        payload["assigneeId"] = assignee["id"]
    return payload


def receipt_link(proposal, reference):
    if not reference or proposal["kind"] != "github_issue":
        return None
    repository = proposal.get("destination", {}).get("repository")
    prefix = str(repository) + "#"
    if not reference.startswith(prefix) or not reference[len(prefix):].isdecimal():
        return None
    details("github_issue", {"repository": repository})
    return f"https://github.com/{repository}/issues/{reference[len(prefix):]}"
