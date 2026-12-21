# hotel-triage-app

Part 2 of 3 of **Project 7: AI Guest Request Triage** (AWS and Google Cloud).

The application: a FastAPI API that accepts guest messages and a worker that classifies them with Amazon Bedrock, answers FAQs and hands everything else to staff. One container image runs as the API, the worker and the nightly backup job.

| Repo | Owns |
| --- | --- |
| hotel-triage-infrastructure | Network, data, IAM, load balancer, ECS cluster, monitoring, Google Cloud |
| **hotel-triage-app** (this one) | Code, tests, the image |
| hotel-triage-deploy | What runs on ECS and which image tag is released |

## Layout

```
app/                 triage/ (api.py, worker.py, ai.py, backup.py, common.py), tests/, Dockerfile
local/, docker-compose.yml   run everything on your laptop: DynamoDB Local + ElasticMQ, no AWS
staff/staff_cli.py   front desk ticket tool
scripts/ecr_scan_gate.sh     blocks images with CRITICAL findings
.github/workflows/   ci.yml (pull requests), release.yml (main)
```

## Release flow

Merge to main, then `release.yml`:

1. runs the tests again
2. builds one arm64 image tagged with the commit SHA
3. pushes it to ECR (and Google Artifact Registry when configured)
4. waits for the ECR scan and stops on any CRITICAL finding
5. writes the tag into the deploy repo's `terraform/envs/release.tfvars` and pushes

That push starts the deploy repo's pipeline. This repo never touches ECS.

## Local

```bash
make test
make up
curl -s -X POST localhost:8000/messages -H 'Content-Type: application/json' \
  -d '{"guest_name":"Ada","room":"204","message":"What time is breakfast?"}'
```

## GitHub settings (this repo)

| Variable | Value |
| --- | --- |
| AWS_REGION | us-east-1 |
| AWS_APP_ROLE_ARN | bootstrap output `github_app_role_arn` |
| ECR_REPOSITORY | bootstrap output `ecr_repository_name` |
| DEPLOY_REPO | `your-github-user/hotel-triage-deploy` |
| GCP_WIF_PROVIDER, GAR_REGISTRY, GAR_REPOSITORY | gcp outputs (optional image mirror) |

Secret: `DEPLOY_REPO_TOKEN`, a fine-grained token with Contents read and write on the deploy repo only. It is the one stored secret in the project. Give it a short expiry. If you protect main in the deploy repo, allow this token's owner to bypass, or change the last step to open a pull request.
