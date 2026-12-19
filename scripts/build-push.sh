#!/bin/sh
# build all five images for GKE's x86 nodes and push them to Artifact Registry.
# Usage: sh scripts/build-push.sh v1              build and push all five images
#        sh scripts/build-push.sh v2 web          build and push only the listed images
set -eu

VERSION=${1:?give a version tag, e.g. v1}
shift
SERVICES=${*:-auth focus rooms stats web}    # the images to build; all five by default
REGISTRY=australia-southeast1-docker.pkg.dev/YOUR_PROJECT_ID/studyhall

# Your Mac has an ARM chip; GKE nodes are x86 (amd64). --platform linux/amd64
# builds x86 images, and --push uploads each one as soon as it's built.
for SERVICE in $SERVICES; do
  [ "$SERVICE" = web ] && continue      # web is built below, with its version badge
  docker buildx build --platform linux/amd64 \
    -f "services/$SERVICE/Dockerfile" \
    -t "$REGISTRY/$SERVICE:$VERSION" \
    --push .
done

# The web image carries the version in its UI badge, so v2 looks different from v1.
case " $SERVICES " in *" web "*)
docker buildx build --platform linux/amd64 \
  -f web/Dockerfile \
  --build-arg APP_VERSION="$VERSION" \
  -t "$REGISTRY/web:$VERSION" \
  --push . ;;
esac

# List what's now in the registry, to confirm every push landed.
gcloud artifacts docker images list "$REGISTRY" --include-tags
