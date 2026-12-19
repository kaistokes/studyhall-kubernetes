#!/bin/sh
# create the GKE cluster and connect kubectl to it.
# Usage: sh scripts/cluster-create.sh
set -eu

ZONE=australia-southeast1-b

# A Standard cluster in one zone: the GKE free tier covers one zonal cluster's fee.
#   --num-nodes 3            three VMs, so pods spread across hosts and one node can fail
#   --machine-type           2 vCPU and 8 GB per node, room for autoscaling to 5 pods per service
#   --disk-size 30           30 GB boot disk per node instead of the 100 GB default
#   --release-channel        Google keeps the Kubernetes version patched
gcloud container clusters create studyhall \
  --zone "$ZONE" \
  --num-nodes 3 \
  --machine-type e2-standard-2 \
  --disk-size 30 \
  --release-channel regular

# Write the cluster's address and credentials into ~/.kube/config so kubectl talks to it.
gcloud container clusters get-credentials studyhall --zone "$ZONE"

# Show the three nodes; each should be Ready.
kubectl get nodes
