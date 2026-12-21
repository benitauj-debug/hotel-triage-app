"""Guest facing API, served by uvicorn behind the Application Load Balancer.

  GET  /health                   load balancer health check (shallow on purpose)
  POST /messages                 accept a message, queue it, return 202 fast
  GET  /messages/{request_id}    guest polls for the reply

The API never calls the AI. It stays fast even when Bedrock is slow or throttled,
because the queue sits between the API and the worker.
"""

import json
import re
import time
import uuid

import boto3
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from triage import common

UUID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

dynamodb = boto3.client("dynamodb")
sqs = boto3.client("sqs")

# Interactive docs are switched off: no need to advertise the API shape on the internet.
app = FastAPI(title="Hotel guest triage", docs_url=None, redoc_url=None, openapi_url=None)


class GuestMessage(BaseModel):
    guest_name: str = Field(default="Guest", max_length=80)
    room: str = Field(default="", max_length=10)
    message: str = Field(min_length=1, max_length=1000)


@app.get("/health")
def health():
    # Shallow check: "is this process alive and serving?"
    # A deep check (calling DynamoDB) would make every task look unhealthy during a
    # DynamoDB blip, and ECS would kill healthy containers. That makes outages worse.
    return {"status": "ok"}


@app.post("/messages", status_code=202)
def create_message(body: GuestMessage):
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")

    received_at = common.now_ms()
    request_id = str(uuid.uuid4())
    guest_name = body.guest_name.strip() or "Guest"
    room = body.room.strip() or "unknown"

    # Status row first. The message TEXT is not stored here: less personal data at rest.
    dynamodb.put_item(
        TableName=common.MESSAGES_TABLE,
        Item={
            "request_id": {"S": request_id},
            "status": {"S": "queued"},
            "guest_name": {"S": guest_name},
            "room": {"S": room},
            "received_at": {"N": str(received_at)},
            "expires_at": {"N": str(int(time.time()) + common.MESSAGE_TTL_DAYS * 86400)},
        },
    )

    sqs.send_message(
        QueueUrl=common.QUEUE_URL,
        MessageBody=json.dumps(
            {
                "request_id": request_id,
                "received_at": received_at,
                "guest_name": guest_name,
                "room": room,
                "message": message,
            }
        ),
    )

    common.emit("MessagesReceived", 1)
    common.log("message_queued", request_id=request_id, length=len(message))
    return {"request_id": request_id, "status": "queued"}


@app.get("/messages/{request_id}")
def get_status(request_id: str):
    if not UUID_PATTERN.match(request_id):
        raise HTTPException(status_code=400, detail="invalid request_id")

    item = dynamodb.get_item(
        TableName=common.MESSAGES_TABLE,
        Key={"request_id": {"S": request_id}},
        ProjectionExpression="#s, #r, reply",
        ExpressionAttributeNames={"#s": "status", "#r": "route"},
    ).get("Item")
    if not item:
        raise HTTPException(status_code=404, detail="not found")

    return {
        "request_id": request_id,
        "status": item["status"]["S"],
        "route": item.get("route", {}).get("S"),
        "reply": item.get("reply", {}).get("S"),
    }
