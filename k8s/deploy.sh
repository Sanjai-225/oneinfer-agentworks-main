#!/usr/bin/env bash
# Deploy AgentWorks to the OneInfer k3s cluster (where oneinfer-enterprise-be runs).
#
#   k8s/deploy.sh staging    [image-tag]   # https://agentworks-staging.oneinfer.ai  (namespace oneinfer-api-staging)
#   k8s/deploy.sh production [image-tag]   # https://agentworks.oneinfer.ai          (namespace oneinfer-production)
#
# image-tag defaults to the current commit's short sha. Images must already be pushed (k8s/build-push.sh).
# Secrets are created on the first deploy and never overwritten: agentworks-backend's CREDENTIALS_ENCRYPTION_KEY
# must never change. Set GEMINI_API_KEY in the environment on the first deploy to include it (optional).
set -euo pipefail

ENVIRONMENT=${1:?usage: k8s/deploy.sh staging|production [image-tag]}
TAG=${2:-$(git rev-parse --short=7 HEAD)}
REGISTRY=ghcr.io/oneinfer
# ONEINFER_API: the enterprise API whose console tokens this AgentWorks accepts.
# ONEINFER_APIS: the other consoles' APIs, "name=url,..." (oneinfer: the oneinfer.ai console, universal-llm-api-fe).
# CONSOLE: the console origin(s) whose <agentworks-app> calls this API (CORS). Production checks reject
# non-https origins in CORS_ORIGINS, so a local console (`next dev`, port 3000) is allowed by CONSOLE_REGEX.
case "$ENVIRONMENT" in
  staging)    NAMESPACE=oneinfer-api-staging; HOST=agentworks-staging.oneinfer.ai
              ONEINFER_API=https://enterprise-api-staging.oneinfer.ai
              ONEINFER_APIS=oneinfer=https://api.oneinfer.ai
              CONSOLE=https://oneinfer-enterprise.vercel.app; CONSOLE_REGEX='^http://localhost:3000$' ;;
  production) NAMESPACE=oneinfer-production;  HOST=agentworks.oneinfer.ai
              ONEINFER_API=https://enterprise-api.oneinfer.ai
              ONEINFER_APIS=oneinfer=https://api.oneinfer.ai
              CONSOLE=https://oneinfer-enterprise.vercel.app,https://oneinfer.ai; CONSOLE_REGEX='' ;;
  *) echo "unknown environment: $ENVIRONMENT" >&2; exit 1 ;;
esac
cd "$(dirname "$0")"

has_secret() { kubectl get secret "$1" -n "$NAMESPACE" >/dev/null 2>&1; }

if ! has_secret agentworks-postgres; then
  echo "creating secret agentworks-postgres"
  kubectl create secret generic agentworks-postgres -n "$NAMESPACE" \
    --from-literal=username=agentworks --from-literal=password="$(openssl rand -hex 24)"
fi
if ! has_secret agentworks-postgres-tls; then
  echo "creating secret agentworks-postgres-tls (self-signed, 10 years)"
  tmp=$(mktemp -d)
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=agentworks-postgres" \
    -keyout "$tmp/tls.key" -out "$tmp/tls.crt" 2>/dev/null
  kubectl create secret tls agentworks-postgres-tls -n "$NAMESPACE" --cert="$tmp/tls.crt" --key="$tmp/tls.key"
  rm -rf "$tmp"
fi
if ! has_secret agentworks-backend; then
  echo "creating secret agentworks-backend"
  args=(--from-literal=JWT_SECRET="$(openssl rand -base64 48 | tr -d '\n')"
        --from-literal=CREDENTIALS_ENCRYPTION_KEY="$(openssl rand 32 | base64 | tr '+/' '-_' | tr -d '\n')")
  [ -n "${GEMINI_API_KEY:-}" ] && args+=(--from-literal=GEMINI_API_KEY="$GEMINI_API_KEY")
  kubectl create secret generic agentworks-backend -n "$NAMESPACE" "${args[@]}"
fi

sed -e "s|__NAMESPACE__|$NAMESPACE|g" -e "s|__ENVIRONMENT__|$ENVIRONMENT|g" -e "s|__HOST__|$HOST|g" \
    -e "s|__BACKEND_IMAGE__|$REGISTRY/agentworks-backend:$TAG|g" \
    -e "s|__FRONTEND_IMAGE__|$REGISTRY/agentworks-frontend:$TAG|g" \
    -e "s|__ONEINFER_API_BASE_URL__|$ONEINFER_API|g" -e "s|__ONEINFER_APIS__|$ONEINFER_APIS|g" -e "s|__CONSOLE_ORIGINS__|$CONSOLE|g" -e "s|__CONSOLE_ORIGIN_REGEX__|$CONSOLE_REGEX|g" \
    agentworks.yaml | kubectl apply -f -

kubectl rollout status statefulset/agentworks-postgres -n "$NAMESPACE" --timeout=300s
kubectl rollout status deployment/agentworks-backend -n "$NAMESPACE" --timeout=600s
kubectl rollout status deployment/agentworks-frontend -n "$NAMESPACE" --timeout=300s
kubectl get pods,ingress -n "$NAMESPACE" -l 'app in (agentworks-postgres,agentworks-backend,agentworks-frontend)'
kubectl get ingress agentworks-ingress -n "$NAMESPACE"
echo "deployed $TAG to https://$HOST"
