#!/usr/bin/env bash
# Blocks the pipeline if the pushed image has CRITICAL vulnerabilities.
# Usage: scripts/ecr_scan_gate.sh <repository-name> <image-tag>
#
# The repository has scan_on_push enabled, so the scan starts automatically.
# This script waits for it, prints the counts, and exits 1 on any CRITICAL finding.
set -euo pipefail

REPO="$1"
TAG="$2"

echo "Waiting for the ECR scan of ${REPO}:${TAG} ..."
aws ecr wait image-scan-complete --repository-name "$REPO" --image-id imageTag="$TAG"

COUNTS=$(aws ecr describe-image-scan-findings \
  --repository-name "$REPO" --image-id imageTag="$TAG" \
  --query 'imageScanFindings.findingSeverityCounts' --output json)

echo "Findings by severity: ${COUNTS}"

CRITICAL=$(echo "$COUNTS" | python3 -c 'import json,sys; d=json.load(sys.stdin) or {}; print(d.get("CRITICAL", 0))')
HIGH=$(echo "$COUNTS" | python3 -c 'import json,sys; d=json.load(sys.stdin) or {}; print(d.get("HIGH", 0))')

if [ "$HIGH" -gt 0 ]; then
  echo "WARNING: ${HIGH} HIGH findings. Not blocking, but plan a base image update."
fi

if [ "$CRITICAL" -gt 0 ]; then
  echo "BLOCKED: ${CRITICAL} CRITICAL findings. This image will not be deployed."
  exit 1
fi

echo "Scan gate passed."
