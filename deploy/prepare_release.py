"""Prepare an approved separate release without changing the legacy checkout."""

import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess


root = Path("/home/r/.local/share/mindvoid")
release = root / "releases/0.3.0"
legacy = Path("/home/r/workspace/mindVoid/backend/mindvoid.db")
if root.exists():
    raise SystemExit("Release root already exists; inspect it before changing anything")
if any(Path(str(legacy) + suffix).exists() for suffix in ("-wal", "-journal")):
    raise SystemExit("Legacy database has a write sidecar; obtain a consistent SQLite backup first")
os.umask(0o077)
root.mkdir(parents=True, mode=0o700)
release.mkdir(parents=True)
(root / "backups").mkdir()
(root / "data").mkdir()
backup = root / "backups/legacy-before-0.3.0.db"
database = root / "data/mindvoid.db"
before = hashlib.sha256(legacy.read_bytes()).hexdigest()
shutil.copyfile(legacy, backup)
after = hashlib.sha256(legacy.read_bytes()).hexdigest()
if before != after or hashlib.sha256(backup.read_bytes()).hexdigest() != before:
    raise SystemExit("Legacy database changed during backup; stop and inspect before proceeding")
shutil.copyfile(backup, database)
with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as db:
    if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise SystemExit("Copied database integrity check failed")

# The user explicitly approved private reuse of this deployed integration identity.
container = json.loads(subprocess.check_output(["docker", "inspect", "family-bot"]))[0]
connector = dict(item.split("=", 1) for item in container["Config"]["Env"] if "=" in item)
username = connector.get("TASKBOARD_USERNAME")
password = connector.get("TASKBOARD_PASSWORD")
if not username or not password:
    raise SystemExit("Existing approved family-bot connector credentials are unavailable")
generated = {
    "DATABASE_URL": "sqlite:///" + str(database),
    "MINDVOID_PASSWORD": secrets.token_urlsafe(32),
    "MINDVOID_SECRET": secrets.token_urlsafe(48),
    "MINDVOID_PROCESSING_ENABLED": "1",
}
worker = dict(generated, TASKBOARD_BASE_URL="http://127.0.0.1:5123",
              TASKBOARD_USERNAME=username, TASKBOARD_PASSWORD=password)


def write_environment(path, values):
    if any("\n" in value or "\r" in value for value in values.values()):
        raise SystemExit("Credential contains an unsupported newline; do not write an unsafe environment file")
    path.write_text("".join(f"{key}={json.dumps(value, ensure_ascii=False)}\n" for key, value in values.items()))
    path.chmod(0o600)


write_environment(root / "api.env", generated)
write_environment(root / "worker.env", worker)
(root / "release-info.json").write_text(json.dumps({
    "release": "0.3.0", "legacy_database_sha256": before,
    "legacy_original_unchanged": True, "database_backup": str(backup),
    "database": str(database), "processing_existing_backlog": False,
}, indent=2) + "\n")
print("Prepared separate release, verified database backup/copy, and private integration configuration")
