import uuid
import hashlib
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import inspect, text
from sqlalchemy.pool import StaticPool

from sqlalchemy.orm import Session

from main import (
    Base, SyncOperation, SyncReceiptModel, ThoughtModel, canonical_json,
    create_database_engine, ensure_schema, sync_operation, sync_snapshot, sync_thought,
)


def snapshot(client):
    response = client.get("/sync/snapshot")
    assert response.status_code == 200, response.text
    return response.json()


def operation(client, kind="create", **extra):
    return {
        "operation_id": str(uuid.uuid4()),
        "server_id": snapshot(client)["server_id"],
        "kind": kind,
        **extra,
    }


def test_lost_create_response_replays_after_later_web_edit(client):
    payload = operation(client, fields={"content": "Captured offline"})
    first = client.post("/sync/operations", json=payload)
    assert first.status_code == 200
    thought = first.json()["thought"]
    client.put(f"/thoughts/{thought['id']}", json={"content": "Edited on web"})
    replay = client.post("/sync/operations", json=payload)
    assert replay.json() == first.json()
    assert len(client.get("/thoughts/").json()) == 1
    assert snapshot(client)["thoughts"][0]["content"] == "Edited on web"
    payload["fields"]["content"] = "Reusing an immutable operation"
    assert client.post("/sync/operations", json=payload).json()["detail"]["code"] == "operation_id_reused"


def test_native_update_preserves_spatial_metadata_links_and_drawings(client):
    first = client.post("/thoughts/", json={
        "content": "Original", "x_pos": 42, "y_pos": -13, "width": 321,
        "height": 123, "is_group": True, "is_locked": True,
    }).json()
    second = client.post("/thoughts/", json={"content": "Linked"}).json()
    link = client.post("/links/", json={"source_id": first["id"], "target_id": second["id"]}).json()
    drawing = client.post("/drawings/", json={"type": "freehand", "points": "[[1,2],[3,4]]"}).json()
    remote = next(t for t in snapshot(client)["thoughts"] if t["id"] == first["id"])
    payload = operation(client, "update", thought_id=first["id"],
                        base_revision=remote["revision"],
                        fields={"title": "Phone", "content": "Edited", "needs_action": True})
    result = client.post("/sync/operations", json=payload)
    assert result.status_code == 200, result.text
    updated = result.json()["thought"]
    for key in ("x_pos", "y_pos", "width", "height", "is_group", "is_locked", "created_at"):
        assert updated[key] == first[key]
    assert updated["needs_action"]
    current = snapshot(client)
    assert current["links"] == [link]
    assert current["drawings"] == [drawing]
    assert client.post("/sync/operations", json=payload).json() == result.json()


def test_conflicting_update_and_delete_keep_server_data(client):
    client.post("/thoughts/", json={"content": "Original"})
    before = snapshot(client)["thoughts"][0]
    client.put(f"/thoughts/{before['id']}", json={"content": "Web changed", "x_pos": 98})
    for kind in ("update", "delete"):
        payload = operation(client, kind, thought_id=before["id"], base_revision=before["revision"])
        if kind == "update":
            payload["fields"] = {"content": "Phone copy"}
        response = client.post("/sync/operations", json=payload)
        assert response.status_code == 409
        assert response.json()["detail"]["remote"]["content"] == "Web changed"
    assert client.get("/thoughts/").json()[0]["x_pos"] == 98


def test_link_changes_conflict_with_offline_delete(client):
    first = client.post("/thoughts/", json={"content": "First"}).json()
    second = client.post("/thoughts/", json={"content": "Second"}).json()
    before = snapshot(client)["thoughts"][0]
    client.post("/links/", json={"source_id": first["id"], "target_id": second["id"]})
    payload = operation(client, "delete", thought_id=first["id"], base_revision=before["revision"])
    assert client.post("/sync/operations", json=payload).status_code == 409
    assert len(client.get("/links/").json()) == 1


def test_reused_legacy_id_has_distinct_incarnation_and_conflicts(client):
    original = client.post("/thoughts/", json={"content": "Original"}).json()
    before = snapshot(client)["thoughts"][0]
    client.delete(f"/thoughts/{original['id']}")
    replacement = client.post("/thoughts/", json={"content": "Unrelated replacement"}).json()
    assert replacement["id"] == original["id"]
    assert replacement["created_at"] != original["created_at"]
    payload = operation(client, "update", thought_id=original["id"], base_revision=before["revision"],
                        fields={"content": "Offline original copy"})
    response = client.post("/sync/operations", json=payload)
    assert response.status_code == 409
    assert response.json()["detail"]["remote"]["created_at"] == replacement["created_at"]
    assert client.get("/thoughts/").json()[0]["content"] == "Unrelated replacement"


def test_delete_receipt_survives_deletion_and_stale_updates_conflict(client):
    client.post("/thoughts/", json={"content": "Original"})
    before = snapshot(client)["thoughts"][0]
    payload = operation(client, "delete", thought_id=before["id"], base_revision=before["revision"])
    first = client.post("/sync/operations", json=payload)
    assert first.status_code == 200
    assert client.post("/sync/operations", json=payload).json() == {"thought": None}
    stale = operation(client, "update", thought_id=before["id"], base_revision=before["revision"],
                      fields={"content": "Offline edit"})
    response = client.post("/sync/operations", json=stale)
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "conflict", "remote": None}
    assert snapshot(client)["thoughts"] == []


def test_sync_auth_and_wrong_server_identity(auth_client):
    assert auth_client.get("/sync/snapshot").status_code == 401
    assert auth_client.post("/sync/operations", json={}).status_code == 401
    token = auth_client.post("/auth/login", json={"password": "correct horse battery staple"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "operation_id": str(uuid.uuid4()), "server_id": str(uuid.uuid4()),
        "kind": "create", "fields": {"content": "Never sent to wrong server"},
    }
    response = auth_client.post("/sync/operations", json=payload, headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "server_changed"
    assert auth_client.get("/thoughts/", headers=headers).json() == []


def test_capture_whitelist_rejects_destructive_fields(client):
    payload = operation(client, fields={"content": "Captured", "is_locked": False})
    assert client.post("/sync/operations", json=payload).status_code == 422
    payload["fields"] = {"content": "  "}
    assert client.post("/sync/operations", json=payload).status_code == 422
    assert snapshot(client)["thoughts"] == []


def test_additive_schema_keeps_legacy_rows():
    engine = create_database_engine("sqlite:///:memory:", poolclass=StaticPool)
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE thoughts (
                id INTEGER PRIMARY KEY, title VARCHAR(200), content VARCHAR(10000) NOT NULL,
                x_pos FLOAT, y_pos FLOAT, width FLOAT, height FLOAT,
                needs_action BOOLEAN, is_group BOOLEAN, is_locked BOOLEAN, created_at DATETIME
            )
        """))
        connection.execute(text("INSERT INTO thoughts(id, content, x_pos) VALUES (17, 'Keep me', 42)"))
    Base.metadata.create_all(engine)
    ensure_schema(engine)
    ensure_schema(engine)
    assert {"sync_identity", "sync_receipts"}.issubset(inspect(engine).get_table_names())
    with engine.connect() as connection:
        assert connection.execute(text("SELECT id, content, x_pos FROM thoughts")).one() == (17, "Keep me", 42)


def test_concurrent_retries_and_server_reopen_share_one_durable_receipt(tmp_path):
    url = f"sqlite:///{tmp_path / 'sync.db'}"
    engine = create_database_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        identity = sync_snapshot(db)["server_id"]
    payload = SyncOperation(
        operation_id=uuid.uuid4(), server_id=identity, kind="create",
        fields={"content": "Concurrent offline retry"},
    )

    def send(_):
        with Session(engine) as db:
            return sync_operation(payload, db)

    with ThreadPoolExecutor(max_workers=6) as pool:
        replies = list(pool.map(send, range(12)))
    assert all(reply == replies[0] for reply in replies)
    engine.dispose()
    reopened = create_database_engine(url)
    with Session(reopened) as db:
        assert sync_operation(payload, db) == replies[0]
        current = sync_snapshot(db)
        assert current["server_id"] == identity
        assert len(current["thoughts"]) == 1
    reopened.dispose()


def test_spatial_create_move_and_retry_preserve_other_map_data(client):
    payload = operation(client, fields={"content": "Floating", "x_pos": -280.5, "y_pos": 125.25})
    created = client.post("/sync/operations", json=payload)
    assert created.status_code == 200
    original = created.json()["thought"]
    assert (original["x_pos"], original["y_pos"]) == (-280.5, 125.25)
    client.put(f"/thoughts/{original['id']}", json={"width": 345, "height": 123, "is_group": True})
    other = client.post("/thoughts/", json={"content": "Neighbor"}).json()
    link = client.post("/links/", json={"source_id": original["id"], "target_id": other["id"]}).json()
    drawing = client.post("/drawings/", json={"type": "rectangle", "width": 800, "height": 400}).json()
    before = next(t for t in snapshot(client)["thoughts"] if t["id"] == original["id"])
    move = operation(client, "update", thought_id=original["id"], base_revision=before["revision"],
                     fields={"content": "Floating", "x_pos": 710.5, "y_pos": -45.25})
    response = client.post("/sync/operations", json=move)
    assert response.status_code == 200, response.text
    current = response.json()["thought"]
    assert (current["x_pos"], current["y_pos"]) == (710.5, -45.25)
    for key in ("width", "height", "is_group", "is_locked", "created_at"):
        assert current[key] == before[key]
    assert client.post("/sync/operations", json=move).json() == response.json()
    assert snapshot(client)["links"] == [link]
    assert snapshot(client)["drawings"] == [drawing]


def test_offline_move_conflicts_with_web_move_and_locked_thought_cannot_move(client):
    created = client.post("/thoughts/", json={"content": "Original", "x_pos": 10, "y_pos": 20}).json()
    before = snapshot(client)["thoughts"][0]
    move = operation(client, "update", thought_id=created["id"], base_revision=before["revision"],
                     fields={"content": "Original", "x_pos": 100, "y_pos": 200})
    client.put(f"/thoughts/{created['id']}", json={"x_pos": 30, "y_pos": 40, "is_locked": True})
    response = client.post("/sync/operations", json=move)
    assert response.status_code == 409
    remote = response.json()["detail"]["remote"]
    assert (remote["x_pos"], remote["y_pos"]) == (30, 40)
    move["base_revision"] = remote["revision"]
    assert client.post("/sync/operations", json=move).status_code == 423
    assert client.get("/thoughts/").json()[0]["content"] == "Original"
    text_only = operation(client, "update", thought_id=created["id"], base_revision=remote["revision"],
                          fields={"content": "Text can still change"})
    assert client.post("/sync/operations", json=text_only).status_code == 200
    assert client.get("/thoughts/").json()[0]["x_pos"] == 30


def test_spatial_coordinates_must_be_a_finite_pair(client):
    for fields in ({"content": "Invalid", "x_pos": 1}, {"content": "Invalid", "y_pos": 1},
                   {"content": "Invalid", "x_pos": "Infinity", "y_pos": 0}):
        assert client.post("/sync/operations", json=operation(client, fields=fields)).status_code == 422
    assert snapshot(client)["thoughts"] == []


def test_old_client_receipt_still_replays_after_spatial_capability_upgrade():
    engine = create_database_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        identity = sync_snapshot(db)["server_id"]
        payload = SyncOperation(operation_id=uuid.uuid4(), server_id=identity, kind="create",
                                fields={"content": "Accepted before upgrade"})
        legacy = payload.model_dump(mode="json", exclude={"approval_policy_revision"})
        legacy["fields"] = {"content": "Accepted before upgrade", "title": None, "needs_action": False}
        thought = ThoughtModel(content="Accepted before upgrade")
        db.add(thought)
        db.flush()
        receipt = {"thought": sync_thought(thought, db)}
        db.add(SyncReceiptModel(operation_id=str(payload.operation_id),
                               request_hash=hashlib.sha256(canonical_json(legacy).encode()).hexdigest(),
                               response=canonical_json(receipt)))
        db.commit()
        assert sync_operation(payload, db) == receipt
        assert len(sync_snapshot(db)["thoughts"]) == 1
    engine.dispose()
