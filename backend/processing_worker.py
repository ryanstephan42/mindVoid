"""Server worker: classify new thoughts, then dispatch explicitly approved tasks."""

import argparse
import hashlib
import json
import logging
import os
import time
import uuid
from datetime import timedelta
from pathlib import Path

import httpx
from copilot_classifier import ClassificationError, classify_thought, validate_proposal
from main import (
    ProcessingJobModel, SessionLocal, begin_sync, canonical_json,
    current_processing_thought, family_task_payload, processing_enabled, utc_now,
)

logger = logging.getLogger(__name__)


def now():
    return utc_now().replace(tzinfo=None)


class IntegrationUnavailable(RuntimeError):
    pass


class DeliveryUncertain(RuntimeError):
    pass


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
    def __init__(self, sessions=SessionLocal, classifier=classify_thought, taskboard=None):
        self.sessions = sessions
        self.classifier = classifier
        self.taskboard = taskboard

    def claim(self):
        with self.sessions() as db:
            begin_sync(db)
            timestamp = now()
            # An interrupted POST cannot safely be replayed. Keep the audit row.
            db.query(ProcessingJobModel).filter(
                ProcessingJobModel.status == "sending",
                ProcessingJobModel.lease_until < timestamp,
            ).update({
                "status": "uncertain", "error": "Worker interrupted during task delivery; verify task board",
                "lease_token": None,
            })
            db.query(ProcessingJobModel).filter(
                ProcessingJobModel.status.in_(["classifying", "preparing"]),
                ProcessingJobModel.lease_until < timestamp,
            ).update({"status": "queued", "lease_token": None, "lease_until": None})
            # Preparation may be retried without repeating approval/classification.
            db.query(ProcessingJobModel).filter(
                ProcessingJobModel.status == "queued",
                ProcessingJobModel.approved_at.is_not(None),
            ).update({"status": "approved"})
            job = db.query(ProcessingJobModel).filter(
                ProcessingJobModel.status.in_(["queued", "approved"]),
                ProcessingJobModel.available_at <= timestamp,
            ).order_by(ProcessingJobModel.created_at).first()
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
            result = (job.id, token, work, thought.title or "", thought.content)
            db.commit()
            return result

    def retry(self, job_id, token, message, *, dispatch=False):
        with self.sessions() as db:
            begin_sync(db)
            job = db.get(ProcessingJobModel, job_id)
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
        job_id, token, kind, title, content = work
        if kind == "classify":
            try:
                proposal = validate_proposal(self.classifier(title, content))
            except ClassificationError as error:
                self.retry(job_id, token, str(error))
                return True
            with self.sessions() as db:
                begin_sync(db)
                job = db.get(ProcessingJobModel, job_id)
                if job is not None and job.lease_token == token and job.status == "classifying":
                    if current_processing_thought(job, db) is None:
                        job.status = "stale"
                    else:
                        job.proposal = canonical_json(proposal)
                        job.proposal_hash = hashlib.sha256(job.proposal.encode()).hexdigest()
                        job.status = "none" if proposal["kind"] == "none" else "proposed"
                        job.attempts = 0
                        job.error = None
                    job.lease_token = None
                    job.lease_until = None
                db.commit()
            return True
        try:
            if self.taskboard is None:
                raise IntegrationUnavailable("Family task integration has not been configured")
            credential = self.taskboard.prepare()
        except (IntegrationUnavailable, OSError) as error:
            self.retry(job_id, token, str(error), dispatch=True)
            return True
        # Persist sending before the external call. Recovery never replays this row.
        with self.sessions() as db:
            begin_sync(db)
            job = db.get(ProcessingJobModel, job_id)
            if job is None or job.lease_token != token or job.status != "preparing":
                db.commit()
                return True
            if current_processing_thought(job, db) is None:
                job.status = "stale"
                db.commit()
                return True
            job.status = "sending"
            db.commit()
        with self.sessions() as db:
            begin_sync(db)
            job = db.get(ProcessingJobModel, job_id)
            if job is None or job.lease_token != token or job.status != "sending":
                db.commit()
                return True
            if current_processing_thought(job, db) is None:
                job.status = "stale"
            else:
                # Hold the SQLite write lock during dispatch so edits/deletes cannot
                # cross the final revision check and the approved external write.
                try:
                    job.external_id = self.taskboard.send(family_task_payload(json.loads(job.proposal)), credential)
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
    processor = Processor(taskboard=taskboard)
    while True:
        try:
            did_work = processor.run_once()
        except Exception as error:
            # Do not log exception payloads which may contain private thought text.
            logger.error("Worker failed (%s); inspect database/service configuration (details withheld)",
                         type(error).__name__)
            raise SystemExit(1)
        if args.once:
            return
        if not did_work:
            time.sleep(5)


if __name__ == "__main__":
    main()
