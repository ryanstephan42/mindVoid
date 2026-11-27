"""Private, SQLite-consistent daily snapshots and isolated restore verification."""

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
from zoneinfo import ZoneInfo


class BackupError(RuntimeError):
    pass


def private_directory(path):
    path = Path(path).absolute()
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise BackupError("Backup directory must be owner-only, not a symbolic link")
    return path


def inspect_database(path):
    with sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise BackupError("Database integrity check failed")
        tables = sorted(row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
        if not {"thoughts", "sync_identity", "sync_receipts", "processing_jobs"} <= set(tables):
            raise BackupError("Snapshot is missing MindVoid identity, receipts or action audit")
        return {name: db.execute('SELECT COUNT(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0]
                for name in tables}


def verify_restore(path):
    with tempfile.TemporaryDirectory(prefix="mindvoid-restore-check-") as directory:
        restored = Path(directory) / "restored.sqlite3"
        with sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True) as source:
            with sqlite3.connect(restored) as target:
                source.backup(target)
        if inspect_database(restored) != inspect_database(path):
            raise BackupError("Isolated restore did not preserve all tables and row counts")


def write_status(directory, value):
    target = directory / "status.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, prefix=".status-", delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(value, output)
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def backup_health(path):
    if not path:
        return {"status": "missing", "recent": False, "error": "Daily backups are not configured"}
    try:
        file = Path(path)
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise BackupError("Backup status file is not private")
        value = json.loads(file.read_text())
        if not isinstance(value, dict) or value.get("status") not in ("ready", "failed"):
            raise BackupError("Backup status shape is invalid")
        success = value.get("last_success_at")
        recent = success is not None and datetime.fromisoformat(success) >= datetime.now(timezone.utc) - timedelta(hours=36)
        return {"status": value["status"] if recent else "overdue", "recent": recent,
                "error": None if recent and value["status"] == "ready" else "Daily backup needs server attention"}
    except (OSError, ValueError, TypeError, KeyError, BackupError):
        return {"status": "failed", "recent": False, "error": "Daily backup status could not be verified"}


def backup_database(database, directory, *, keep=30, at=None, zone="America/New_York"):
    if keep < 1:
        raise BackupError("Backup retention must be positive")
    directory = private_directory(directory)
    timestamp = at or datetime.now(timezone.utc)
    name = "mindvoid-" + timestamp.astimezone(ZoneInfo(zone)).strftime("%Y-%m-%d") + ".sqlite3"
    target = directory / name
    if target.is_symlink():
        raise BackupError("Refusing to replace a symbolic-link backup")
    descriptor = os.open(directory / ".backup.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".snapshot-", delete=False) as output:
            temporary = Path(output.name)
        try:
            deadline = time.monotonic() + 90

            def progress(*_):
                if time.monotonic() > deadline:
                    raise BackupError("Database remained busy; backup will not wait indefinitely")

            with sqlite3.connect(Path(database).absolute().as_uri() + "?mode=ro", uri=True) as source:
                with sqlite3.connect(temporary) as copy:
                    source.backup(copy, pages=128, progress=progress)
            inspect_database(temporary)
            verify_restore(temporary)
            with temporary.open("rb") as snapshot:
                os.fsync(snapshot.fileno())
            os.replace(temporary, target)
            candidates = []
            for candidate in directory.iterdir():
                if not re.fullmatch(r"mindvoid-\d{4}-\d{2}-\d{2}\.sqlite3", candidate.name):
                    continue
                datetime.strptime(candidate.name, "mindvoid-%Y-%m-%d.sqlite3")
                info = candidate.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise BackupError("Refusing to prune an unsafe backup file")
                candidates.append(candidate)
            for candidate in sorted(candidates, reverse=True)[keep:]:
                candidate.unlink()
            write_status(directory, {"status": "ready", "last_success_at": timestamp.isoformat(), "error": None})
            return target
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--directory", required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.verify:
            inspect_database(args.database)
            verify_restore(args.database)
        else:
            backup_database(args.database, args.directory)
    except (BackupError, sqlite3.Error, OSError, ValueError) as error:
        message = f"Backup/restore check failed ({type(error).__name__}); server attention required"
        if not args.verify:
            directory = private_directory(args.directory)
            previous = directory / "status.json"
            state = json.loads(previous.read_text()) if previous.exists() else {}
            write_status(directory, dict(state, status="failed", error=message))
        raise SystemExit(message) from None
    print("Verified isolated restore" if args.verify else "Saved consistent private daily backup and verified restore")


if __name__ == "__main__":
    main()
