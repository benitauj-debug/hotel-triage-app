"""Shared settings, structured logging and metrics.

Metrics use CloudWatch Embedded Metric Format (EMF): a JSON log line with an "_aws" block.
The ECS awslogs driver sends it to CloudWatch Logs, which turns it into a real metric.
No CloudWatch agent or extra API calls needed.
"""

import json
import os
import time

METRIC_NAMESPACE = os.environ.get("METRIC_NAMESPACE", "HotelTriage")
SERVICE_NAME = os.environ.get("SERVICE_NAME", "app")
MESSAGES_TABLE = os.environ.get("MESSAGES_TABLE", "")
TICKETS_TABLE = os.environ.get("TICKETS_TABLE", "")
QUEUE_URL = os.environ.get("QUEUE_URL", "")
STAFF_TOPIC_ARN = os.environ.get("STAFF_TOPIC_ARN", "")
MESSAGE_TTL_DAYS = int(os.environ.get("MESSAGE_TTL_DAYS", "7"))


def now_ms():
    return int(time.time() * 1000)


def log(event, **fields):
    """Structured log line. Log IDs and outcomes, never guest message text."""
    print(json.dumps({"event": event, "service": SERVICE_NAME, **fields}), flush=True)


def emit(name, value, unit="Count", route=None, provider=None):
    """Publish one metric value. With a route or provider, it is published
    per route/provider AND rolled up under Service only."""
    dims = {"Service": SERVICE_NAME}
    dimension_sets = [["Service"]]
    if route:
        dims["Route"] = route
        dimension_sets.append(["Service", "Route"])
    if provider:
        dims["Provider"] = provider
        dimension_sets.append(["Service", "Provider"])
    print(
        json.dumps(
            {
                "_aws": {
                    "Timestamp": now_ms(),
                    "CloudWatchMetrics": [
                        {
                            "Namespace": METRIC_NAMESPACE,
                            "Dimensions": dimension_sets,
                            "Metrics": [{"Name": name, "Unit": unit}],
                        }
                    ],
                },
                **dims,
                name: value,
            }
        ),
        flush=True,
    )
