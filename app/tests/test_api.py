import json

import pytest
from fastapi.testclient import TestClient

from triage import api


class FakeDynamo:
    def __init__(self):
        self.items = {}

    def put_item(self, TableName, Item):
        self.items[Item["request_id"]["S"]] = Item

    def get_item(self, TableName, Key, **_):
        item = self.items.get(Key["request_id"]["S"])
        return {"Item": item} if item else {}


class FakeSqs:
    def __init__(self):
        self.sent = []

    def send_message(self, QueueUrl, MessageBody):
        self.sent.append(json.loads(MessageBody))


@pytest.fixture
def client(monkeypatch):
    dynamo, sqs = FakeDynamo(), FakeSqs()
    monkeypatch.setattr(api, "dynamodb", dynamo)
    monkeypatch.setattr(api, "sqs", sqs)
    return TestClient(api.app), dynamo, sqs


def test_health(client):
    c, _, _ = client
    assert c.get("/health").json() == {"status": "ok"}


def test_post_queues_message_and_stores_no_text(client):
    c, dynamo, sqs = client
    resp = c.post("/messages", json={"guest_name": "Ada", "room": "214", "message": "What time is breakfast?"})
    assert resp.status_code == 202
    request_id = resp.json()["request_id"]
    assert sqs.sent[0]["message"] == "What time is breakfast?"
    assert "message" not in dynamo.items[request_id]  # guest text is not stored at rest


def test_rejects_empty_and_too_long(client):
    c, _, _ = client
    assert c.post("/messages", json={"message": "   "}).status_code == 400
    assert c.post("/messages", json={"message": "x" * 1001}).status_code == 422


def test_status_flow(client):
    c, _, _ = client
    request_id = c.post("/messages", json={"message": "Hi"}).json()["request_id"]
    assert c.get(f"/messages/{request_id}").json()["status"] == "queued"
    assert c.get("/messages/not-a-uuid").status_code == 400
    assert c.get("/messages/00000000-0000-0000-0000-000000000000").status_code == 404


def test_docs_are_not_exposed(client):
    c, _, _ = client
    assert c.get("/docs").status_code == 404
