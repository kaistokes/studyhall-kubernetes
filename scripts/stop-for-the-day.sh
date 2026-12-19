#!/bin/sh
# Run whenever you stop working, to stop paying for the node VMs.
# Usage: sh scripts/stop-for-the-day.sh
set -eu
ZONE=australia-southeast1-b

# Disruption budgets forbid evicting the last pod of a service, which
# would stall a resize to zero. Remove them for the night; resume.sh restores them.
kubectl delete -f k8s/31-disruption-budgets.yaml --ignore-not-found

# Shrink the node pool to zero VMs. Pods stop; the cluster, its settings, the
# PostgreSQL disk and the load balancer stay. The node VMs are the main cost.
gcloud container clusters resize studyhall --zone "$ZONE" --num-nodes 0 --quiet

# List disks and forwarding rules still billing, so nothing surprises you.
gcloud compute disks list
gcloud compute forwarding-rules list
