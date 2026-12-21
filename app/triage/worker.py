"""Queue worker: a long running process on ECS Fargate.

Run with:  python -m triage.worker

Loop: long poll SQS -> process messages in a small thread pool -> delete what succeeded.
A message that fails is NOT deleted. It reappears after the visibility timeout,
and after 3 failed attempts SQS moves it to the dead letter queue.

Graceful shutdown: during a deployment or scale in, ECS sends SIGTERM, waits
stopTimeout seconds, then sends SIGKILL. We stop taking new messages on SIGTERM
and finish the ones in hand, so no guest message is half processed.
"""

import json
import os
import pathlib
import signal
import time
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.exceptions import ClientError

from triage import ai, common

CONFIDENCE_THRESHOLD = float(os.environ.get("CONFIDENCE_THRESHOLD", "0.75"))
WORKER_THREADS = int(os.environ.get("WORKER_THREADS", "4"))
HEARTBEAT_FILE = pathlib.Path(os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat"))
REQUIRED_TICKET_FIELDS = ["ticket_id", "request_id", "intent", "summary", "room", "guest_name", "guest_message"]

sqs = boto3.client("sqs")
dynamodb = boto3.client("dynamodb")
sns = boto3.client("sns")

_running = True


def _request_stop(signum, _frame):
    global _running
    common.log("shutdown_requested", signal=signum)
    _running = False


def run():
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    common.log("worker_started", threads=WORKER_THREADS)

    with ThreadPoolExecutor(max_workers=WORKER_THREADS) as pool:
        while _running:
            HEARTBEAT_FILE.touch()  # the container health check reads this file's age
            resp = sqs.receive_message(
                QueueUrl=common.QUEUE_URL,
                MaxNumberOfMessages=10,
                WaitTimeSeconds=20,  # long polling: fewer empty calls, lower cost
            )
            messages = resp.get("Messages", [])
            if messages:
                list(pool.map(_handle, messages))

    common.log("worker_stopped")


def _handle(sqs_message):
    try:
        process(json.loads(sqs_message["Body"]))
    except Exception as exc:  # noqa: BLE001  leave it on the queue: SQS retries, then the DLQ
        common.log("process_failed", message_id=sqs_message.get("MessageId"), error=type(exc).__name__)
        common.emit("ProcessingErrors", 1)
        return
    sqs.delete_message(QueueUrl=common.QUEUE_URL, ReceiptHandle=sqs_message["ReceiptHandle"])


def process(msg):
    request_id = msg["request_id"]

    if _already_handled(request_id):  # SQS can deliver the same message more than once
        common.log("duplicate_skipped", request_id=request_id)
        return

    classification = ai.classify(msg["message"])
    if classification.get("flagged"):
        common.emit("GuardrailBlocks", 1)

    route, reply = "staff", None
    if (
        classification["intent"] == "faq"
        and classification["confidence"] >= CONFIDENCE_THRESHOLD
        and not classification.get("flagged")
        and not classification.get("ai_error")
    ):
        answer = ai.answer_faq(msg["message"])
        if answer:
            route, reply = "faq", answer

    if route == "staff":
        create_ticket(msg, classification)
        reply = staff_ack(msg.get("guest_name", "Guest"))
        common.emit("Escalations", 1)
    else:
        common.emit("FaqAnswered", 1)

    _finish(request_id, route, reply, classification["intent"])

    elapsed_ms = common.now_ms() - int(msg["received_at"])
    common.emit("TimeToFirstResponseMs", elapsed_ms, unit="Milliseconds", route=route)
    common.log("message_done", request_id=request_id, route=route,
               intent=classification["intent"], elapsed_ms=elapsed_ms)


def create_ticket(msg, classification):
    request_id = msg["request_id"]
    guest_message = (
        "Withheld: blocked by the safety guardrail. Contact the guest directly."
        if classification.get("flagged")
        else msg["message"]
    )
    ticket = {
        "ticket_id": request_id,  # same ID as the message, so a retry cannot create a duplicate
        "display_code": request_id[:8].upper(),
        "request_id": request_id,
        "status": "open",
        "created_at": common.now_ms(),
        "received_at": int(msg["received_at"]),
        "intent": classification["intent"],
        "confidence": str(classification["confidence"]),
        "summary": classification["summary"],
        "booking_ref": classification.get("booking_ref", ""),
        "room": msg.get("room", "unknown"),
        "guest_name": msg.get("guest_name", "Guest"),
        "guest_message": guest_message,
        "ai_error": bool(classification.get("ai_error")),
    }

    complete = all(str(ticket.get(f, "")).strip() not in ("", "unknown") for f in REQUIRED_TICKET_FIELDS)
    common.emit("HandoffComplete", 1 if complete else 0, unit="None")

    try:
        dynamodb.put_item(
            TableName=common.TICKETS_TABLE,
            Item=to_dynamo(ticket),
            ConditionExpression="attribute_not_exists(ticket_id)",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            common.log("ticket_exists", request_id=request_id)
            return  # created on an earlier attempt: do not alert staff twice
        raise

    if not common.STAFF_TOPIC_ARN:  # local development with docker compose has no SNS
        common.log("staff_alert_skipped_no_topic", request_id=request_id)
        return

    # The email carries the summary, not the raw guest message. Email is less protected than DynamoDB.
    sns.publish(
        TopicArn=common.STAFF_TOPIC_ARN,
        Subject=f"New guest request {ticket['display_code']}: {ticket['intent']} (room {ticket['room']})"[:99],
        Message=(
            f"Ticket: {ticket['display_code']}\n"
            f"Intent: {ticket['intent']}\n"
            f"Room: {ticket['room']}\n"
            f"Booking ref: {ticket['booking_ref'] or 'not given'}\n"
            f"Summary: {ticket['summary']}\n\n"
            f"Open it with: python staff/staff_cli.py show {ticket['display_code']}"
        ),
    )


def staff_ack(guest_name):
    first = (guest_name or "Guest").split()[0]
    return (f"Thanks {first}. Your request has been passed to our front desk team, "
            "and someone will get back to you shortly.")


def _finish(request_id, route, reply, intent):
    try:
        dynamodb.update_item(
            TableName=common.MESSAGES_TABLE,
            Key={"request_id": {"S": request_id}},
            UpdateExpression="SET #s = :done, #r = :route, reply = :reply, intent = :intent, completed_at = :now",
            ConditionExpression="#s = :queued",
            ExpressionAttributeNames={"#s": "status", "#r": "route"},
            ExpressionAttributeValues={
                ":done": {"S": "answered" if route == "faq" else "escalated"},
                ":route": {"S": route},
                ":reply": {"S": reply},
                ":intent": {"S": intent},
                ":now": {"N": str(common.now_ms())},
                ":queued": {"S": "queued"},
            },
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            common.log("finish_skipped_already_done", request_id=request_id)
            return
        raise


def _already_handled(request_id):
    item = dynamodb.get_item(
        TableName=common.MESSAGES_TABLE,
        Key={"request_id": {"S": request_id}},
        ProjectionExpression="#s",
        ExpressionAttributeNames={"#s": "status"},
    ).get("Item")
    return bool(item) and item["status"]["S"] != "queued"


def to_dynamo(record):
    out = {}
    for key, value in record.items():
        if isinstance(value, bool):
            out[key] = {"BOOL": value}
        elif isinstance(value, (int, float)):
            out[key] = {"N": str(value)}
        else:
            out[key] = {"S": str(value) if value != "" else "-"}
    return out


if __name__ == "__main__":
    run()
