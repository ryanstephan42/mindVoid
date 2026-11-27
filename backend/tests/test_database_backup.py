from datetime import datetime, timedelta, timezone
import sqlite3

import pytest
from database_backup import backup_database, inspect_database, verify_restore, BackupError


def test_live_wal_snapshot_preserves_identity_receipts_and_audit_and_prunes_only_daily_files(tmp_path):
    database = tmp_path / "live.db"
    directory = tmp_path / "backups"
    with sqlite3.connect(database) as db:
        db.execute("PRAGMA journal_mode=WAL")
        for table in ("thoughts", "sync_identity", "sync_receipts", "processing_jobs"):
            db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, value TEXT)")
            db.execute(f"INSERT INTO {table} VALUES (1, 'synthetic')")
        db.commit()
        at = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
        first = backup_database(database, directory, keep=2, at=at)
        unrelated = directory / "manual-before-upgrade.db"
        unrelated.write_text("Do not prune this")
        second = backup_database(database, directory, keep=2, at=at + timedelta(days=1))
        last = backup_database(database, directory, keep=2, at=at + timedelta(days=2))
        assert not first.exists() and second.exists() and last.exists() and unrelated.exists()
        assert all(count == 1 for count in inspect_database(last).values())
        verify_restore(last)
        assert last.stat().st_mode & 0o077 == 0
        db.execute("INSERT INTO thoughts VALUES (2, 'after snapshot')")
        db.commit()
        assert inspect_database(last)["thoughts"] == 1


def test_backup_refuses_symlink_destination_without_touching_target(tmp_path):
    target = tmp_path / "keep"
    target.mkdir()
    link = tmp_path / "backups"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(BackupError):
        backup_database(tmp_path / "missing.db", link)
    assert list(target.iterdir()) == []
