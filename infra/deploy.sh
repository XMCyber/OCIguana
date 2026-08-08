#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

log()  { echo -e "${GREEN}==>${RESET} $*"; }
err()  { echo -e "${RED}ERROR:${RESET} $*" >&2; exit 1; }
ask()  { local v; read -rp "$(echo -e "${CYAN}?${RESET} $1: ")" v; echo "$v"; }
ask_secret() { local v; read -srp "$(echo -e "${CYAN}?${RESET} $1: ")" v; echo >&2; echo "$v"; }

# Get a terraform output, stripping ANSI codes and warning messages
tf_output() {
    local raw
    raw=$(terraform output -raw "$1" 2>/dev/null) || return 1
    # Strip ANSI escape sequences
    raw=$(printf '%s' "$raw" | sed $'s/\033\\[[0-9;]*[a-zA-Z]//g')
    # If it contains terraform warning text, the output is invalid
    if printf '%s' "$raw" | grep -qi "warning\|no outputs found"; then
        return 1
    fi
    # Trim leading/trailing whitespace only
    raw=$(printf '%s' "$raw" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    [[ -n "$raw" ]] && printf '%s' "$raw" || return 1
}

# Upload an object, retrying on BucketNotFound — a freshly-created bucket can
# take a short while to propagate to the Object Storage data plane, so the
# very first upload right after `terraform apply` can 404 even though the
# bucket exists.
upload_object_with_retry() {
    local namespace="$1" bucket="$2" name="$3" file="$4" profile="$5" region="$6"
    local max_attempts=12 wait_seconds=20 attempt=1 out
    while true; do
        if out=$(oci os object put \
            --namespace "$namespace" \
            --bucket-name "$bucket" \
            --name "$name" \
            --file "$file" \
            --force \
            --profile "$profile" \
            --region "$region" 2>&1); then
            return 0
        fi
        if [[ $attempt -ge $max_attempts ]] || ! grep -q "BucketNotFound" <<< "$out"; then
            echo "$out" >&2
            return 1
        fi
        log "Bucket not yet visible to Object Storage (attempt ${attempt}/${max_attempts}) — retrying in ${wait_seconds}s..."
        sleep "$wait_seconds"
        attempt=$((attempt + 1))
    done
}

# --- Parse flags ---

OCI_PROFILE_FLAG=""
SYNC_ONLY=false
LOGS_MODE=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --profile) OCI_PROFILE_FLAG="$2"; shift 2 ;;
        --profile=*) OCI_PROFILE_FLAG="${1#*=}"; shift ;;
        --sync) SYNC_ONLY=true; shift ;;
        --logs) LOGS_MODE=true; shift ;;
        *) err "Unknown flag: $1\nUsage: $0 [--profile <profile>] [--sync] [--logs]" ;;
    esac
done

# --- Preflight checks ---

command -v terraform >/dev/null || err "terraform not found. Install: https://developer.hashicorp.com/terraform/install"
command -v oci >/dev/null || err "OCI CLI not found. Install: https://docs.oracle.com/en-us/iaas/Content/API/SDKDocs/cliinstall.htm"

refresh_session() {
    local profile="$1"
    # Check if this profile uses security_token_file (session auth)
    if grep -A5 "^\[$profile\]" ~/.oci/config 2>/dev/null | grep -q "security_token_file"; then
        if ! oci session validate --profile "$profile" 2>/dev/null; then
            log "Session token expired, refreshing..."
            oci session refresh --profile "$profile" || err "Session refresh failed. Run: oci session authenticate --profile $profile"
        fi
    fi
    # APIKey profiles don't need refresh
}

# --- Collect inputs (or read from env/tfvars) ---

TFVARS_FILE="${SCRIPT_DIR}/deploy.auto.tfvars"

if [[ -f "$TFVARS_FILE" ]]; then
    log "Found existing ${TFVARS_FILE##*/} — reusing saved values."
    log "Delete it to reconfigure."
    echo ""
else
    log "First-time setup — collecting configuration.\n"

    TENANCY_OCID=$(ask "Tenancy OCID")
    REGION=$(ask "OCI Region [eu-frankfurt-1]")
    REGION="${REGION:-eu-frankfurt-1}"
    if [[ -z "$OCI_PROFILE_FLAG" ]]; then
        OCI_PROFILE_FLAG=$(ask "OCI config profile [DEFAULT]")
        OCI_PROFILE_FLAG="${OCI_PROFILE_FLAG:-DEFAULT}"
    fi
    ADMIN_PASSPHRASE=$(ask_secret "Admin passphrase for the workshop UI")

    cat > "$TFVARS_FILE" <<EOF
tenancy_ocid        = "$TENANCY_OCID"
region              = "$REGION"
oci_profile         = "$OCI_PROFILE_FLAG"
admin_passphrase    = "$ADMIN_PASSPHRASE"
EOF
    chmod 600 "$TFVARS_FILE"
    log "Saved to ${TFVARS_FILE##*/} (chmod 600)\n"
fi

# Parse values back out for use in this script
eval "$(grep -E '^\s*(tenancy_ocid|region|oci_profile)\s*=' "$TFVARS_FILE" | sed 's/^[[:space:]]*//;s/[[:space:]]*=[[:space:]]*/=/')"
oci_profile="${oci_profile:-DEFAULT}"

# CLI flag overrides saved value
if [[ -n "$OCI_PROFILE_FLAG" ]]; then
    oci_profile="$OCI_PROFILE_FLAG"
fi

# Ensure session token is valid
refresh_session "$oci_profile"

# --- Logs mode: poll deploy-status.log from the bucket ---

if [[ "$LOGS_MODE" == true ]]; then
    cd "$SCRIPT_DIR/server"
    if [[ ! -f terraform.tfstate ]] || ! tf_output deploy_bucket &>/dev/null; then
        err "Server not deployed yet. Run a full deploy first."
    fi
    DEPLOY_BUCKET=$(tf_output deploy_bucket) || err "Cannot read deploy_bucket from terraform state"
    DEPLOY_NAMESPACE=$(tf_output deploy_namespace) || err "Cannot read deploy_namespace from terraform state"

    log "Streaming deploy logs (Ctrl+C to stop)..."
    echo "  Logs appear once OCI CLI installs on the server (~2 min)"
    echo ""
    TMP_LOG="/tmp/ociguana-deploy-status.log"
    LAST_BYTES=0
    while true; do
        rm -f "$TMP_LOG"
        if oci os object get \
            --namespace "$DEPLOY_NAMESPACE" \
            --bucket-name "$DEPLOY_BUCKET" \
            --name "deploy-status.log" \
            --file "$TMP_LOG" \
            --profile "$oci_profile" \
            --region "$region" &>/dev/null; then

            CURRENT_BYTES=$(wc -c < "$TMP_LOG")
            if [[ "$CURRENT_BYTES" -gt "$LAST_BYTES" ]]; then
                # Print only the new bytes
                dd if="$TMP_LOG" bs=1 skip="$LAST_BYTES" 2>/dev/null
                LAST_BYTES=$CURRENT_BYTES
            fi
            if grep -q "READY" "$TMP_LOG"; then
                echo ""
                log "Server is ready!"
                rm -f "$TMP_LOG"
                exit 0
            fi
            if grep -q "FAILED" "$TMP_LOG"; then
                echo ""
                err "Deployment failed. Full log printed above."
            fi
        else
            echo -n "."
        fi
        sleep 5
    done
fi

# --- Sync-only mode: just upload code and restart ---

if [[ "$SYNC_ONLY" == true ]]; then
    log "Syncing code to server..."

    cd "$SCRIPT_DIR/server"
    if [[ ! -f terraform.tfstate ]] || ! tf_output deploy_bucket &>/dev/null; then
        err "Server not deployed yet. Run a full deploy first: $0 --profile $oci_profile"
    fi
    DEPLOY_BUCKET=$(tf_output deploy_bucket) || err "Cannot read deploy_bucket from terraform state"
    DEPLOY_NAMESPACE=$(tf_output deploy_namespace) || err "Cannot read deploy_namespace from terraform state"

    BUNDLE="/tmp/ociguana-latest.tar.gz"
    tar czf "$BUNDLE" -C "$REPO_ROOT" \
        --exclude='.git' \
        --exclude='.terraform' \
        --exclude='*.tfstate*' \
        --exclude='infra/server/ociguana-server-ssh.pem' \
        --exclude='infra/deploy.auto.tfvars' \
        --exclude='__pycache__' \
        --exclude='.claude' \
        .

    # Capture the current deploy-status.log size so we only react to lines the
    # server writes *after* this upload (the log is cumulative across deploys).
    STATUS_LOG="/tmp/ociguana-sync-status.log"
    rm -f "$STATUS_LOG"
    BASELINE=0
    if oci os object get \
        --namespace "$DEPLOY_NAMESPACE" \
        --bucket-name "$DEPLOY_BUCKET" \
        --name "deploy-status.log" \
        --file "$STATUS_LOG" \
        --profile "$oci_profile" \
        --region "$region" &>/dev/null; then
        BASELINE=$(wc -c < "$STATUS_LOG")
    fi

    upload_object_with_retry "$DEPLOY_NAMESPACE" "$DEPLOY_BUCKET" "ociguana-latest.tar.gz" "$BUNDLE" "$oci_profile" "$region" \
        || err "Failed to upload code bundle"
    rm -f "$BUNDLE"

    log "Code uploaded. The server auto-redeploys within ~30s — waiting for confirmation..."
    echo "  (Ctrl+C is safe: the redeploy still completes on the server.)"
    echo ""

    DEADLINE=$((SECONDS + 240))
    LAST_BYTES=$BASELINE
    while true; do
        rm -f "$STATUS_LOG"
        if oci os object get \
            --namespace "$DEPLOY_NAMESPACE" \
            --bucket-name "$DEPLOY_BUCKET" \
            --name "deploy-status.log" \
            --file "$STATUS_LOG" \
            --profile "$oci_profile" \
            --region "$region" &>/dev/null; then

            CURRENT_BYTES=$(wc -c < "$STATUS_LOG")
            if [[ "$CURRENT_BYTES" -gt "$LAST_BYTES" ]]; then
                dd if="$STATUS_LOG" bs=1 skip="$LAST_BYTES" 2>/dev/null
                LAST_BYTES=$CURRENT_BYTES
            fi
            NEW=$(dd if="$STATUS_LOG" bs=1 skip="$BASELINE" 2>/dev/null)
            if grep -q "REDEPLOY_OK" <<< "$NEW"; then
                echo ""
                log "Server redeployed the new code."
                rm -f "$STATUS_LOG"
                exit 0
            fi
            if grep -q "REDEPLOY_FAILED" <<< "$NEW"; then
                echo ""
                rm -f "$STATUS_LOG"
                err "Server reported a failed redeploy. See the log above."
            fi
        else
            echo -n "."
        fi
        if [[ $SECONDS -ge $DEADLINE ]]; then
            echo ""
            log "No confirmation after 4 min. The watcher polls every 30s; check with: $0 --logs"
            exit 0
        fi
        sleep 5
    done
fi

# --- Phase 1: Bootstrap ---

log "Phase 1/3: Bootstrap (compartments, dynamic group, tenancy policy)"

# The shared vault is created/recovered manually once (vaults are
# quota-scarce), then its OCID recorded in .ociguana.json -- see
# infra/bootstrap/main.tf for why it's never Terraform-managed.
SHARED_VAULT_OCID_INPUT=""
if [[ -f "${REPO_ROOT}/.ociguana.json" ]]; then
    SHARED_VAULT_OCID_INPUT=$(python3 -c "import json; print(json.load(open('${REPO_ROOT}/.ociguana.json')).get('shared_vault_id',''))" 2>/dev/null || true)
fi
[[ -z "$SHARED_VAULT_OCID_INPUT" ]] && err "vault_hopper_shared_vault_ocid: no 'shared_vault_id' found in .ociguana.json. Create the shared KMS vault once (see infra/bootstrap/main.tf) and record its OCID there."

cd "$SCRIPT_DIR/bootstrap"
terraform init -input=false > /dev/null

terraform apply -input=false -auto-approve \
    -var="tenancy_ocid=$tenancy_ocid" \
    -var="region=$region" \
    -var="oci_profile=$oci_profile" \
    -var="vault_hopper_shared_vault_ocid=$SHARED_VAULT_OCID_INPUT"

WORKSHOP_COMPARTMENT_OCID=$(tf_output workshop_compartment_ocid)
MGMT_COMPARTMENT_OCID=$(tf_output mgmt_compartment_ocid)
SHARED_VAULT_ID=$(tf_output shared_kms_vault_id || true)
SHARED_VAULT_MGMT_ENDPOINT=$(tf_output shared_kms_vault_management_endpoint || true)
SHARED_VAULT_CRYPTO_ENDPOINT=$(tf_output shared_kms_vault_crypto_endpoint || true)

log "Bootstrap complete."
echo "  Workshop compartment: $WORKSHOP_COMPARTMENT_OCID"
echo "  Mgmt compartment:     $MGMT_COMPARTMENT_OCID"
echo ""

# --- Phase 2: Server + LB ---

log "Phase 2/3: Server infrastructure (compute, VCN, load balancer, TLS)"

cd "$SCRIPT_DIR/server"
terraform init -input=false > /dev/null

terraform apply -input=false -auto-approve \
    -var-file="$TFVARS_FILE" \
    -var="mgmt_compartment_ocid=$MGMT_COMPARTMENT_OCID" \
    -var="workshop_compartment_ocid=$WORKSHOP_COMPARTMENT_OCID" \
    -var="shared_vault_id=$SHARED_VAULT_ID" \
    -var="shared_vault_management_endpoint=$SHARED_VAULT_MGMT_ENDPOINT" \
    -var="shared_vault_crypto_endpoint=$SHARED_VAULT_CRYPTO_ENDPOINT"

SERVER_INSTANCE_OCID=$(tf_output server_instance_ocid)
LB_PUBLIC_IP=$(tf_output lb_public_ip)
WORKSHOP_URL=$(tf_output workshop_url)
DEPLOY_BUCKET=$(tf_output deploy_bucket)
DEPLOY_NAMESPACE=$(tf_output deploy_namespace)

log "Server infrastructure complete."
echo "  Instance OCID:  $SERVER_INSTANCE_OCID"
echo "  LB public IP:   $LB_PUBLIC_IP"
echo ""

# --- Phase 3: Upload code to Object Storage ---

log "Phase 3/3: Uploading code bundle to Object Storage"

BUNDLE="/tmp/ociguana-latest.tar.gz"
tar czf "$BUNDLE" -C "$REPO_ROOT" \
    --exclude='.git' \
    --exclude='.terraform' \
    --exclude='*.tfstate*' \
    --exclude='infra/server/ociguana-server-ssh.pem' \
    --exclude='infra/deploy.auto.tfvars' \
    --exclude='__pycache__' \
    --exclude='.claude' \
    .

upload_object_with_retry "$DEPLOY_NAMESPACE" "$DEPLOY_BUCKET" "ociguana-latest.tar.gz" "$BUNDLE" "$oci_profile" "$region" \
    || err "Failed to upload code bundle"

rm -f "$BUNDLE"
log "Code bundle uploaded."
echo ""

# Phase 4 removed — compartment-based dynamic group is sufficient
# (only one instance exists in ociguana-mgmt compartment)

# --- Done ---

echo -e "${BOLD}${GREEN}Deployment complete!${RESET}"
echo ""
echo -e "  Load Balancer IP:  ${CYAN}$LB_PUBLIC_IP${RESET}"
echo -e "  Workshop URL:      ${CYAN}$WORKSHOP_URL${RESET}"
echo ""
echo -e "  ${BOLD}Next steps:${RESET}"
echo -e "  1. Wait for cloud-init to finish (~3-5 min), then health check goes green"
echo -e "  2. Open the workshop URL (accept the self-signed cert warning)"
echo -e "  3. Log in as admin with your passphrase"
echo ""
echo -e "  To SSH to the server (via OCI Cloud Shell or bastion):"
echo -e "  ${CYAN}$(cd "$SCRIPT_DIR/server" && tf_output ssh_command)${RESET}"
echo ""
echo -e "  To tear everything down:"
echo -e "  ${CYAN}$SCRIPT_DIR/destroy.sh${RESET}"
