#!/bin/sh
# =============================================================================
# Studyhall: every command used to build, deploy, test and tear down the project
#
# This is a reference file, not a script to run top to bottom. Copy one command
# at a time into a terminal at the repo root. Each command has a comment that
# explains what it does and what each parameter means. The scripts in scripts/
# wrap the longer sequences and carry the same comments.
# =============================================================================

# Stop here if someone runs the file by mistake (exit 0 = leave without error).
echo "Reference file: copy the commands one at a time." ; exit 0


# -----------------------------------------------------------------------------
# 0. Run the whole app locally with Docker Compose
# -----------------------------------------------------------------------------

# Copy the example settings. .env holds the database password and token secret
# and is never committed (it is listed in .gitignore).
cp .env.example .env

# Build every image from its Dockerfile (--build) and start all seven containers
# in the background (-d = detached), as described in docker-compose.yml.
docker compose up -d --build

# Show each container, its state and its published port.
docker compose ps

# Create the demo users, a demo room and a week of focus history.
# exec runs a command inside the running stats container; -m runs app.seed as a module.
docker compose exec stats python -m app.seed

# The UI is now at http://localhost:8080 (the port nginx publishes locally).

# Stop every container and delete the database volume (-v), so the next
# "up" starts from an empty database and runs db/init again.
docker compose down -v


# -----------------------------------------------------------------------------
# 1. Prepare the Google Cloud project (once)
# -----------------------------------------------------------------------------

# Log in to Google Cloud with the account that owns the project.
gcloud auth login

# Make your project the default for every later gcloud command.
gcloud config set project YOUR_PROJECT_ID

# Show which billing account pays for the project (billingAccountName) and
# confirm billing is on (billingEnabled: true).
gcloud billing projects describe YOUR_PROJECT_ID

# Turn on the two APIs the project uses: Kubernetes Engine and Artifact Registry.
gcloud services enable container.googleapis.com artifactregistry.googleapis.com

# Create a private Docker image repository named studyhall.
#   --repository-format=docker   it stores container images
#   --location                   Sydney, the same region as the cluster
#   --description                a label shown in the Cloud Console
gcloud artifacts repositories create studyhall \
  --repository-format=docker \
  --location=australia-southeast1 \
  --description="Studyhall container images"

# Let Docker push to and pull from that registry with the gcloud login.
#   --quiet   skip the yes/no prompt
gcloud auth configure-docker australia-southeast1-docker.pkg.dev --quiet

# Install the plugin kubectl needs to log in to GKE clusters.
gcloud components install gke-gcloud-auth-plugin

# Set the project, enable the APIs, create the repository and configure Docker
# in one script (run once, after gcloud auth login).
sh scripts/gcp-setup.sh


# -----------------------------------------------------------------------------
# 2. Build the images and push them to Artifact Registry
# -----------------------------------------------------------------------------

# Build one service's image and push it in one step (repeat for focus, rooms, stats).
#   buildx build           Docker's builder, which can target another CPU type
#   --platform linux/amd64 GKE nodes are x86; the Mac is ARM, so build for x86
#   -f                     the Dockerfile to use
#   -t                     the image's full name in the registry, with tag v1
#   --push                 upload the image as soon as the build finishes
#   .                      build context is the repo root, so the Dockerfile can copy shared/
docker buildx build --platform linux/amd64 \
  -f services/auth/Dockerfile \
  -t australia-southeast1-docker.pkg.dev/YOUR_PROJECT_ID/studyhall/auth:v1 \
  --push .

# Build and push the web image; the version is baked into the UI badge.
#   buildx build                 Docker's builder, which can target another CPU type
#   --platform linux/amd64       GKE nodes are x86; the Mac is ARM, so build for x86
#   -f web/Dockerfile            the web image's Dockerfile
#   --build-arg APP_VERSION=v1   sets the badge text and colour (v1 teal, v2 amber)
#   -t                           the image's full name in the registry, with tag v1
#   --push                       upload the image as soon as the build finishes
#   .                            build context is the repo root, where web/ lives
docker buildx build --platform linux/amd64 \
  -f web/Dockerfile \
  --build-arg APP_VERSION=v1 \
  -t australia-southeast1-docker.pkg.dev/YOUR_PROJECT_ID/studyhall/web:v1 \
  --push .

# Build and push all five images with one tag (here v1).
sh scripts/build-push.sh v1

# Build and push only the web image as v2 (the amber version badge), for the rollout test.
sh scripts/build-push.sh v2 web

# List the images now stored in the registry (--include-tags adds each image's tags).
gcloud artifacts docker images list australia-southeast1-docker.pkg.dev/YOUR_PROJECT_ID/studyhall --include-tags


# -----------------------------------------------------------------------------
# 3. Create the GKE cluster (once)
# -----------------------------------------------------------------------------

# Create a Standard GKE cluster named studyhall.
#   --zone              one zone in Sydney: a zonal cluster's fee is covered by the GKE free tier
#   --num-nodes 3       three VMs, so replicas run on different hosts and one node can fail
#   --machine-type      e2-standard-2: 2 vCPU and 8 GB memory per node
#   --disk-size 30      a 30 GB boot disk per node instead of the 100 GB default
#   --release-channel   regular: Google keeps the Kubernetes version patched
gcloud container clusters create studyhall \
  --zone australia-southeast1-b \
  --num-nodes 3 \
  --machine-type e2-standard-2 \
  --disk-size 30 \
  --release-channel regular

# Write the cluster's address and login into ~/.kube/config so kubectl talks to it.
gcloud container clusters get-credentials studyhall --zone australia-southeast1-b

# List the nodes; all three should show STATUS Ready.
kubectl get nodes

# All of section 3 in one script.
sh scripts/cluster-create.sh


# -----------------------------------------------------------------------------
# 4. Deploy Studyhall to the cluster
# -----------------------------------------------------------------------------

# Create the studyhall namespace and the shared ConfigMap (-f = from this file).
kubectl apply -f k8s/00-namespace.yaml

# Turn .env into a Kubernetes Secret named studyhall-secrets.
#   -n studyhall              inside the studyhall namespace
#   --from-env-file=.env      every KEY=value line becomes a key in the Secret
#   --dry-run=client -o yaml  only print the Secret as YAML instead of creating it
#   | kubectl apply -f -      apply that YAML from standard input: creates it the
#                             first time, updates it on later runs
kubectl -n studyhall create secret generic studyhall-secrets \
  --from-env-file=.env --dry-run=client -o yaml | kubectl apply -f -

# Package the files in db/init as a ConfigMap that PostgreSQL mounts and runs
# on first start (same create-then-apply pattern as the Secret).
kubectl -n studyhall create configmap postgres-init \
  --from-file=db/init --dry-run=client -o yaml | kubectl apply -f -

# Create the data stores: PostgreSQL (StatefulSet with a 5 GiB disk) and Redis.
kubectl apply -f k8s/10-postgres.yaml -f k8s/11-redis.yaml

# Create the four API services: each is a Deployment with 2 replicas and a ClusterIP Service.
kubectl apply -f k8s/20-auth.yaml -f k8s/21-focus.yaml -f k8s/22-rooms.yaml -f k8s/23-stats.yaml

# Create the web Deployment and its LoadBalancer Service, which gets the external IP.
kubectl apply -f k8s/24-web.yaml

# Wait until a Deployment's pods all pass their readiness probes
# (deploy.sh repeats this for redis, auth, focus, rooms, stats and web).
#   --timeout=180s   give up after three minutes
kubectl -n studyhall rollout status deployment/auth --timeout=180s

# Wait until the PostgreSQL StatefulSet's pod (postgres-0) is ready.
kubectl -n studyhall rollout status statefulset/postgres --timeout=180s

# All of section 4 in one script, safe to re-run.
sh scripts/deploy.sh

# Show the web Service once: its type, cluster IP and EXTERNAL-IP.
kubectl -n studyhall get service web

# Watch the web Service until EXTERNAL-IP changes from <pending> to an address
# (-w = keep watching; Ctrl+C to stop).
kubectl -n studyhall get service web -w

# Create the demo users, room and history inside one stats pod.
#   exec deploy/stats   run in any pod of the stats Deployment
#   --                  everything after this is the command to run
kubectl -n studyhall exec deploy/stats -- python -m app.seed

# Every pod with its node (-o wide adds the NODE column).
kubectl -n studyhall get pods -o wide

# The disk claim PostgreSQL uses (persistent volume claim).
kubectl -n studyhall get pvc


# -----------------------------------------------------------------------------
# 5. Prove each behaviour: autoscaling, load balancing, failure, rollout
# -----------------------------------------------------------------------------

# Create the autoscalers (auth, focus, rooms, stats: 2 to 5 pods at 60% CPU)
# and the disruption budgets (keep at least 1 pod of each service during a drain).
kubectl apply -f k8s/30-autoscaling.yaml -f k8s/31-disruption-budgets.yaml

# Show each autoscaler's current CPU against its 60% target, and its replica count.
kubectl -n studyhall get hpa

# Start the load: a busybox Job running 8 parallel login loops for 5 minutes.
kubectl apply -f k8s/40-loadgen-job.yaml

# Watch the auth autoscaler react as CPU climbs (-w = keep watching).
kubectl -n studyhall get hpa auth -w

# Remove the finished Job so the load can be started again.
kubectl -n studyhall delete job loadgen

# Scale web (which has no autoscaler) to 3 pods by hand, then back to 2.
kubectl -n studyhall scale deployment/web --replicas=3
kubectl -n studyhall scale deployment/web --replicas=2

# Show only the web pods (-l app=web selects by label) with their nodes.
kubectl -n studyhall get pods -l app=web -o wide

# Save the load balancer's external IP in a shell variable.
#   -o jsonpath=...   print one field of the Service: the first ingress IP
IP=$(kubectl -n studyhall get service web -o jsonpath='{.status.loadBalancer.ingress[0].ip}')

# Send ten requests and print which pod answered each one.
#   -s           silent: no progress bar
#   -o /dev/null throw the response body away
#   -D -         print the response headers
#   grep -i      keep only the X-Served-By header, ignoring case
for i in 1 2 3 4 5 6 7 8 9 10; do
  curl -s -o /dev/null -D - "http://$IP/api/auth/docs" | grep -i x-served-by
done

# Delete the first rooms pod (head -1 picks it from the list of names).
#   --wait=false   return at once instead of waiting for the pod to stop
kubectl -n studyhall delete $(kubectl -n studyhall get pods -l app=rooms -o name | head -1) --wait=false

# Watch the replacement rooms pod start and become Ready.
kubectl -n studyhall get pods -l app=rooms -w

# Show which nodes run postgres and redis, so a different node can be drained.
kubectl -n studyhall get pods -l 'app in (postgres,redis)' -o wide

# Evict every pod from one node, as if it were going down for maintenance.
#   --ignore-daemonsets      leave GKE's per-node system pods alone
#   --delete-emptydir-data   allow evicting pods that use temporary emptyDir storage
kubectl drain NODE_NAME --ignore-daemonsets --delete-emptydir-data

# Let the drained node accept pods again.
kubectl uncordon NODE_NAME

# Delete the database pod; the StatefulSet recreates postgres-0 with the same disk.
kubectl -n studyhall delete pod postgres-0

# Watch postgres-0 until it shows 1/1 Ready again.
kubectl -n studyhall get pods postgres-0 -w

# Roll out web v2: point the Deployment's web container at the v2 image.
kubectl -n studyhall set image deployment/web \
  web=australia-southeast1-docker.pkg.dev/YOUR_PROJECT_ID/studyhall/web:v2

# Record why this revision exists; rollout history shows it as CHANGE-CAUSE.
#   --overwrite   replace the annotation if an older one exists
kubectl -n studyhall annotate deployment/web kubernetes.io/change-cause="v2: amber version badge" --overwrite

# Wait until every web pod runs the new version.
kubectl -n studyhall rollout status deployment/web

# List the revisions Kubernetes kept for web.
kubectl -n studyhall rollout history deployment/web

# Roll back to the previous revision (v1).
kubectl -n studyhall rollout undo deployment/web


# -----------------------------------------------------------------------------
# 6. Day to day: stop and resume to save credit
# -----------------------------------------------------------------------------

# Remove the disruption budgets, then resize the node pool to 0 nodes.
# The cluster, the disk and the load balancer stay; node charges stop.
sh scripts/stop-for-the-day.sh

# The same steps one at a time. First delete the disruption budgets, which
# would otherwise block evicting the last pod of each service.
#   -f                    delete what this file defines
#   --ignore-not-found    no error if they are already gone
kubectl delete -f k8s/31-disruption-budgets.yaml --ignore-not-found

# Resize the cluster's only node pool to 0 nodes.
#   --zone        the cluster's zone
#   --num-nodes   number of nodes to keep
#   --quiet       skip the yes/no prompt
gcloud container clusters resize studyhall --zone australia-southeast1-b --num-nodes 0 --quiet

# Bring the three nodes back and re-apply the disruption budgets.
sh scripts/resume.sh

# The same steps one at a time. Grow the node pool back to 3 nodes; pods are
# rescheduled and PostgreSQL reattaches its disk.
gcloud container clusters resize studyhall --zone australia-southeast1-b --num-nodes 3 --quiet

# Reconnect kubectl to the cluster.
gcloud container clusters get-credentials studyhall --zone australia-southeast1-b

# Re-create the disruption budgets.
kubectl apply -f k8s/31-disruption-budgets.yaml

# Watch every pod in the namespace come back (-w = keep watching; Ctrl+C to stop).
kubectl -n studyhall get pods -w


# -----------------------------------------------------------------------------
# 7. Tear down
# -----------------------------------------------------------------------------

# Delete the namespace: this removes every pod, the LoadBalancer (and its
# forwarding rule) and the PostgreSQL disk claim (and its disk).
kubectl delete namespace studyhall

# Delete the cluster and its three nodes (--quiet skips the prompt).
gcloud container clusters delete studyhall --zone australia-southeast1-b --quiet

# Delete the image repository and every image in it.
gcloud artifacts repositories delete studyhall --location australia-southeast1 --quiet

# Check nothing billable is left: disks, load balancer rules and reserved IPs.
gcloud compute disks list
gcloud compute forwarding-rules list
gcloud compute addresses list
