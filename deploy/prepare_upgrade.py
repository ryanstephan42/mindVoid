"""Stage the explicitly approved 0.4.0 upgrade; never activate running services."""

from datetime import datetime, timezone
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from urllib.parse import quote

import httpx


os.umask(0o077)
root = Path("/home/r/.local/share/mindvoid")
release = root / "releases/0.4.0"
stage = root / "upgrade-0.4.0"
parser = argparse.ArgumentParser()
parser.add_argument("--resume", action="store_true")
args = parser.parse_args()
if stage.exists():
    if not args.resume or (stage / "state.json").exists():
        raise SystemExit("Inspect existing staging; --resume is only for an unfinished connector setup")
    candidates = list((root / "backups").glob("before-0.4.0-*"))
    if len(candidates) != 1 or json.loads((root / "release-info.json").read_text())["release"] != "0.3.0":
        raise SystemExit("Original backup or running release is ambiguous; do not recreate sessions/backups")
    backup = candidates[0]
else:
    stage.mkdir(mode=0o700)
    backup = root / "backups" / ("before-0.4.0-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    backup.mkdir(mode=0o700)
    for name in ("api.env", "worker.env", "release-info.json"):
        shutil.copyfile(root / name, backup / name)
        (backup / name).chmod(0o600)
    units = Path.home() / ".config/systemd/user"
    for name in ("mindvoid-api.service", "mindvoid-worker.service"):
        shutil.copyfile(units / name, backup / name)
        (backup / name).chmod(0o600)
    with sqlite3.connect((root / "data/mindvoid.db").as_uri() + "?mode=ro", uri=True) as source:
        with sqlite3.connect(backup / "mindvoid.db") as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise SystemExit("Pre-upgrade database backup integrity failed")

container = json.loads(subprocess.check_output(["docker", "inspect", "family-bot"]))[0]
env = dict(value.split("=", 1) for value in container["Config"]["Env"] if "=" in value)
accounts = json.loads(env["NEXTCLOUD_CALENDAR_USERS"])
if not isinstance(accounts, dict) or len(accounts) != 3:
    raise SystemExit("Calendar account set differs from the three explicitly approved accounts")
room_map = json.loads(env["ROOM_MAP"])
rooms = ([room_map["inbox"]] if isinstance(room_map.get("inbox"), str)
         else [room for room, category in room_map.items() if category == "inbox"])
if len(rooms) != 1 or not rooms[0].startswith("!"):
    raise SystemExit("The selected existing Matrix inbox could not be identified")

try:
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        calendar = env["NEXTCLOUD_CALENDAR_NAME"]
        for account, password in accounts.items():
            url = ("http://127.0.0.1:8090/remote.php/dav/calendars/" + quote(account, safe="")
                   + "/" + quote(calendar, safe="") + "/")
            response = client.request("PROPFIND", url, auth=(account, password), headers={"Depth": "0"})
            response.raise_for_status()
        response = client.get("http://127.0.0.1:3000/api/categories")
        response.raise_for_status()
        values = response.json()
        categories = [value if isinstance(value, str) else value["name"] for value in values]
        if not categories or any(not isinstance(value, str) for value in categories):
            raise SystemExit("Selected BudgetApp categories have an unsupported shape")
        token_file = root / "matrix-token"
        if not token_file.exists():
            response = client.post("http://127.0.0.1:8081/_matrix/client/v3/login", json={
                "type": "m.login.password", "identifier": {"type": "m.id.user", "user": env["MATRIX_USER_ID"]},
                "password": env["MATRIX_PASSWORD"], "device_id": "MINDVOID_GLADOS_040",
                "initial_device_display_name": "MindVoid scheduled reminders",
            })
            response.raise_for_status()
            token = response.json().get("access_token")
            if not isinstance(token, str) or not token:
                raise SystemExit("Matrix did not identify a persistent session")
            token_file.write_text(token + "\n")
            token_file.chmod(0o600)
        token = token_file.read_text().strip()
        response = client.get("http://127.0.0.1:8081/_matrix/client/v3/account/whoami",
                              headers={"Authorization": "Bearer " + token})
        response.raise_for_status()
        if response.json().get("user_id") != env["MATRIX_USER_ID"]:
            raise SystemExit("Matrix session is not the selected existing bot identity")
        response = client.get("http://127.0.0.1:8081/_matrix/client/v3/joined_rooms",
                              headers={"Authorization": "Bearer " + token})
        response.raise_for_status()
        if rooms[0] not in response.json().get("joined_rooms", []):
            raise SystemExit("Selected bot is not joined to the approved existing inbox")
except (httpx.HTTPError, ValueError, KeyError, TypeError):
    raise SystemExit("Selected connector verification failed; credentials and response details withheld") from None

config = {
    "timezone": "America/New_York",
    "family_task": {"url": "http://127.0.0.1:5123", "username": env["TASKBOARD_USERNAME"],
                    "password": env["TASKBOARD_PASSWORD"]},
    "calendar_event": {"url": "http://127.0.0.1:8090", "calendar": calendar, "accounts": accounts},
    "budget_entry": {"url": "http://127.0.0.1:3000", "categories": categories},
    "github_issue": {"repositories": ["ryanstephan42/mindVoid"], "token_file": str(root / "github-token")},
    "reminder": {"url": "http://127.0.0.1:8081", "user_id": env["MATRIX_USER_ID"],
                 "room_id": rooms[0], "token_file": str(token_file)},
}
(stage / "actions.json").write_text(json.dumps(config))
(stage / "actions.json").chmod(0o600)
for name in ("api.env", "worker.env"):
    values = dict(line.split("=", 1) for line in (root / name).read_text().splitlines() if line)
    for key, value in {
        "MINDVOID_ACTION_CONFIG_FILE": str(root / "actions.json"),
        "MINDVOID_BACKUP_STATUS_FILE": str(root / "backups/daily/status.json"),
        "MINDVOID_SEPARATE_NOTICES": "1", "MINDVOID_WORKER_LOCK": str(root / ".worker.lock"),
        "MINDVOID_NOTICE_LOCK": str(root / ".notices.lock"),
    }.items():
        values[key] = json.dumps(value)
    (stage / name).write_text("".join(f"{key}={value}\n" for key, value in values.items()))
    (stage / name).chmod(0o600)
(stage / "state.json").write_text(json.dumps({"backup": str(backup), "release": str(release),
                                           "activated": False}, indent=2) + "\n")
print("Backed up database/config/services; verified three calendars, budget API and distinct Matrix session.")
print("Staged private configuration only. Running0.3.0services are unchanged; GitHub token still gates activation.")
