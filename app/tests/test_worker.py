import pytest
from botocore.exceptions import ClientError

from triage import ai, worker


class FakeDynamo:
    def __init__(self, status="queued"):
        self.status = status
        self.tickets = {}
        self.updates = []

    def get_item(self, **_):
        return {"Item": {"status": {"S": self.status}}}

    def put_item(self, TableName, Item, ConditionExpression=None):
        key = Item["ticket_id"]["S"]
        if key in self.tickets:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.tickets[key] = Item

    def update_item(self, **kwargs):
        self.updates.append(kwargs)


class FakeSns:
    def __init__(self):
        self.published = []

    def publish(self, **kwargs):
        self.published.append(kwargs)


MSG = {"request_id": "1a2b3c4d-0000-0000-0000-000000000000", "received_at": 0,
       "guest_name": "Ada Obi", "room": "214", "message": "I was charged twice"}


@pytest.fixture
def fakes(monkeypatch):
    dynamo, sns = FakeDynamo(), FakeSns()
    monkeypatch.setattr(worker, "dynamodb", dynamo)
    monkeypatch.setattr(worker, "sns", sns)
    monkeypatch.setattr(worker.common, "STAFF_TOPIC_ARN", "arn:aws:sns:us-east-1:123:staff")
    return dynamo, sns


def test_refund_goes_to_staff(monkeypatch, fakes):
    dynamo, sns = fakes
    monkeypatch.setattr(ai, "classify", lambda _t: {"intent": "refund", "confidence": 0.9,
                                                    "booking_ref": "", "summary": "Double charge"})
    worker.process(MSG)
    assert MSG["request_id"] in dynamo.tickets
    assert len(sns.published) == 1
    assert dynamo.updates[0]["ExpressionAttributeValues"][":route"]["S"] == "staff"


def test_confident_faq_is_answered_by_bot(monkeypatch, fakes):
    dynamo, sns = fakes
    monkeypatch.setattr(ai, "classify", lambda _t: {"intent": "faq", "confidence": 0.95,
                                                    "booking_ref": "", "summary": "Breakfast"})
    monkeypatch.setattr(ai, "answer_faq", lambda _t: "Breakfast is from 6:30 am.")
    worker.process(MSG)
    assert not dynamo.tickets
    assert dynamo.updates[0]["ExpressionAttributeValues"][":route"]["S"] == "faq"


def test_low_confidence_faq_goes_to_staff(monkeypatch, fakes):
    dynamo, _ = fakes
    monkeypatch.setattr(ai, "classify", lambda _t: {"intent": "faq", "confidence": 0.4,
                                                    "booking_ref": "", "summary": "Unclear"})
    worker.process(MSG)
    assert MSG["request_id"] in dynamo.tickets


def test_ai_failure_fails_safe_to_staff(monkeypatch, fakes):
    dynamo, _ = fakes
    monkeypatch.setattr(ai, "classify", lambda _t: {"intent": "other", "confidence": 0.0, "booking_ref": "",
                                                    "summary": "AI down", "ai_error": True})
    worker.process(MSG)
    assert MSG["request_id"] in dynamo.tickets


def test_guardrail_block_hides_raw_text(monkeypatch, fakes):
    dynamo, _ = fakes
    monkeypatch.setattr(ai, "classify", lambda _t: {"intent": "other", "confidence": 1.0, "booking_ref": "",
                                                    "summary": "Blocked", "flagged": True})
    worker.process({**MSG, "message": "card 4111 1111 1111 1111"})
    assert "4111" not in dynamo.tickets[MSG["request_id"]]["guest_message"]["S"]


def test_retry_does_not_alert_staff_twice(monkeypatch, fakes):
    _, sns = fakes
    classification = {"intent": "refund", "confidence": 0.9, "booking_ref": "", "summary": "x"}
    worker.create_ticket(MSG, classification)
    worker.create_ticket(MSG, classification)
    assert len(sns.published) == 1


def test_duplicate_delivery_is_skipped(monkeypatch):
    monkeypatch.setattr(worker, "dynamodb", FakeDynamo(status="answered"))
    monkeypatch.setattr(ai, "classify", lambda _t: pytest.fail("should not classify a handled message"))
    worker.process(MSG)


def test_staff_ack_uses_first_name():
    assert worker.staff_ack("Ada Obi").startswith("Thanks Ada.")
