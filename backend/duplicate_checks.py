"""Conservative bounded read-only duplicate candidates; never model authority."""

import hashlib
import json
import re
from xml.etree.ElementTree import ParseError
from datetime import datetime
from decimal import Decimal
from urllib.parse import quote

import httpx

from action_integrations import IntegrationUnavailable, ApprovalChanged
from action_proposals import family_task_payload


def normalized(value):
    return " ".join(re.findall(r"\w+", str(value or "").casefold()))


def signature(proposal):
    kind, detail = proposal["kind"], proposal.get("details") or {}
    target = proposal.get("destination")
    if kind == "grocery_item":
        fields = normalized(detail["name"])
    elif kind == "calendar_event":
        fields = (normalized(proposal["title"]), detail["start_at"], detail["end_at"])
    elif kind == "budget_entry":
        fields = (detail["date"], str(Decimal(detail["amount"])), detail["category"],
                  normalized(proposal["description"] or proposal["title"]))
    else:
        fields = (normalized(proposal["title"]), proposal["due_at"],
                  detail.get("list_type", "FAMILY") if kind == "family_task" else detail)
    return json.dumps([kind, target, fields], sort_keys=True)


def bounded_records(response):
    response.raise_for_status()
    records = response.json()
    if not isinstance(records, list) or len(records) > 500 or any(not isinstance(row, dict) for row in records):
        raise IntegrationUnavailable("Duplicate check response is invalid or exceeds its bounded coverage")
    return records


def provider_candidates(router, proposal, credential):
    kind, target = proposal["kind"], proposal["destination"]
    settings = router.config[kind]
    matches, coverage = [], []
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        if kind in ("family_task", "grocery_item"):
            headers = {"Authorization": "Bearer " + credential}
            if kind == "grocery_item":
                rows = bounded_records(client.get(settings["url"].rstrip("/") + "/api/grocery", headers=headers))
                rows = [row for row in rows if row.get("completed") is False
                        and normalized(row.get("name")) == normalized(proposal["details"]["name"])]
                coverage = ["Active shared grocery items; completed purchases can be added again"]
            else:
                task_type = family_task_payload(proposal)["type"]
                rows = []
                for params in ({"type": task_type}, {"type": task_type, "status": "DONE"}):
                    page = bounded_records(client.get(settings["url"].rstrip("/") + "/api/tasks",
                                                       params=params, headers=headers))
                    if any(row.get("type") != task_type for row in page):
                        raise IntegrationUnavailable("Duplicate check task type filter did not hold")
                    rows.extend(page)
                due = proposal["due_at"]
                def due_matches(row):
                    actual = row.get("dueDate")
                    return (actual is None and due is None) or bool(actual and due and
                        datetime.fromisoformat(actual.replace("Z", "+00:00")) == datetime.fromisoformat(due))
                rows = [row for row in rows if normalized(row.get("title")) == normalized(proposal["title"])
                        and due_matches(row)]
                coverage = ["Exact title/date in the approved task type, active and completed"]
            for row in rows:
                identifier = row.get("id")
                if not isinstance(identifier, str) or not identifier:
                    raise IntegrationUnavailable("Duplicate candidate has no stable record ID")
                matches.append({"provider_id": identifier, "title": row.get("name", row.get("title")),
                                "state": row.get("status", "active"), "destination": target["label"]})
        elif kind == "budget_entry":
            detail = proposal["details"]
            rows = bounded_records(client.get(settings["url"].rstrip("/") + "/api/transactions", params={
                "startDate": detail["date"], "endDate": detail["date"], "categoryFilter": detail["category"]}))
            for row in rows:
                if (str(row.get("date", ""))[:10] == detail["date"] and row.get("category") == detail["category"]
                        and Decimal(str(row.get("amount"))) == Decimal(detail["amount"])
                        and normalized(row.get("description")) == normalized(proposal["description"])
                        and row.get("debt_id") is None and row.get("group_id") is None):
                    matches.append({"provider_id": str(row["id"]), "title": row.get("description"),
                                    "state": "recorded", "destination": target["label"]})
            coverage = ["Exact description/amount/category/date in approved expense ledger"]
        elif kind == "github_issue":
            repository = target["repository"]
            response = client.get(f"https://api.github.com/repos/{repository}/issues",
                                  params={"state": "all", "per_page": 100, "sort": "created", "direction": "desc"},
                                  headers={"Authorization": "Bearer " + credential,
                                           "Accept": "application/vnd.github+json"})
            rows = bounded_records(response)
            for row in rows:
                if "pull_request" not in row and normalized(row.get("title")) == normalized(proposal["title"]):
                    matches.append({"provider_id": f"{repository}#{row['number']}", "title": row["title"],
                                    "state": row["state"], "destination": repository})
            coverage = ["Latest 100 repository issues (open and closed); older/external duplicates not excluded"]
        elif kind == "calendar_event":
            from icalendar import Calendar
            from xml.etree import ElementTree as ET
            detail = proposal["details"]
            start = datetime.fromisoformat(detail["start_at"]).strftime("%Y%m%dT%H%M%SZ")
            end = datetime.fromisoformat(detail["end_at"]).strftime("%Y%m%dT%H%M%SZ")
            query = (f'<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                     f'<d:prop><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR">'
                     f'<c:comp-filter name="VEVENT"><c:time-range start="{start}" end="{end}"/>'
                     '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
            for account, password in credential.items():
                url = (settings["url"].rstrip("/") + "/remote.php/dav/calendars/"
                       + quote(account, safe="") + "/" + quote(settings["calendar"], safe="") + "/")
                response = client.request("REPORT", url, content=query, auth=(account, password),
                                          headers={"Depth": "1", "Content-Type": "application/xml"})
                response.raise_for_status()
                if len(response.content) > 2 * 1024 * 1024:
                    raise IntegrationUnavailable("Calendar duplicate check exceeds bounded coverage")
                root = ET.fromstring(response.content)
                records = root.findall(".//{urn:ietf:params:xml:ns:caldav}calendar-data")
                if len(records) > 500:
                    raise IntegrationUnavailable("Calendar duplicate check exceeds bounded coverage")
                for record in records:
                    for event in Calendar.from_ical(record.text).walk("VEVENT"):
                        if normalized(event.get("summary")) == normalized(proposal["title"]):
                            matches.append({"provider_id": str(event.get("uid")), "title": str(event.get("summary")),
                                            "state": "overlapping event", "destination": target["label"]})
            coverage = ["Matching-title overlapping events in configured calendars; recurrence/provider limits may apply"]
        else:
            coverage = ["Local reminder history only; Matrix inbox is not exhaustively searched"]
    unique = {json.dumps(match, sort_keys=True): match for match in matches}
    if len(unique) > 20:
        raise IntegrationUnavailable("Too many duplicate candidates; manual destination inspection required")
    return list(unique.values()), coverage


def assess(db, job, router=None, credential=None):
    from main import (processing_records, canonical_json, DuplicateReviewModel, ProcessingActionModel)
    proposal = json.loads(job.proposal)
    candidates, coverage, error = [], ["Local pending and delivered action history"], None
    for other in processing_records(db):
        if other.id == job.id or not other.proposal or other.status in (
                "expanded", "none", "needs_details", "dismissed", "kept", "stale", "held"):
            continue
        if other.status != "done" and other.status != "uncertain":
            if isinstance(job, ProcessingActionModel) and isinstance(other, ProcessingActionModel) and other.parent_id == job.parent_id:
                if other.ordinal >= job.ordinal:
                    continue
            elif (other.created_at, other.id) >= (job.created_at, job.id):
                continue
        previous = json.loads(other.proposal)
        if previous["kind"] in ("none", "clarification"):
            continue
        if signature(previous) == signature(proposal):
            candidates.append({"action_id": other.id, "provider_id": other.external_id,
                               "state": other.status, "title": previous["title"],
                               "destination": (previous.get("destination") or {}).get("label", "Task board")})
    if router is not None:
        try:
            if credential is None:
                credential = router.prepare(proposal)
            found, checked = router.duplicate_candidates(proposal, credential)
            candidates.extend(found)
            coverage.extend(checked)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError,
                IntegrationUnavailable, ApprovalChanged, OSError, ParseError):
            error = "Provider duplicate check unavailable or invalid; review and refresh before creating"
    else:
        coverage.append("Provider duplicate lookup unavailable; local history is not comprehensive")
    evidence = {"candidates": candidates[:20], "coverage": coverage, "error": error,
                "held": bool(candidates or error)}
    text = canonical_json(evidence)
    digest = hashlib.sha256((job.source_revision + job.proposal_hash + text).encode()).hexdigest()
    review = db.get(DuplicateReviewModel, job.id)
    if review is None:
        review = DuplicateReviewModel(job_id=job.id)
        db.add(review)
    review.evidence, review.evidence_hash = text, digest
    held = evidence["held"] and review.override_hash != digest
    if held:
        job.status, job.approved_at = "held", None
        job.error = error or "Possible duplicate; explicit manual decision required for this action only"
        job.lease_token, job.lease_until = None, None
    db.flush()
    return held
