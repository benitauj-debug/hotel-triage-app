"""Staff CLI: a simple front desk tool for handoff tickets.

Usage (with your AWS credentials and region set):
    export TICKETS_TABLE=hotel-triage-dev-tickets
    python staff/staff_cli.py list
    python staff/staff_cli.py show 1A2B3C4D
    python staff/staff_cli.py pickup 1A2B3C4D --staff-id benita
    python staff/staff_cli.py resolve 1A2B3C4D --staff-id benita

"pickup" records how long the ticket waited for a human and publishes
StaffPickupTimeMs to CloudWatch. That is your handoff SLI.
"""

import argparse
import os
import sys
import time

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

TABLE = os.environ.get("TICKETS_TABLE", "hotel-triage-dev-tickets")
NAMESPACE = os.environ.get("METRIC_NAMESPACE", "HotelTriage/dev")

table = boto3.resource("dynamodb").Table(TABLE)
cloudwatch = boto3.client("cloudwatch")


def list_open(_args):
    items = table.query(
        IndexName="status-index",
        KeyConditionExpression=Key("status").eq("open"),
        ScanIndexForward=True,  # oldest first: first come, first served
    ).get("Items", [])
    if not items:
        print("No open tickets.")
        return
    now = int(time.time() * 1000)
    print(f"{'CODE':<10}{'WAITING':<10}{'INTENT':<20}{'ROOM':<8}SUMMARY")
    for t in items:
        waited_min = (now - int(t["created_at"])) // 60000
        print(f"{t['display_code']:<10}{str(waited_min) + 'm':<10}{t['intent']:<20}{t['room']:<8}{t['summary'][:60]}")


def _find(code):
    """Look up a ticket by its 8 character display code among open and picked up tickets."""
    code = code.strip().upper()
    for status in ("open", "picked_up", "resolved"):
        items = table.query(
            IndexName="status-index",
            KeyConditionExpression=Key("status").eq(status),
        ).get("Items", [])
        for t in items:
            if t["display_code"] == code:
                return t
    sys.exit(f"No ticket found with code {code}")


def show(args):
    t = _find(args.code)
    for field in ("display_code", "status", "intent", "confidence", "room", "guest_name",
                  "booking_ref", "summary", "guest_message", "ai_error"):
        print(f"{field:<15}{t.get(field, '')}")


def pickup(args):
    t = _find(args.code)
    now = int(time.time() * 1000)
    try:
        table.update_item(
            Key={"ticket_id": t["ticket_id"]},
            UpdateExpression="SET #s = :picked, picked_up_at = :now, picked_up_by = :who",
            ConditionExpression="#s = :open",  # two staff cannot pick up the same ticket
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":picked": "picked_up", ":open": "open", ":now": now, ":who": args.staff_id},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            sys.exit("Ticket is no longer open. Someone else may have picked it up.")
        raise

    waited_ms = now - int(t["created_at"])
    cloudwatch.put_metric_data(
        Namespace=NAMESPACE,
        MetricData=[{
            "MetricName": "StaffPickupTimeMs",
            "Dimensions": [{"Name": "Service", "Value": "staff"}],
            "Value": waited_ms,
            "Unit": "Milliseconds",
        }],
    )
    print(f"Picked up {t['display_code']} after {waited_ms // 1000} seconds.")


def resolve(args):
    t = _find(args.code)
    table.update_item(
        Key={"ticket_id": t["ticket_id"]},
        UpdateExpression="SET #s = :resolved, resolved_at = :now, resolved_by = :who",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":resolved": "resolved", ":now": int(time.time() * 1000), ":who": args.staff_id},
    )
    print(f"Resolved {t['display_code']}.")


def main():
    parser = argparse.ArgumentParser(description="Front desk ticket tool")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List open tickets, oldest first").set_defaults(func=list_open)

    p = sub.add_parser("show", help="Show one ticket")
    p.add_argument("code")
    p.set_defaults(func=show)

    for name, func in (("pickup", pickup), ("resolve", resolve)):
        p = sub.add_parser(name)
        p.add_argument("code")
        p.add_argument("--staff-id", required=True)
        p.set_defaults(func=func)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
