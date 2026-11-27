import uuid
from datetime import timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from main import ProcessingJobModel, get_db
from processing_worker import DeliveryUncertain, IntegrationUnavailable, Processor, TaskBoard, now
import httpx


TASK = {"kind": "family_task", "title": "Renew library books",
        "description": "Renew before the due date", "due_at": "2026-12-01T10:00:00Z",
        "reason": "An explicit family reminder"}


class Board:
    def __init__(self, uncertain=False):
        self.calls = []
        self.uncertain = uncertain

    def prepare(self):
        return "synthetic-test-token"

    def send(self, payload, _token):
        self.calls.append(payload)
        if self.uncertain:
            raise DeliveryUncertain("Lost response; verify task board")
        return "synthetic-task-id"


@pytest.fixture
def flow(auth_client, monkeypatch):
    monkeypatch.setenv("MINDVOID_PROCESSING_ENABLED", "1")
    token = auth_client.post("/auth/login", json={"password": "correct horse battery staple"}).json()["token"]
    auth_client.headers["Authorization"] = "Bearer " + token
    dependency = auth_client.app.dependency_overrides[get_db]()
    db = next(dependency)
    sessions = sessionmaker(bind=db.bind, autoflush=False)
    dependency.close()
    board = Board()
    processor = Processor(sessions=sessions, classifier=lambda *_: dict(TASK), taskboard=board)
    return auth_client, sessions, board, processor


def create(client):
    response = client.post("/thoughts/", json={"content": "Renew library books on December 1"})
    assert response.status_code == 200
    return response.json()


def proposals(client):
    return client.get("/processing/proposals").json()["proposals"]


def decision(proposal):
    return {key: proposal[key] for key in ("source_revision", "proposal_hash")}


def test_real_api_round_trip_requires_exact_approval_before_dispatch(flow):
    client, sessions, board, processor = flow
    thought = create(client)
    assert processor.run_once()
    proposal = proposals(client)[0]
    assert proposal["status"] == "proposed"
    assert proposal["thought_id"] == thought["id"]
    assert not processor.run_once() and board.calls == []
    assert client.post(f"/processing/proposals/{proposal['id']}/approve",
                       json=dict(decision(proposal), proposal_hash="0" * 64)).status_code == 409
    path = f"/processing/proposals/{proposal['id']}/approve"
    assert client.post(path, json=decision(proposal)).json()["status"] == "approved"
    assert client.post(path, json=decision(proposal)).status_code == 200
    assert processor.run_once()
    assert len(board.calls) == 1
    assert board.calls[0] == proposal["task"]
    assert not processor.run_once()
    assert client.post(path, json=decision(proposal)).json()["status"] == "done"
    with sessions() as db:
        assert db.query(ProcessingJobModel).one().external_id == "synthetic-task-id"


def test_sync_receipt_retry_enqueues_only_once(flow):
    client, sessions, _, processor = flow
    server_id = client.get("/sync/snapshot").json()["server_id"]
    payload = {"server_id": server_id, "operation_id": str(uuid.uuid4()), "kind": "create",
               "fields": {"content": "Renew library books", "x_pos": 21, "y_pos": 34}}
    first = client.post("/sync/operations", json=payload)
    assert first.status_code == 200
    assert client.post("/sync/operations", json=payload).json() == first.json()
    with sessions() as db:
        assert db.query(ProcessingJobModel).count() == 1
    assert processor.run_once()
    assert proposals(client)[0]["status"] == "proposed"


@pytest.mark.parametrize("change", ["edit", "delete"])
def test_edit_or_delete_invalidates_approved_action_before_send(flow, change):
    client, _, board, processor = flow
    thought = create(client)
    processor.run_once()
    proposal = proposals(client)[0]
    path = f"/processing/proposals/{proposal['id']}/approve"
    assert client.post(path, json=decision(proposal)).status_code == 200
    if change == "edit":
        assert client.put(f"/thoughts/{thought['id']}", json={"content": "No renewal needed"}).status_code == 200
    else:
        assert client.delete(f"/thoughts/{thought['id']}").status_code == 200
    assert client.post(path, json=decision(proposal)).status_code == 409
    processor.run_once()
    assert board.calls == []


def test_classifier_completion_cannot_publish_stale_thought(flow):
    client, sessions, board, _ = flow
    thought = create(client)

    def classify(*_):
        client.put(f"/thoughts/{thought['id']}", json={"content": "Changed during classification"})
        return dict(TASK)

    processor = Processor(sessions=sessions, classifier=classify, taskboard=board)
    processor.run_once()
    assert all(proposal["status"] != "proposed" for proposal in proposals(client))
    assert board.calls == []


def test_spatial_move_preserves_proposal_but_content_edit_invalidates_it(flow):
    client, _, _, processor = flow
    thought = create(client)
    processor.run_once()
    proposal = proposals(client)[0]
    assert client.put(f"/thoughts/{thought['id']}", json={"x_pos": 123, "y_pos": 45}).status_code == 200
    assert proposals(client)[0]["source_revision"] == proposal["source_revision"]
    assert client.put(f"/thoughts/{thought['id']}", json={"title": "Different purpose"}).status_code == 200
    assert all(item["id"] != proposal["id"] for item in proposals(client))


def test_non_actionable_and_existing_backlog_never_create_tasks(flow, monkeypatch):
    client, sessions, board, _ = flow
    monkeypatch.setenv("MINDVOID_PROCESSING_ENABLED", "0")
    old = create(client)
    monkeypatch.setenv("MINDVOID_PROCESSING_ENABLED", "1")
    client.put(f"/thoughts/{old['id']}", json={"content": "Old thought edited"})
    assert proposals(client) == []
    create(client)
    processor = Processor(sessions=sessions, taskboard=board, classifier=lambda *_: {
        "kind": "none", "title": "", "description": "", "due_at": None, "reason": "A reflection",
    })
    assert processor.run_once()
    assert proposals(client) == []
    assert board.calls == []


def test_ambiguous_task_response_or_restart_never_replays_post(flow):
    client, sessions, _, processor = flow
    board = Board(uncertain=True)
    processor.taskboard = board
    create(client)
    processor.run_once()
    proposal = proposals(client)[0]
    path = f"/processing/proposals/{proposal['id']}/approve"
    client.post(path, json=decision(proposal))
    assert processor.run_once()
    assert proposals(client)[0]["status"] == "uncertain"
    assert client.post(path, json=decision(proposal)).json()["status"] == "uncertain"
    assert not processor.run_once()
    assert len(board.calls) == 1
    with sessions() as db:
        job = db.get(ProcessingJobModel, proposal["id"])
        job.status = "sending"
        job.lease_until = now() - timedelta(seconds=1)
        db.commit()
    assert not Processor(sessions=sessions, taskboard=board).run_once()
    assert len(board.calls) == 1
    assert proposals(client)[0]["status"] == "uncertain"


def test_dismissed_or_unauthenticated_proposal_cannot_dispatch(flow):
    client, _, board, processor = flow
    create(client)
    processor.run_once()
    proposal = proposals(client)[0]
    path = f"/processing/proposals/{proposal['id']}/approve"
    header = client.headers.pop("Authorization")
    assert client.post(path, json=decision(proposal)).status_code == 401
    client.headers["Authorization"] = header
    assert client.post(f"/processing/proposals/{proposal['id']}/dismiss",
                       json=decision(proposal)).status_code == 200
    assert client.post(path, json=decision(proposal)).status_code == 409
    assert not processor.run_once()
    assert board.calls == []


@pytest.mark.parametrize("body", [[], {"token": None}, {"id": None}])
def test_malformed_taskboard_responses_are_explicit_and_never_retry_post(monkeypatch, body):
    requests = []
    client_type = httpx.Client

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client_type(
        transport=httpx.MockTransport(respond), **kwargs))
    board = TaskBoard("http://127.0.0.1:5123", username="synthetic", password="test")
    with pytest.raises(IntegrationUnavailable):
        board.prepare()
    with pytest.raises(DeliveryUncertain):
        board.send({"title": "Synthetic task"}, "test-token")
    assert len(requests) == 2
