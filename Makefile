# Everyday commands for the app repo. Run from the repo root.
#
#   make test            unit tests
#   make up              run everything locally with docker compose (no AWS needed)
#   make down            stop it
#   make push TAG=v1     build the arm64 image and push it to ECR by hand (first release only;
#                        after that the release workflow does it)

TAG        ?= $(shell git rev-parse --short HEAD 2>/dev/null)
REGION     ?= us-east-1
PROJECT    ?= hotel-triage
ACCOUNT_ID  = $(shell aws sts get-caller-identity --query Account --output text)
REGISTRY    = $(ACCOUNT_ID).dkr.ecr.$(REGION).amazonaws.com
IMAGE       = $(REGISTRY)/$(PROJECT)-app:$(TAG)

.PHONY: test up down push

test:
	pip install -q -r app/requirements-dev.txt
	pytest -q app/tests

up:
	docker compose up --build

down:
	docker compose down

push:
	aws ecr get-login-password --region $(REGION) | docker login --username AWS --password-stdin $(REGISTRY)
	docker buildx build --platform linux/arm64 --provenance=false -t $(IMAGE) --push app
	./scripts/ecr_scan_gate.sh $(PROJECT)-app $(TAG)
	@echo "Pushed $(IMAGE). Put image_tag = \"$(TAG)\" in the deploy repo's terraform/envs/release.tfvars"
