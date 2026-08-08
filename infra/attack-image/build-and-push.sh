#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

log() { echo -e "${GREEN}==>${RESET} $*"; }
err() { echo -e "${RED}ERROR:${RESET} $*" >&2; exit 1; }

# --- Configuration ---

# OCIR format: <region-key>.ocir.io/<namespace>/<repo-name>
# e.g. fra.ocir.io/fr99prk2k0fz/ociguana/attack-shell
OCIR_REPO="${OCIR_REPO:-}"
TAG="${TAG:-latest}"

if [[ -z "$OCIR_REPO" ]]; then
    echo -e "${BOLD}OCIR Attack Image Builder${RESET}\n"
    echo "Set OCIR_REPO to your OCIR repository path."
    echo ""
    echo "Example:"
    echo "  export OCIR_REPO=fra.ocir.io/fr99prk2k0fz/ociguana/attack-shell"
    echo "  $0"
    echo ""
    echo "The repo must exist in OCIR (create it as PUBLIC via OCI Console)."
    echo ""

    # Try to derive from .ociguana.json
    CONFIG_FILE="$REPO_ROOT/.ociguana.json"
    if [[ -f "$CONFIG_FILE" ]]; then
        OCIR_PREFIX=$(python3 -c "import json; c=json.load(open('$CONFIG_FILE')); print(c.get('ocir_public_prefix',''))" 2>/dev/null || true)
        if [[ -n "$OCIR_PREFIX" ]]; then
            echo "Hint: found ocir_public_prefix in .ociguana.json:"
            echo "  export OCIR_REPO=${OCIR_PREFIX}/attack-shell"
        fi
    fi
    exit 1
fi

IMAGE="${OCIR_REPO}:${TAG}"

# --- Preflight ---

command -v docker >/dev/null || err "docker not found"

# --- Build ---

log "Building attack image..."

# Build for amd64 + arm64 (OCI instances may be either)
PLATFORMS="linux/amd64,linux/arm64"

if docker buildx inspect ociguana-builder >/dev/null 2>&1; then
    BUILDER="ociguana-builder"
else
    log "Creating buildx builder..."
    BUILDER=$(docker buildx create --name ociguana-builder --use)
fi

docker buildx build \
    --builder ociguana-builder \
    --platform "$PLATFORMS" \
    --tag "$IMAGE" \
    --push \
    "$SCRIPT_DIR"

log "Pushed: ${CYAN}${IMAGE}${RESET}"
echo ""
echo -e "  Pull with: ${CYAN}docker pull ${IMAGE}${RESET}"
echo -e "  OCIR repo should be ${BOLD}public${RESET} so challenge instances can pull without auth."
