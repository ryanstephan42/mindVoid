"""Activate an explicitly approved staged release without rolling back live data."""

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

import httpx


os.umask(0o077)
root = Path("/home/r/.local/share/mindvoid")
stage = root / "upgrade-0.4.0"
state = json.loads((stage / "state.json").read_text())
if state["activated"]:
    raise SystemExit("Release is already activated; inspect services instead of replaying activation")
release, backup = Path(state["release"]), Path(state["backup"])
sys.path.insert(0, str(release / "backend"))
from database_backup import inspect_database, verify_restore

config = json.loads((stage / "actions.json").read_text())
token_file = Path(config["github_issue"]["token_file"])
if not token_file.exists() or token_file.stat().st_mode & 0o077:
    raise SystemExit("Private repository-scoped GitHub token is not ready; running services remain unchanged")
with httpx.Client(timeout=15, follow_redirects=False) as client:
    response = client.get("https://api.github.com/repos/ryanstephan42/mindVoid/issues",
                          params={"per_page": 1}, headers={"Authorization": "Bearer " + token_file.read_text().strip()})
    if response.status_code != 200 or not isinstance(response.json(), list):
        raise SystemExit("Selected GitHub issue read access did not verify; running services remain unchanged")
inspect_database(backup / "mindvoid.db")
verify_restore(backup / "mindvoid.db")
for name in ("api.env", "worker.env"):
    old = dict(line.split("=", 1) for line in (root / name).read_text().splitlines() if line)
    new = dict(line.split("=", 1) for line in (stage / name).read_text().splitlines() if line)
    for key in ("DATABASE_URL", "MINDVOID_PASSWORD", "MINDVOID_SECRET"):
        if old[key] != new[key]:
            raise SystemExit("Stable database/auth configuration changed; do not activate")

subprocess.run(["systemctl", "--user", "stop", "mindvoid-worker", "mindvoid-api"], check=True)
with sqlite3.connect((root / "data/mindvoid.db").as_uri() + "?mode=ro", uri=True) as source:
    with sqlite3.connect(backup / "activation-point.db") as destination:
        source.backup(destination)
inspect_database(backup / "activation-point.db")
verify_restore(backup / "activation-point.db")
for name in ("actions.json", "api.env", "worker.env"):
    shutil.copyfile(stage / name, root / name)
    (root / name).chmod(0o600)
units = Path.home() / ".config/systemd/user"
for name in ("mindvoid-api.service", "mindvoid-worker.service", "mindvoid-notices.service",
             "mindvoid-backup.service", "mindvoid-backup.timer"):
    shutil.copyfile(release / "deploy" / name, units / name)
subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
subprocess.run(["systemctl", "--user", "enable", "--now", "mindvoid-api", "mindvoid-worker",
                "mindvoid-notices", "mindvoid-backup.timer"], check=True)
healthy = False
with httpx.Client(timeout=5, follow_redirects=False) as client:
    for _ in range(20):
        try:
            response = client.get("http://127.0.0.1:8000/auth/status")
            healthy = response.status_code == 200 and response.json().get("auth_required") is True
        except (httpx.HTTPError, ValueError):
            healthy = False
        if healthy:
            break
        time.sleep(1)
if not healthy:
    raise SystemExit("New API needs attention; preserve the live database and inspect services before rollback")
subprocess.run(["systemctl", "--user", "start", "mindvoid-backup.service"], check=True)
metadata = json.loads((root / "release-info.json").read_text())
metadata.update(release="0.4.0", upgrade_backup=str(backup), processing_existing_backlog=False)
(root / "release-info.json").write_text(json.dumps(metadata, indent=2) + "\n")
state["activated"] = True
(stage / "state.json").write_text(json.dumps(state, indent=2) + "\n")
print("Activated0.4.0API/processing/notices and30dailybackups;preserved live database and stable authentication.")
