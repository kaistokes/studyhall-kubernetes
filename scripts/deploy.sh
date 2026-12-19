#!/bin/sh
# deploy Studyhall to the cluster kubectl is connected to.
# Safe to run again: every step updates what already exists.
# Usage: sh scripts/deploy.sh          (from the repo root, with .env filled in)
set -eu

# Namespace and the shared ConfigMap first, since everything else lives inside them.
kubectl apply -f k8s/00-namespace.yaml

# Turn .env into a Kubernetes Secret. --dry-run=client -o yaml | kubectl apply
# creates it the first time and updates it on later runs.
kubectl -n studyhall create secret generic studyhall-secrets \
  --from-env-file=.env --dry-run=client -o yaml | kubectl apply -f -

# Package db/init (the schema and table SQL) as a ConfigMap for PostgreSQL.
kubectl -n studyhall create configmap postgres-init \
  --from-file=db/init --dry-run=client -o yaml | kubectl apply -f -

# Data stores, then the four API services, then web and its load balancer.
kubectl apply -f k8s/10-postgres.yaml -f k8s/11-redis.yaml
kubectl apply -f k8s/20-auth.yaml -f k8s/21-focus.yaml -f k8s/22-rooms.yaml -f k8s/23-stats.yaml
kubectl apply -f k8s/24-web.yaml

# Wait until every Deployment has all its pods ready (up to 3 minutes each).
for D in redis auth focus rooms stats web; do
  kubectl -n studyhall rollout status deployment/$D --timeout=180s
done
kubectl -n studyhall rollout status statefulset/postgres --timeout=180s

# Show where every pod landed and the load balancer's external IP.
kubectl -n studyhall get pods -o wide
kubectl -n studyhall get service web
