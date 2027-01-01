#!/usr/bin/env bash
# Installs Argo CD on the current cluster, then lets Argo CD install the rest
# from your GitHub repo. Safe to run again. Usage: bootstrap.sh <overlay>
set -euo pipefail
cd "$(dirname "$0")/.."
OVERLAY=${1:-local}
ARGOCD_VERSION=v3.6.7
[ -d "apps/llm-gateway/overlays/$OVERLAY" ] || { echo "No overlay called $OVERLAY"; exit 1; }

REPO_URL=$(git remote get-url origin 2>/dev/null | sed -E 's#^git@github.com:#https://github.com/#; s#^ssh://git@github.com/#https://github.com/#') || true
[ -n "$REPO_URL" ] || { echo "Push this repo to GitHub first: Argo CD installs from there."; exit 1; }
GIT_TERMINAL_PROMPT=0 git -c credential.helper= ls-remote --exit-code "$REPO_URL" refs/heads/main >/dev/null 2>&1 ||
  { echo "Can't read branch main of $REPO_URL without a login. Push it and make the repo public."; exit 1; }

echo "Cluster: $(kubectl config current-context)"
kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -
kubectl create namespace llm --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -n argocd --server-side --force-conflicts \
  -f "https://raw.githubusercontent.com/argoproj/argo-cd/$ARGOCD_VERSION/manifests/install.yaml" >/dev/null
kubectl -n argocd rollout status deploy/argocd-repo-server --timeout=10m
kubectl -n argocd rollout status statefulset/argocd-application-controller --timeout=10m

# Random secrets, created in the cluster only. Nothing secret goes in git.
if ! kubectl -n llm get secret llm-secrets >/dev/null 2>&1; then
  PG=$(openssl rand -hex 16)
  kubectl -n llm create secret generic llm-secrets \
    --from-literal=POSTGRES_PASSWORD="$PG" \
    --from-literal=DATABASE_URL="postgresql://litellm:$PG@postgres:5432/litellm" \
    --from-literal=LITELLM_MASTER_KEY="sk-$(openssl rand -hex 16)" \
    --from-literal=PROBE_KEY="sk-$(openssl rand -hex 16)"
fi

kubectl apply -f argocd/monitoring.yaml
echo "Waiting for the monitoring CRDs..."
for _ in $(seq 60); do
  kubectl get crd podmonitors.monitoring.coreos.com prometheusrules.monitoring.coreos.com >/dev/null 2>&1 && break
  sleep 5
done
kubectl wait --for=condition=Established --timeout=60s \
  crd/podmonitors.monitoring.coreos.com crd/prometheusrules.monitoring.coreos.com
sed "s#REPO_URL#$REPO_URL#; s#OVERLAY#$OVERLAY#" argocd/llm-gateway.yaml | kubectl apply -f -

echo "Waiting for the gateway (first run downloads large images)..."
for _ in $(seq 60); do kubectl -n llm get deploy/litellm deploy/probe >/dev/null 2>&1 && break; sleep 5; done
kubectl -n llm rollout status deploy/litellm --timeout=15m
kubectl -n llm rollout status deploy/probe --timeout=5m
echo "Done. Next: make status"
