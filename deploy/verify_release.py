"""Verify deployed auth, schema and connector without modifying production thoughts."""

import json
from pathlib import Path
import sqlite3

import httpx


root = Path("/home/r/.local/share/mindvoid")


def read_environment(path):
    return {key: json.loads(value) for key, value in (
        line.split("=", 1) for line in path.read_text().splitlines())}


api = read_environment(root / "api.env")
worker = read_environment(root / "worker.env")
with httpx.Client(base_url="http://127.0.0.1:8000", timeout=10) as client:
    assert client.get("/auth/status").json()["auth_required"]
    assert client.get("/sync/snapshot").status_code == 401
    response = client.post("/auth/login", json={"password": api["MINDVOID_PASSWORD"]})
    response.raise_for_status()
    client.headers["Authorization"] = "Bearer " + response.json()["token"]
    snapshot = client.get("/sync/snapshot")
    snapshot.raise_for_status()
    assert "thought_proposals" in snapshot.json()["capabilities"]
    assert "thought_positions" in snapshot.json()["capabilities"]
    client.get("/processing/proposals").raise_for_status()
with httpx.Client(base_url=worker["TASKBOARD_BASE_URL"], timeout=10) as client:
    response = client.post("/api/users/login", json={
        "username": worker["TASKBOARD_USERNAME"], "password": worker["TASKBOARD_PASSWORD"],
    })
    response.raise_for_status()
    body = response.json()
    assert isinstance(body.get("token"), str) and body["token"]
with sqlite3.connect(f"file:{root / 'data/mindvoid.db'}?mode=ro", uri=True) as db:
    assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
    with sqlite3.connect(f"file:{root / 'backups/legacy-before-0.3.0.db'}?mode=ro", uri=True) as backup:
        historical = {row[0] for row in backup.execute("SELECT id FROM thoughts")}
    assert not any(row[0] in historical for row in db.execute("SELECT thought_id FROM processing_jobs"))
print("Authenticated API healthy; sync capabilities present; no historical backlog processing; approved task-board login verified")
