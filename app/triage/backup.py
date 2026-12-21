"""Offsite backup: copies every staff ticket to Google Cloud Storage once a day.

Run with:  python -m triage.backup   (EventBridge Scheduler starts it as an ECS task)

Why another cloud? If the AWS account is compromised or locked, or someone deletes
the table, the hotel still has its ticket history somewhere the attacker cannot reach.

How it signs in to Google, with no key or password anywhere (Workload Identity Federation):
  1. This task signs an AWS "GetCallerIdentity" request with its own IAM task role.
  2. Google's Security Token Service sends that request to AWS, which confirms the role.
  3. Google checks the role is on its allow list and returns a short lived access token.

Why it is safe:
  - The role only has roles/storage.objectCreator on one bucket: create new objects.
    It cannot list, read, overwrite or delete. A stolen role cannot destroy backups.
  - The bucket has a 30 day retention policy: no object can be deleted or changed
    before it is 30 days old, by anyone. That is ransomware protection.
"""

import datetime
import gzip
import json
import os
import sys

import boto3
from google.auth import aws
from google.auth.transport.requests import AuthorizedSession

from triage import common

GCS_BUCKET = os.environ.get("GCS_BUCKET", "")
WIF_AUDIENCE = os.environ.get("GCP_WIF_AUDIENCE", "")
REGION = os.environ.get("AWS_REGION", "us-east-1")
UPLOAD_URL = "https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o"

dynamodb = boto3.client("dynamodb")


class TaskRoleCredentials(aws.AwsSecurityCredentialsSupplier):
    """Hands the ECS task role's temporary AWS keys to Google's auth library.

    Why this class exists: on its own, google-auth looks for AWS keys in environment
    variables or the EC2 metadata endpoint. ECS Fargate serves task role keys from a
    different endpoint, which boto3 already knows how to read. So we let boto3 fetch
    them (it refreshes them too) and pass them over.
    """

    def get_aws_security_credentials(self, context, request):
        creds = boto3.Session().get_credentials().get_frozen_credentials()
        return aws.AwsSecurityCredentials(creds.access_key, creds.secret_key, creds.token)

    def get_aws_region(self, context, request):
        return REGION


def google_session():
    credentials = aws.Credentials(
        audience=WIF_AUDIENCE,
        subject_token_type="urn:ietf:params:aws:token-type:aws4_request",
        aws_security_credentials_supplier=TaskRoleCredentials(),
        scopes=["https://www.googleapis.com/auth/devstorage.read_write"],
    )
    return AuthorizedSession(credentials)


def export_tickets():
    """Full scan of the tickets table as JSON lines. Fine for thousands of tickets;
    for millions you would use DynamoDB export to S3 instead.

    Items are kept in DynamoDB's typed format ({"S": ...}, {"N": ...}), so
    scripts/restore_tickets.py can put them back exactly as they were."""
    lines = []
    paginator = dynamodb.get_paginator("scan")
    for page in paginator.paginate(TableName=common.TICKETS_TABLE):
        for item in page.get("Items", []):
            lines.append(json.dumps(item))
    return lines


def upload(lines, session, now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    # New name every run: the retention policy forbids overwriting an existing object.
    object_name = f"tickets/{now:%Y/%m/%d}/tickets-{now:%Y%m%dT%H%M%SZ}.jsonl.gz"
    body = gzip.compress(("\n".join(lines) + "\n").encode("utf-8"))

    resp = session.post(
        UPLOAD_URL.format(bucket=GCS_BUCKET),
        # ifGenerationMatch=0 means "only if no object has this name yet".
        params={"uploadType": "media", "name": object_name, "ifGenerationMatch": "0"},
        data=body,
        headers={"Content-Type": "application/gzip"},
        timeout=60,
    )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"upload failed with HTTP {resp.status_code}")
    return object_name, len(body)


def main():
    if not (GCS_BUCKET and WIF_AUDIENCE):
        common.log("backup_skipped_no_destination")
        return 1
    lines = export_tickets()
    object_name, size = upload(lines, google_session())
    common.emit("BackupSucceeded", 1)
    common.emit("BackupBytes", size, unit="Bytes")
    common.log("backup_done", object=object_name, tickets=len(lines), bytes=size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
