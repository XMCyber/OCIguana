#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

log()  { echo -e "${GREEN}==>${RESET} $*"; }
err()  { echo -e "${RED}ERROR:${RESET} $*" >&2; exit 1; }

tf_output() {
    local raw
    raw=$(terraform output -raw "$1" 2>/dev/null) || return 1
    raw=$(printf '%s' "$raw" | sed $'s/\033\\[[0-9;]*[a-zA-Z]//g')
    if printf '%s' "$raw" | grep -qi "warning\|no outputs found"; then
        return 1
    fi
    raw=$(printf '%s' "$raw" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    [[ -n "$raw" ]] && printf '%s' "$raw" || return 1
}

echo -e "${BOLD}${RED}This will destroy ALL workshop infrastructure.${RESET}"
echo -e "  - Load balancer, server instance, VCN"
echo -e "  - Bootstrap compartments, dynamic group, tenancy policy"
echo -e "  - ${RED}All participant challenge deployments will be lost${RESET}"
echo ""
read -rp "Type 'destroy' to confirm: " confirm
[[ "$confirm" == "destroy" ]] || { echo "Aborted."; exit 0; }
echo ""

TFVARS_FILE="${SCRIPT_DIR}/deploy.auto.tfvars"

if [[ -f "$TFVARS_FILE" ]]; then
    eval "$(grep -E '^\s*(tenancy_ocid|region|oci_profile)\s*=' "$TFVARS_FILE" | sed 's/^[[:space:]]*//;s/[[:space:]]*=[[:space:]]*/=/')"
    oci_profile="${oci_profile:-DEFAULT}"
else
    err "No deploy.auto.tfvars found — was the infrastructure deployed with deploy.sh?"
fi

# Parse --profile flag
while [[ $# -gt 0 ]]; do
    case "$1" in
        --profile) oci_profile="$2"; shift 2 ;;
        --profile=*) oci_profile="${1#*=}"; shift ;;
        *) shift ;;
    esac
done

# --- Destroy server infra first ---

if [[ -d "$SCRIPT_DIR/server/.terraform" ]]; then
    log "Destroying server infrastructure..."
    cd "$SCRIPT_DIR/server"

    # Get compartment OCIDs from bootstrap if available
    MGMT_OCID=""
    WORKSHOP_OCID=""
    if [[ -d "$SCRIPT_DIR/bootstrap/.terraform" ]]; then
        MGMT_OCID=$(cd "$SCRIPT_DIR/bootstrap" && tf_output mgmt_compartment_ocid || true)
        WORKSHOP_OCID=$(cd "$SCRIPT_DIR/bootstrap" && tf_output workshop_compartment_ocid || true)
    fi

    # Empty the deploy bucket before Terraform tries to delete it
    DEPLOY_NAMESPACE=$(tf_output deploy_namespace || true)
    DEPLOY_BUCKET=$(tf_output deploy_bucket || true)
    # Fallback: resolve namespace from OCI CLI if output is empty
    if [[ -z "$DEPLOY_NAMESPACE" ]]; then
        DEPLOY_NAMESPACE=$(oci os ns get --profile "$oci_profile" --region "$region" --query 'data' --raw-output 2>/dev/null || true)
    fi
    DEPLOY_BUCKET="${DEPLOY_BUCKET:-ociguana-deploy}"

    empty_deploy_bucket() {
        [[ -z "$DEPLOY_NAMESPACE" ]] && return 0
        oci os object bulk-delete \
            --namespace "$DEPLOY_NAMESPACE" \
            --bucket-name "$DEPLOY_BUCKET" \
            --force \
            --profile "$oci_profile" \
            --region "$region" 2>/dev/null || true
    }

    log "Emptying bucket '$DEPLOY_BUCKET'..."
    empty_deploy_bucket

    # The server instance can still be mid-boot (cloud-init writing
    # deploy-status.log) when we terminate it, re-populating the bucket after
    # we emptied it but before Terraform gets around to deleting it — a race,
    # not a permanent block. Empty it again and retry on BucketNotEmpty.
    MAX_ATTEMPTS=5
    WAIT_SECONDS=15
    attempt=1
    while true; do
        set +e
        terraform destroy -input=false -auto-approve \
            -var-file="$TFVARS_FILE" \
            -var="mgmt_compartment_ocid=${MGMT_OCID:-placeholder}" \
            -var="workshop_compartment_ocid=${WORKSHOP_OCID:-placeholder}" 2>&1 | tee /tmp/tf-server-destroy.log
        TF_EXIT=${PIPESTATUS[0]}
        set -e

        [[ $TF_EXIT -eq 0 ]] && break

        if grep -q "BucketNotEmpty" /tmp/tf-server-destroy.log && [[ $attempt -lt $MAX_ATTEMPTS ]]; then
            log "Bucket received new writes after being emptied (likely cloud-init on the terminating instance) — emptying again and retrying in ${WAIT_SECONDS}s (attempt $((attempt + 1))/${MAX_ATTEMPTS})..."
            empty_deploy_bucket
            sleep "$WAIT_SECONDS"
            attempt=$((attempt + 1))
            continue
        fi

        rm -f /tmp/tf-server-destroy.log
        err "Server destroy failed. Check errors above."
    done
    rm -f /tmp/tf-server-destroy.log

    log "Server infrastructure destroyed."
    echo ""
else
    log "Server infra not initialized — skipping."
fi

# --- Destroy bootstrap ---

if [[ -d "$SCRIPT_DIR/bootstrap/.terraform" ]]; then
    log "Destroying bootstrap (compartments, policies)..."
    cd "$SCRIPT_DIR/bootstrap"

    # OCI compartment deletion is asynchronous: if the compartment still
    # contains untracked leftovers right after an instance is terminated
    # (e.g. console history captures, which Terraform doesn't manage and
    # which OCI takes a few minutes to reap), the delete work request fails
    # and the compartment reverts to ACTIVE. Terraform surfaces this as
    # "reported unexpected state: ACTIVE" and does not retry on its own —
    # but the leftovers clear up shortly after, so retrying usually succeeds.
    MAX_ATTEMPTS=6
    WAIT_SECONDS=30
    attempt=1
    while true; do
        set +e
        terraform destroy -input=false -auto-approve \
            -var="tenancy_ocid=$tenancy_ocid" \
            -var="region=$region" \
            -var="oci_profile=$oci_profile" 2>&1 | tee /tmp/tf-bootstrap-destroy.log
        TF_EXIT=${PIPESTATUS[0]}
        set -e

        [[ $TF_EXIT -eq 0 ]] && break

        if grep -q "Deleting non active compartment" /tmp/tf-bootstrap-destroy.log; then
            log "Compartments already being deleted by OCI — removing from state..."
            terraform state rm oci_identity_compartment.workshop 2>/dev/null || true
            terraform state rm oci_identity_compartment.mgmt 2>/dev/null || true
        elif grep -q "reported unexpected state: ACTIVE" /tmp/tf-bootstrap-destroy.log; then
            if [[ $attempt -ge $MAX_ATTEMPTS ]]; then
                rm -f /tmp/tf-bootstrap-destroy.log
                err "Bootstrap destroy failed after ${MAX_ATTEMPTS} attempts. OCI keeps rejecting the compartment delete — this usually means a leftover untracked resource (e.g. console history from a terminated instance) hasn't cleared yet. Wait a few minutes and re-run destroy.sh, or inspect: oci iam work-request list --compartment-id <mgmt_ocid>"
            fi
            log "Compartment delete rejected by OCI, likely a transient leftover (e.g. console history) — retrying in ${WAIT_SECONDS}s (attempt $((attempt + 1))/${MAX_ATTEMPTS})..."
            sleep "$WAIT_SECONDS"
        else
            rm -f /tmp/tf-bootstrap-destroy.log
            err "Bootstrap destroy failed. Check errors above."
        fi

        attempt=$((attempt + 1))
        if [[ $attempt -gt $MAX_ATTEMPTS ]]; then
            rm -f /tmp/tf-bootstrap-destroy.log
            err "Bootstrap destroy failed after ${MAX_ATTEMPTS} attempts. Check output above."
        fi
    done
    rm -f /tmp/tf-bootstrap-destroy.log

    log "Bootstrap destroyed."
    echo ""
else
    log "Bootstrap not initialized — skipping."
fi

echo -e "${BOLD}${GREEN}All infrastructure destroyed.${RESET}"
