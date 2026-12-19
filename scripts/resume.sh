#!/bin/sh
# Bring the cluster back after stop-for-the-day.sh.
# Usage: sh scripts/resume.sh
set -eu
ZONE=australia-southeast1-b

# Grow the node pool back to three VMs. Kubernetes reschedules every pod
# automatically, and PostgreSQL reattaches its disk with the data intact.
gcloud container clusters resize studyhall --zone "$ZONE" --num-nodes 3 --quiet

# Reconnect kubectl, then wait for the pods to come back.
gcloud container clusters get-credentials studyhall --zone "$ZONE"
# Put the disruption budgets back.
kubectl apply -f k8s/31-disruption-budgets.yaml
kubectl -n studyhall get pods -w
