"""Server worker: classify new thoughts, then dispatch explicitly approved tasks."""

import argparse
import fcntl
import hashlib
import json
import logging
import os
import time
import uuid
from datetime import timedelta, timezone, datetime
from pathlib import Path

import httpx
from copilot_classifier import ClassificationError, classify_thought, validate_interpretation
from main import (
    ProcessingJobModel, ProcessingInterpretationModel, ScheduledNoticeModel, IssueWatchModel, WorkerHealthModel,
    SessionLocal, begin_sync, canonical_json,
    current_processing_thought, family_task_payload, processing_enabled, utc_now,
    report_worker_health,
    maybe_auto_approve, automatic_approval_current,
    ProcessingActionModel, ProcessingSourceModel, AutoApprovalEnrollmentModel, processing_job,
)
from duplicate_checks import assess
from action_proposals import configuration
from action_integrations import ActionRouter, ApprovalChanged, IntegrationUnavailable, DeliveryUncertain

logger = logging.getLogger(__name__)


def now():
    return utc_now().replace(tzinfo=None)


class TaskBoard:
    def __init__(self, base_url, *, token_file=None, username=None, password=None):
        url = httpx.URL(base_url)
        if (url.scheme not in ("http", "https") or url.username or url.password
                or url.query or url.fragment):
            raise ValueError("Task board URL must not include credentials, query or fragment")
        if url.scheme != "https" and url.host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Task board credentials require HTTPS except on server loopback")
        self.base_url = base_url.rstrip("/")
        self.token_file = token_file
        self.username = username
        self.password = password

    def prepare(self):
        if self.token_file:
            token = Path(self.token_file).read_text().strip()
            if not token:
                raise IntegrationUnavailable("Task board token file is empty")
            return token
        if not self.username or not self.password:
            raise IntegrationUnavailable("Task board credentials have not been configured")
        try:
            with httpx.Client(timeout=15, follow_redirects=False) as client:
                response = client.post(self.base_url + "/api/users/login",
                                       json={"username": self.username, "password": self.password})
                response.raise_for_status()
                body = response.json()
                token = body.get("token") if isinstance(body, dict) else None
                if not isinstance(token, str) or not token:
                    raise IntegrationUnavailable("Task board returned an invalid login response")
                return token
        except (httpx.HTTPError, ValueError) as error:
            raise IntegrationUnavailable("Task board authentication failed") from error

    def send(self, payload, token):
        # No automatic POST retry: this deployed API has no idempotency contract.
        try:
            with httpx.Client(timeout=20, follow_redirects=False) as client:
                response = client.post(self.base_url + "/api/tasks", json=payload,
                                       headers={"Authorization": "Bearer " + token})
                response.raise_for_status()
                body = response.json()
                external_id = body.get("id") if isinstance(body, dict) else None
                if not isinstance(external_id, str) or not 1 <= len(external_id) <= 100:
                    raise DeliveryUncertain("Task board response did not identify the task")
                return external_id
        except (httpx.HTTPError, ValueError) as error:
            raise DeliveryUncertain(
                "Task delivery outcome is uncertain; verify the task board before any manual retry"
            ) from error


class Processor:
    def __init__(self, sessions=SessionLocal, classifier=classify_thought, taskboard=None, integrations=None):
        self.sessions = sessions
        self.classifier = classifier
        self.taskboard = taskboard
        self.integrations = integrations

    def claim(self):
        with self.sessions() as db:
            begin_sync(db)
            timestamp = now()
            # An interrupted POST cannot safely be replayed. Keep the audit row.
            candidates = []
            for model in (ProcessingJobModel, ProcessingActionModel):
                db.query(model).filter(model.status == "sending", model.lease_until < timestamp).update({
                    "status": "uncertain", "error": "Worker interrupted during delivery; verify destination",
                    "lease_token": None})
                db.query(model).filter(model.status.in_(["classifying", "preparing"]),
                                       model.lease_until < timestamp).update({
                    "status": "queued", "lease_token": None, "lease_until": None})
                db.query(model).filter(model.status == "queued", model.approved_at.is_not(None)).update({"status": "approved"})
                candidate = db.query(model).filter(model.status.in_(["queued", "approved"]),
                                                    model.available_at <= timestamp).order_by(model.created_at).first()
                if candidate is not None:
                    candidates.append(candidate)
            job = min(candidates, key=lambda row: row.created_at) if candidates else None
            if job is None:
                db.commit()
                return None
            thought = current_processing_thought(job, db)
            if thought is None:
                job.status = "stale"
                db.commit()
                return None
            work = "dispatch" if job.status == "approved" else "classify"
            token = str(uuid.uuid4())
            job.status = "preparing" if work == "dispatch" else "classifying"
            job.lease_token = token
            job.lease_until = timestamp + timedelta(seconds=180)
            job.attempts += 1
            mode = db.get(ProcessingInterpretationModel, job.id)
            result = (job.id, token, work, thought.title or "", thought.content,
                      thought.created_at.replace(tzinfo=timezone.utc), bool(mode and mode.forced))
            db.commit()
            return result

    def retry(self, job_id, token, message, *, dispatch=False):
        with self.sessions() as db:
            begin_sync(db)
            job = processing_job(db, job_id)
            if job is not None and job.lease_token == token:
                job.error = message[:500]
                job.status = ("approved" if dispatch else "queued") if job.attempts < 5 else "failed"
                job.available_at = now() + timedelta(seconds=min(300, 15 * 2 ** min(job.attempts, 4)))
                job.lease_token = None
                job.lease_until = None
                logger.warning("Processing job %s failed: %s", job_id, message)
            db.commit()

    def run_once(self):
        if not processing_enabled():
            return False
        work = self.claim()
        if work is None:
            return False
        job_id, token, kind, title, content, reference, forced = work
        if kind == "classify":
            try:
                interpreted = validate_interpretation(self.classifier(
                    title, content, reference_time=reference, forced=forced), forced=forced)
                proposals = interpreted.get("actions", [interpreted])
                for index, proposal in enumerate(proposals):
                    if self.integrations is not None:
                        proposals[index] = self.integrations.bind(proposal)
                    elif proposal["kind"] == "grocery_item" or (
                            proposal["kind"] == "family_task" and proposal.get("details")):
                        raise IntegrationUnavailable("Named lists require explicitly configured action integrations")
            except (ClassificationError, IntegrationUnavailable) as error:
                self.retry(job_id, token, str(error))
                return True
            with self.sessions() as db:
                begin_sync(db)
                job = db.get(ProcessingJobModel, job_id)
                if job is not None and job.lease_token == token and job.status == "classifying":
                    if current_processing_thought(job, db) is None:
                        job.status = "stale"
                    else:
                        if db.get(ProcessingSourceModel, job.id) is None:
                            thought = current_processing_thought(job, db)
                            db.add(ProcessingSourceModel(job_id=job.id, source=canonical_json({
                                "id": thought.id, "created_at": thought.created_at.replace(tzinfo=timezone.utc).isoformat(),
                                "title": thought.title, "content": thought.content, "needs_action": thought.needs_action})))
                        if "actions" in interpreted and proposals:
                            job.status = "expanded"
                            enrollment = db.get(AutoApprovalEnrollmentModel, job.id)
                            for ordinal, proposal in enumerate(proposals):
                                child = ProcessingActionModel(
                                    id=str(uuid.uuid5(uuid.UUID(job.id), str(ordinal))), parent_id=job.id,
                                    ordinal=ordinal, thought_id=job.thought_id, source_revision=job.source_revision,
                                    proposal=canonical_json(proposal), status=(
                                        "needs_details" if proposal["kind"] == "clarification" else "proposed"))
                                child.proposal_hash = hashlib.sha256(child.proposal.encode()).hexdigest()
                                db.add(child)
                                db.flush()
                                if enrollment is not None and not forced:
                                    db.add(AutoApprovalEnrollmentModel(job_id=child.id, policy_revision=enrollment.policy_revision))
                                    db.flush()
                                if child.status == "proposed":
                                    assess(db, child, self.integrations)
                                    maybe_auto_approve(child, db)
                        else:
                            proposal = proposals[0] if proposals else {
                                "kind": "none", "title": "", "description": "", "due_at": None,
                                "reason": "An ordinary thought; no concrete action requested"}
                            job.proposal = canonical_json(proposal)
                            job.proposal_hash = hashlib.sha256(job.proposal.encode()).hexdigest()
                            job.status = {"none": "none", "clarification": "needs_details"}.get(proposal["kind"], "proposed")
                            if job.status == "proposed":
                                assess(db, job, self.integrations)
                                maybe_auto_approve(job, db)
                        job.attempts = 0
                        if job.status != "held":
                            job.error = None
                    job.lease_token = None
                    job.lease_until = None
                db.commit()
            return True
        with self.sessions() as db:
            begin_sync(db)
            job = processing_job(db, job_id)
            if not automatic_approval_current(job, db):
                db.commit()
                return True
            proposal = json.loads(job.proposal)
            db.commit()
        try:
            if self.integrations is not None:
                credential = self.integrations.prepare(proposal)
            elif self.taskboard is None:
                raise IntegrationUnavailable("Family task integration has not been configured")
            else:
                credential = self.taskboard.prepare()
        except ApprovalChanged as error:
            with self.sessions() as db:
                begin_sync(db)
                job = processing_job(db, job_id)
                if job is not None and job.lease_token == token:
                    job.status, job.error = "stale", str(error)
                    job.lease_token, job.lease_until = None, None
                db.commit()
            return True
        except (IntegrationUnavailable, OSError) as error:
            self.retry(job_id, token, str(error), dispatch=True)
            return True
        # Persist sending before the external call. Recovery never replays this row.
        with self.sessions() as db:
            begin_sync(db)
            job = processing_job(db, job_id)
            if job is None or job.lease_token != token or job.status != "preparing":
                db.commit()
                return True
            if current_processing_thought(job, db) is None:
                job.status = "stale"
                db.commit()
                return True
            if assess(db, job, self.integrations, credential):
                db.commit()
                return True
            job.status = "sending"
            db.commit()
        with self.sessions() as db:
            begin_sync(db)
            job = processing_job(db, job_id)
            if job is None or job.lease_token != token or job.status != "sending":
                db.commit()
                return True
            if current_processing_thought(job, db) is None:
                job.status = "stale"
            elif not automatic_approval_current(job, db):
                pass
            else:
                # Hold the SQLite write lock during dispatch so edits/deletes cannot
                # cross the final revision check and the approved external write.
                try:
                    if proposal["kind"] == "reminder":
                        if self.integrations is None:
                            raise IntegrationUnavailable("Reminder integration is not configured")
                        db.add(ScheduledNoticeModel(
                            id=job.id, thought_id=job.thought_id, source_revision=job.source_revision,
                            proposal=job.proposal,
                            due_at=datetime.fromisoformat(proposal["due_at"]).replace(tzinfo=None),
                        ))
                        job.external_id = job.id
                    elif self.integrations is not None:
                        job.external_id = self.integrations.send(
                            proposal, credential, job.id, job.approved_at.replace(tzinfo=timezone.utc))
                        if proposal["kind"] == "github_issue":
                            repository, number = job.external_id.rsplit("#", 1)
                            if db.query(IssueWatchModel).filter_by(repository=repository, number=int(number)).first() is None:
                                db.add(IssueWatchModel(repository=repository, number=int(number)))
                    else:
                        job.external_id = self.taskboard.send(family_task_payload(proposal), credential)
                    job.status = "done"
                    job.error = None
                except DeliveryUncertain as error:
                    job.status = "uncertain"
                    job.error = str(error)
                    logger.warning("Processing job %s: delivery uncertain", job_id)
            job.lease_token = None
            job.lease_until = None
            db.commit()
        return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    taskboard = None
    if os.getenv("TASKBOARD_BASE_URL"):
        taskboard = TaskBoard(
            os.environ["TASKBOARD_BASE_URL"], token_file=os.getenv("TASKBOARD_TOKEN_FILE"),
            username=os.getenv("TASKBOARD_USERNAME"), password=os.getenv("TASKBOARD_PASSWORD"),
        )
    config = configuration()
    processor = Processor(taskboard=taskboard, integrations=ActionRouter(config) if config else None)
    from issue_plans import PlanProcessor
    from reminder_worker import NoticeProcessor
    lock = Path(os.getenv("MINDVOID_WORKER_LOCK", ".mindvoid-worker.lock")).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Another MindVoid worker already owns the runtime lock")
    plans = PlanProcessor()
    plans.recover()
    notices = (NoticeProcessor(SessionLocal, processor.integrations)
               if processor.integrations and os.getenv("MINDVOID_SEPARATE_NOTICES") != "1" else None)
    next_watch_refresh = 0
    while True:
        try:
            with SessionLocal() as db:
                begin_sync(db)
                report_worker_health(db, 1, "running")
                db.commit()
            did_work = processor.run_once()
            if notices is not None and processing_enabled():
                did_work = notices.run_once() or did_work
            if processing_enabled() and time.monotonic() >= next_watch_refresh:
                plans.refresh_watches()
                next_watch_refresh = time.monotonic() + 30
            did_work = plans.run_once() or did_work
        except Exception as error:
            # Do not log exception payloads which may contain private thought text.
            logger.error("Worker failed (%s); inspect database/service configuration (details withheld)",
                         type(error).__name__)
            from sqlalchemy.exc import SQLAlchemyError
            try:
                with SessionLocal() as db:
                    begin_sync(db)
                    report_worker_health(db, 1, "failed",
                                         f"Worker stopped ({type(error).__name__}); server attention required")
                    db.commit()
            except SQLAlchemyError:
                logger.error("Could not persist worker failure; database/service attention required")
            raise SystemExit(1)
        if args.once:
            return
        if not did_work:
            time.sleep(5)


if __name__ == "__main__":
    main()
