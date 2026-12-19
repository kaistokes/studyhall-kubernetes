#!/bin/sh
# prepare the GCP project to hold Studyhall's images.
# Usage: sh scripts/gcp-setup.sh
set -eu

PROJECT_ID=YOUR_PROJECT_ID   # your Google Cloud project, with billing enabled
REGION=australia-southeast1           # Sydney, the same region as the cluster

# Point every later gcloud command at your project.
gcloud config set project "$PROJECT_ID"

# Turn on the two APIs this project needs: Kubernetes Engine and Artifact Registry.
gcloud services enable container.googleapis.com artifactregistry.googleapis.com

# Create a private Docker repository named "studyhall" in Sydney.
# Images pushed here are pulled by the GKE nodes in the same project.
gcloud artifacts repositories create studyhall \
  --repository-format=docker \
  --location="$REGION" \
  --description="Studyhall container images"

# Let your Mac's Docker log in to that registry with your gcloud credentials.
gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet
