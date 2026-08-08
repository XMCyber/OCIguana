#!/bin/bash
set -e

echo ""
echo "============================================"
echo "  OCIguana Workshop - First Time Setup"
echo "============================================"
echo ""

# Check for OCI config
OCI_CONFIG="${HOME}/.oci/config"
if [ ! -f "$OCI_CONFIG" ]; then
    echo "ERROR: OCI config not found at $OCI_CONFIG"
    echo ""
    echo "Please set up your OCI CLI configuration:"
    echo "  1. Log into the OCI Console"
    echo "  2. Click your profile icon (top-right) -> My Profile"
    echo "  3. Under 'API keys', click 'Add API Key'"
    echo "  4. Download the private key and save the config snippet"
    echo "  5. Place the config at ~/.oci/config and the key at ~/.oci/oci_api_key.pem"
    echo ""
    echo "Then restart the container."
    exit 1
fi

echo "Found OCI config at $OCI_CONFIG"
echo ""

# List available profiles
PROFILES=$(grep '^\[' "$OCI_CONFIG" | tr -d '[]')
PROFILE_COUNT=$(echo "$PROFILES" | wc -l | tr -d ' ')

if [ "$PROFILE_COUNT" -eq 1 ]; then
    SELECTED_PROFILE=$(echo "$PROFILES" | head -1)
    echo "Using OCI profile: $SELECTED_PROFILE"
else
    echo "Available OCI profiles:"
    i=1
    while IFS= read -r p; do
        echo "  $i) $p"
        i=$((i + 1))
    done <<< "$PROFILES"
    echo ""
    read -p "Select profile number [1]: " PROFILE_NUM
    PROFILE_NUM=${PROFILE_NUM:-1}
    SELECTED_PROFILE=$(echo "$PROFILES" | sed -n "${PROFILE_NUM}p")
    if [ -z "$SELECTED_PROFILE" ]; then
        SELECTED_PROFILE=$(echo "$PROFILES" | head -1)
    fi
    echo "Selected: $SELECTED_PROFILE"
fi
echo ""

# Extract tenancy and region from the profile
TENANCY_OCID=$(awk -v profile="[$SELECTED_PROFILE]" '
    $0 == profile { found=1; next }
    /^\[/ { found=0 }
    found && /^tenancy/ { split($0, a, "="); gsub(/[[:space:]]/, "", a[2]); print a[2] }
' "$OCI_CONFIG")

REGION=$(awk -v profile="[$SELECTED_PROFILE]" '
    $0 == profile { found=1; next }
    /^\[/ { found=0 }
    found && /^region/ { split($0, a, "="); gsub(/[[:space:]]/, "", a[2]); print a[2] }
' "$OCI_CONFIG")

if [ -z "$TENANCY_OCID" ]; then
    echo "ERROR: Could not find tenancy_ocid in profile [$SELECTED_PROFILE]"
    exit 1
fi

echo "Tenancy: $TENANCY_OCID"
echo "Region:  $REGION"
echo ""

# Ask for account tier
echo "What type of OCI account do you have?"
echo "  1) Free Trial (30 days, \$300 credits - recommended)"
echo "  2) Always Free (permanent, limited resources)"
echo "  3) Paid account"
read -p "Select [1]: " TIER_NUM
TIER_NUM=${TIER_NUM:-1}

case $TIER_NUM in
    1) ACCOUNT_TIER="free-trial" ;;
    2) ACCOUNT_TIER="always-free" ;;
    3) ACCOUNT_TIER="paid" ;;
    *) ACCOUNT_TIER="free-trial" ;;
esac

echo "Account tier: $ACCOUNT_TIER"
echo ""

# Use tenancy as parent compartment (simplest default)
PARENT_COMPARTMENT="$TENANCY_OCID"

# Write config
cat > /app/.ociguana.json << EOF
{
  "oci_profile": "$SELECTED_PROFILE",
  "tenancy_ocid": "$TENANCY_OCID",
  "region": "$REGION",
  "parent_compartment_ocid": "$PARENT_COMPARTMENT",
  "account_tier": "$ACCOUNT_TIER"
}
EOF

echo "Configuration saved."
echo ""

# Connectivity check
echo "Testing OCI connectivity..."
if oci iam region-subscription list --profile "$SELECTED_PROFILE" --output table 2>/dev/null | head -5; then
    echo ""
    echo "OCI connection successful!"
else
    echo ""
    echo "WARNING: Could not connect to OCI. Check your API key and config."
    echo "The workshop will still start, but deployments may fail."
fi

echo ""
echo "Setup complete!"
