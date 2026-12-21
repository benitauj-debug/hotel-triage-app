# syntax=docker/dockerfile:1
# One image, two processes:
#   API:    uvicorn triage.api:app --host 0.0.0.0 --port 8000   (default CMD)
#   Worker: python -m triage.worker                              (ECS overrides the command)
# Building ONE image means CI builds, scans and promotes ONE artifact.

# ---- Stage 1: install dependencies (build tools never reach the final image)
FROM python:3.13-slim AS build
WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ---- Stage 2: small runtime image
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Apply OS security patches available at build time, then clean the package cache.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*

# Never run as root inside the container.
RUN groupadd --system app && useradd --system --gid app --no-create-home app

WORKDIR /srv
COPY --from=build /install /usr/local
COPY triage ./triage

USER app
EXPOSE 8000

CMD ["uvicorn", "triage.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
