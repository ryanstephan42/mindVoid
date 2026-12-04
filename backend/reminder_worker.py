"""Durable Matrix notices using a fixed transaction and persisted client session."""

import argparse
from datetime import timedelta
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import time

from sqlalchemy.exc import SQLAlchemyError

from action_integrations import ActionRouter, ApprovalChanged, DeliveryUncertain, IntegrationUnavailable
from action_proposals import configuration
from main import (ScheduledNoticeModel, ProcessingJobModel, begin_sync,
                  current_processing_thought, utc_now, processing_enabled, SessionLocal, report_worker_health,
                  automatic_configuration_current)
from main import processing_job


class NoticeProcessor:
    def __init__(self, sessions, integrations):
        self.sessions, self.integrations = sessions, integrations

    def run_once(self):
        if not processing_enabled():
            return False
        timestamp = utc_now().replace(tzinfo=None)
        with self.sessions() as db:
            begin_sync(db)
            notice = db.query(ScheduledNoticeModel).filter(
                ScheduledNoticeModel.status.in_(["queued", "retrying", "sending"]),
                ScheduledNoticeModel.due_at <= timestamp,
                ScheduledNoticeModel.available_at <= timestamp,
            ).order_by(ScheduledNoticeModel.due_at).first()
            if notice is None:
                db.commit()
                return False
            job = processing_job(db, notice.id)
            if job is None or current_processing_thought(job, db) is None:
                notice.status = "uncertain" if notice.session_hash else "stale"
                notice.error = "Thought changed; no additional notification will be sent"
                db.commit()
                return True
            proposal = json.loads(notice.proposal)
            if not automatic_configuration_current(job, db):
                notice.status = "uncertain" if notice.session_hash else "failed"
                notice.error = "Approved destinations changed; no notice sent. Edit the thought for a new proposal."
                db.commit()
                return True
            try:
                token = self.integrations.prepare(proposal)
            except (IntegrationUnavailable, ApprovalChanged, OSError):
                notice.attempts += 1
                notice.status = (("uncertain" if notice.session_hash else "failed")
                                 if notice.attempts >= 5 else ("retrying" if notice.session_hash else "queued"))
                notice.available_at = timestamp + timedelta(seconds=min(300, 30 * notice.attempts))
                notice.error = "Reminder authentication/destination needs attention"
                db.commit()
                return True
            session_hash = hashlib.sha256(token.encode()).hexdigest()
            if notice.session_hash is not None and notice.session_hash != session_hash:
                notice.status, notice.error = "uncertain", "Matrix session changed; verify the previous transaction before recovery"
                db.commit()
                return True
            notice.status, notice.session_hash = "sending", session_hash
            notice.attempts += 1
            notice_id = notice.id
            db.commit()
        with self.sessions() as db:
            begin_sync(db)
            notice = db.get(ScheduledNoticeModel, notice_id)
            job = processing_job(db, notice_id)
            if notice is None or notice.status != "sending":
                db.commit()
                return True
            if job is None or current_processing_thought(job, db) is None:
                notice.status, notice.error = "uncertain", "Thought changed during notification preparation"
            elif not automatic_configuration_current(job, db):
                notice.status, notice.error = "uncertain", "Approved destinations changed during notification preparation"
            else:
                try:
                    notice.external_id = self.integrations.send_notice(proposal, token, notice_id)
                    notice.status, notice.error = "done", None
                except DeliveryUncertain:
                    notice.status = "uncertain" if notice.attempts >= 5 else "retrying"
                    notice.available_at = timestamp + timedelta(seconds=min(300, 30 * notice.attempts))
                    notice.error = "Delivery pending verification; retries reuse the same Matrix transaction/session"
            db.commit()
        return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    config = configuration()
    if "reminder" not in config:
        raise SystemExit("Scheduled notices are not configured")
    lock = Path(os.getenv("MINDVOID_NOTICE_LOCK", ".mindvoid-notices.lock")).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Another scheduled notice worker owns this runtime")
    processor = NoticeProcessor(SessionLocal, ActionRouter(config))
    while True:
        try:
            with SessionLocal() as db:
                begin_sync(db)
                report_worker_health(db, 2, "running")
                db.commit()
            did_work = processor.run_once()
        except (OSError, SQLAlchemyError, ValueError, RuntimeError, KeyError, TypeError) as error:
            logging.error("Scheduled notice worker failed (%s); details withheld", type(error).__name__)
            try:
                with SessionLocal() as db:
                    begin_sync(db)
                    report_worker_health(db, 2, "failed", "Scheduled notices need server attention")
                    db.commit()
            except SQLAlchemyError:
                logging.error("Could not persist notice failure; database needs attention")
            raise SystemExit(1) from None
        if args.once:
            return
        if not did_work:
            time.sleep(5)


if __name__ == "__main__":
    main()
