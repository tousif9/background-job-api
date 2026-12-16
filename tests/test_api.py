"""Endpoint tests. The Inngest client is swapped for a recorder, so no Dev Server is needed."""
import pytest
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def sent_events(monkeypatch):
    main.reports.clear()
    events = []

    async def record(event):
        events.append(event)
        return ["test-event-id"]

    monkeypatch.setattr(main.inngest_client, "send", record)
    return events


def test_health():
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_post_answers_202_and_hands_the_work_to_the_worker(sent_events):
    r = client.post("/reports", json={"topic": "cats"})
    assert r.status_code == 202
    body = r.json()
    assert body == {"id": body["id"], "status": "pending"}

    assert len(sent_events) == 1
    assert sent_events[0].name == "report/requested"
    assert sent_events[0].data == {"id": body["id"], "topic": "cats"}
    assert client.get(f"/reports/{body['id']}").json()["status"] == "pending"


@pytest.mark.parametrize("payload", [{}, {"topic": ""}, {"topic": "   "}, None])
def test_missing_topic_is_400_and_sends_no_event(sent_events, payload):
    r = client.post("/reports", json=payload) if payload is not None else client.post("/reports")
    assert r.status_code == 400
    assert sent_events == [] and main.reports == {}


def test_queue_down_is_503_and_leaves_no_stuck_report(monkeypatch):
    async def down(event):
        raise ConnectionError("Dev Server not running")

    monkeypatch.setattr(main.inngest_client, "send", down)
    r = client.post("/reports", json={"topic": "cats"})
    assert r.status_code == 503
    assert main.reports == {}


def test_unknown_report_is_404():
    assert client.get("/reports/nope1234").status_code == 404


def test_list_shows_every_report():
    ids = [client.post("/reports", json={"topic": t}).json()["id"] for t in ("cats", "dogs")]
    assert [r["id"] for r in client.get("/reports").json()] == ids
