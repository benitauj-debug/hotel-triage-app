import os
import sys
from pathlib import Path

# boto3 needs a region and fake credentials to create clients at import time.
# The tests replace every client with a fake, so nothing ever reaches AWS.
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("MESSAGES_TABLE", "messages")
os.environ.setdefault("TICKETS_TABLE", "tickets")
os.environ.setdefault("QUEUE_URL", "https://sqs.local/queue")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
