#!/usr/bin/env bash
# Blocks the pipeline if the pushed image has CRITICAL vulnerabilities.
# Usage: scripts/ecr_scan_gate.sh <repository-name> <image-tag>
#
# The repository has scan_on_push enabled, so the scan starts automatically.
# This script waits for it, prints the findings, and exits 1 on any CRITICAL
# finding that is not covered by a valid entry in scripts/scan-exceptions.txt.
#
# Exceptions are for CVEs with no fix available yet. Each one needs a reason
# and an expiry date. An expired exception stops counting, so the gate blocks
# again and someone has to look at it.
set -euo pipefail

REPO="$1"
TAG="$2"
EXCEPTIONS_FILE="$(dirname "$0")/scan-exceptions.txt"
TODAY="$(date -u +%F)"

echo "Waiting for the ECR scan of ${REPO}:${TAG} ..."
# Right after a push, ECR can take a few seconds to register the scan-on-push job.
# Until then it answers ScanNotFoundException and the AWS waiter gives up at once.
# So first wait for the scan record to exist; if it never appears, start a scan.
for i in $(seq 1 12); do
  if aws ecr describe-image-scan-findings --repository-name "$REPO" --image-id imageTag="$TAG" >/dev/null 2>&1; then
    break
  fi
  if [ "$i" -eq 12 ]; then
    echo "No scan found after 60 s. Starting one."
    aws ecr start-image-scan --repository-name "$REPO" --image-id imageTag="$TAG" >/dev/null
  fi
  sleep 5
done
aws ecr wait image-scan-complete --repository-name "$REPO" --image-id imageTag="$TAG"

COUNTS=$(aws ecr describe-image-scan-findings \
  --repository-name "$REPO" --image-id imageTag="$TAG" \
  --query 'imageScanFindings.findingSeverityCounts' --output json)
echo "Findings by severity: ${COUNTS}"

HIGH=$(echo "$COUNTS" | python3 -c 'import json,sys; d=json.load(sys.stdin) or {}; print(d.get("HIGH", 0))')
if [ "$HIGH" -gt 0 ]; then
  echo "WARNING: ${HIGH} HIGH findings. Not blocking, but plan a base image update."
fi

# Every CRITICAL CVE ID in the image, one per line.
CRITICAL_IDS=$(aws ecr describe-image-scan-findings \
  --repository-name "$REPO" --image-id imageTag="$TAG" \
  --query 'imageScanFindings.findings[?severity==`CRITICAL`].name' --output text | tr '\t' '\n' | sed '/^$/d' | sort -u)

if [ -z "$CRITICAL_IDS" ]; then
  echo "Scan gate passed. No CRITICAL findings."
  exit 0
fi

# Exceptions that are still valid today. Format: CVE-ID  YYYY-MM-DD  reason
ALLOWED=""
if [ -f "$EXCEPTIONS_FILE" ]; then
  ALLOWED=$(grep -Ev '^\s*(#|$)' "$EXCEPTIONS_FILE" | awk -v today="$TODAY" '$2 >= today {print $1}' | sort -u)
  EXPIRED=$(grep -Ev '^\s*(#|$)' "$EXCEPTIONS_FILE" | awk -v today="$TODAY" '$2 < today {print $1" (expired "$2")"}')
  if [ -n "$EXPIRED" ]; then
    echo "Expired exceptions, no longer counted:"
    echo "$EXPIRED" | sed 's/^/  /'
  fi
fi

BLOCKING=""
for id in $CRITICAL_IDS; do
  if echo "$ALLOWED" | grep -qx "$id"; then
    echo "  ACCEPTED: ${id} (listed in scan-exceptions.txt)"
  else
    echo "  BLOCKING: ${id}"
    BLOCKING="${BLOCKING} ${id}"
  fi
done

if [ -n "$BLOCKING" ]; then
  echo "BLOCKED: CRITICAL findings without a valid exception:${BLOCKING}"
  echo "This image will not be deployed."
  exit 1
fi

echo "Scan gate passed. All CRITICAL findings have a valid, unexpired exception."
