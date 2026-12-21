#!/bin/sh
# Creates the local tables and queue that mirror the Terraform ones.
set -e

DDB="--endpoint-url http://dynamodb:8000"
SQS="--endpoint-url http://sqs:9324"

echo "Waiting for local services..."
sleep 3

aws dynamodb create-table $DDB \
  --table-name messages \
  --attribute-definitions AttributeName=request_id,AttributeType=S \
  --key-schema AttributeName=request_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST >/dev/null

aws dynamodb create-table $DDB \
  --table-name tickets \
  --attribute-definitions AttributeName=ticket_id,AttributeType=S AttributeName=status,AttributeType=S AttributeName=created_at,AttributeType=N \
  --key-schema AttributeName=ticket_id,KeyType=HASH \
  --global-secondary-indexes '[{"IndexName":"status-index","KeySchema":[{"AttributeName":"status","KeyType":"HASH"},{"AttributeName":"created_at","KeyType":"RANGE"}],"Projection":{"ProjectionType":"ALL"}}]' \
  --billing-mode PAY_PER_REQUEST >/dev/null

aws sqs create-queue $SQS --queue-name messages >/dev/null

echo "Local tables and queue are ready."
