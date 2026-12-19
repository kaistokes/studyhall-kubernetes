# Studyhall

Shared focus rooms for university group-assignment teams. Each team gets a room: members run timed focus sessions with a stated task, see who in the room is working right now, and compare weekly minutes on the room leaderboard.

![A study room showing who is focusing now and the weekly leaderboard](docs/screenshot-rooms.png)

An individual project by Kai Stokes for a cloud computing course at the University of Queensland, October 2026. It ran on a three-node Google Kubernetes Engine cluster, which has since been shut down to save cost. You can run the whole app locally with Docker Compose or deploy it to your own Google Cloud project.

## How it was built

I built Studyhall with Claude Code. My role was the requirements, the design decisions, directing Claude Code, reviewing every file before committing it, and running and testing every part locally and on GKE.

## Features

| Feature | Service |
|---|---|
| Sign up, log in, log out | `auth` |
| Focus sessions of 1 to 120 minutes with an intention, plus history | `focus` |
| Rooms joined by a 6-character invite code, with live presence | `rooms` |
| Daily totals, streaks and weekly leaderboards | `stats` |
| Single-page UI, and routing of `/api/*` to each service | `web` (nginx) |

![Daily totals, streak and leaderboard](docs/screenshot-stats.png)

## Architecture

![Studyhall architecture](docs/architecture.png)

- **web** (nginx) serves the UI and forwards `/api/auth`, `/api/focus`, `/api/rooms` and `/api/stats` to the matching service.
- **auth, focus, rooms, stats** are Python FastAPI services. Each owns one PostgreSQL schema and never reads another's.
- **focus** publishes `session.started`, `session.completed` and `session.abandoned` events to a Redis stream. **rooms** and **stats** read it in their own consumer groups.
- **PostgreSQL 16** runs as a StatefulSet with a 5 GiB persistent disk. **Redis** holds presence keys, leaderboards and the event stream.
- On GKE, three `e2-standard-2` nodes in `australia-southeast1-b` run two replicas of every service. Autoscalers grow auth, focus, rooms and stats to 5 pods at 60% CPU. A LoadBalancer Service gives one external IP.

## Repository layout

```
services/      auth, focus, rooms, stats (FastAPI), one Dockerfile each
web/           nginx config, the single-page UI and its Dockerfile
shared/        studyhall_common: token checks, health endpoints, the event stream helper
db/init/       01-tables.sql: one schema per service
k8s/           Kubernetes manifests, applied in file-name order
scripts/       setup, build, cluster, deploy, stop and resume scripts; commands.sh lists every command
docs/          design.md and the architecture figure
docker-compose.yml   the same seven containers for local development
```

## Prerequisites

- Docker Desktop (with buildx)
- Google Cloud SDK (`gcloud`), `kubectl` and `gke-gcloud-auth-plugin`
- A Google Cloud project with billing enabled

Every command below has a comment explaining what it does and its parameters. `scripts/commands.sh` lists every command used in the project, grouped by stage.

## 1. Run locally

```sh
# Copy the example settings; .env holds the secrets and is never committed.
cp .env.example .env

# Build all images and start the seven containers in the background (-d).
docker compose up -d --build

# Create demo users, a demo room and a week of focus history.
docker compose exec stats python -m app.seed
```

Open http://localhost:8080 and log in as `ava` with password `studyhall-demo` (the seed script prints both).

## 2. Deploy to Google Kubernetes Engine

Replace `YOUR_PROJECT_ID` with your Google Cloud project ID in `scripts/build-push.sh`, `scripts/gcp-setup.sh` and the image names in `k8s/20-auth.yaml` to `k8s/24-web.yaml`.

```sh
# Once: enable the APIs, create the studyhall image registry, let Docker push to it.
sh scripts/gcp-setup.sh

# Build all five images for x86 (GKE nodes) and push them tagged v1.
sh scripts/build-push.sh v1

# Once: create the 3-node zonal cluster and connect kubectl to it.
sh scripts/cluster-create.sh

# Create the Secret from .env, the ConfigMaps, the data stores, the four API services and web; waits until all pods are ready.
sh scripts/deploy.sh

# Add the autoscalers and disruption budgets.
kubectl apply -f k8s/30-autoscaling.yaml -f k8s/31-disruption-budgets.yaml

# Wait for the load balancer's EXTERNAL-IP (-w keeps watching; Ctrl+C to stop).
kubectl -n studyhall get service web -w

# Seed the demo data inside one stats pod.
kubectl -n studyhall exec deploy/stats -- python -m app.seed
```

Open `http://EXTERNAL-IP`. The footer names the pod that answered each request.

## 3. Demonstrate each behaviour

Section 5 of `scripts/commands.sh` has the full commented sequence:

- **Scalability:** `kubectl apply -f k8s/40-loadgen-job.yaml`, then `kubectl -n studyhall get hpa auth -w`.
- **Load balancing:** the UI footer, or the `curl` loop that prints `X-Served-By`.
- **Reliability:** delete a pod, drain a node, restart `postgres-0` and check the data is still there.
- **Rollout and rollback:** `kubectl set image` to `web:v2`, then `kubectl rollout undo`.

## 4. Stop, resume and tear down

```sh
# Scale the node pool to zero; the cluster, disk and load balancer stay.
sh scripts/stop-for-the-day.sh

# Bring the three nodes back.
sh scripts/resume.sh
```

Teardown commands are in section 7 of `scripts/commands.sh`.

## Known limits

- PostgreSQL and Redis run one replica each. If the node holding PostgreSQL fails, writes pause while the pod restarts elsewhere with its disk. In production I would move to Cloud SQL with high availability and Memorystore for Redis.
- All services share one database login; each still keeps its own schema. Production would give each service its own role.
