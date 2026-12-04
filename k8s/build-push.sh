#!/usr/bin/env bash
# Build both AgentWorks images for the cluster (linux/amd64) and push them to ghcr.io/oneinfer.
#   k8s/build-push.sh [image-tag]     # tag defaults to the current commit's short sha
# Needs `docker login ghcr.io` with write:packages on the oneinfer org.
set -euo pipefail
TAG=${1:-$(git rev-parse --short=7 HEAD)}
REGISTRY=ghcr.io/oneinfer
SOURCE=https://github.com/oneinfer/oneinfer-agentworks
cd "$(dirname "$0")/.."
for part in backend frontend; do
  docker buildx build --platform linux/amd64 --push \
    --label org.opencontainers.image.source="$SOURCE" \
    -t "$REGISTRY/agentworks-$part:$TAG" -t "$REGISTRY/agentworks-$part:latest" "$part"
done
echo "pushed $REGISTRY/agentworks-{backend,frontend}:$TAG"
