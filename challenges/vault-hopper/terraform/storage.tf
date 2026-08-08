data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.tenancy_ocid
}

locals {
  # The `oci` CLI used by the object-upload/cleanup/KMS provisioners must
  # authenticate the same way the provider does. On the hosted server
  # (InstancePrincipal) there is no ~/.oci/config, so `--profile` alone isn't
  # enough -- without --auth the CLI looks for a config file and every call
  # fails with "Could not find config file".
  oci_cli_auth = var.auth_mode == "InstancePrincipal" ? "instance_principal" : (var.auth_mode == "SecurityToken" ? "security_token" : "api_key")
}

# --- Object Storage bucket for encrypted data ---

resource "oci_objectstorage_bucket" "encrypted_data" {
  compartment_id = oci_identity_compartment.secrets.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  # Bucket names must be unique across the whole namespace (unlike
  # compartments, which are already scoped per participant), so two
  # participants deploying concurrently collide on the same bucket name
  # without this prefix.
  name        = "${local.name_prefix}ociguana-fn-encrypted-data"
  access_type = "NoPublicAccess"
}

# --- KMS Keys (created in a shared, pre-existing vault -- see variables.tf) ---
# One shared vault backs every participant's keys instead of a vault per
# participant, since OCI caps the number of vaults per tenancy far below the
# number of keys per vault. A key's compartment_id is independent of its
# vault's compartment, so keys still live in this participant's own
# `secrets` compartment -- per-participant isolation and the policy-union
# lesson are unaffected. See infra/bootstrap/main.tf for the shared vault.

resource "oci_kms_key" "ops_key" {
  compartment_id = oci_identity_compartment.secrets.id
  display_name   = "${local.name_prefix}ociguana-ops-key"

  key_shape {
    algorithm = "AES"
    length    = 32
  }

  management_endpoint = var.shared_vault_management_endpoint
}

resource "oci_kms_key" "data_key" {
  compartment_id = oci_identity_compartment.secrets.id
  display_name   = "${local.name_prefix}ociguana-data-key"

  key_shape {
    algorithm = "AES"
    length    = 32
  }

  management_endpoint = var.shared_vault_management_endpoint
}

# --- Encrypt the flag with key-B (data_key) and upload to bucket ---

resource "terraform_data" "upload_encrypted_flag" {
  depends_on = [oci_objectstorage_bucket.encrypted_data, oci_kms_key.data_key]

  provisioner "local-exec" {
    command = <<-EOT
      OCI="oci --profile ${var.oci_cli_profile} --auth ${local.oci_cli_auth}"
      NS="${data.oci_objectstorage_namespace.ns.namespace}"
      BUCKET="${oci_objectstorage_bucket.encrypted_data.name}"
      KEY_ID="${oci_kms_key.data_key.id}"
      CRYPTO_ENDPOINT="${var.shared_vault_crypto_endpoint}"

      TMPDIR=$(mktemp -d)
      trap 'rm -rf "$TMPDIR"' EXIT

      # Encrypt the flag using key-B (data key)
      PLAINTEXT_B64=$(printf '%s' "${var.flag_content}" | base64)

      for attempt in $(seq 1 60); do
        ENCRYPT_RESULT=$($OCI kms crypto encrypt \
          --key-id "$KEY_ID" \
          --plaintext "$PLAINTEXT_B64" \
          --endpoint "$CRYPTO_ENDPOINT" \
          --query 'data.ciphertext' --raw-output 2>/dev/null) && break
        echo "Waiting for KMS key to be available ($attempt/60)..."
        sleep 10
      done

      if [ -z "$ENCRYPT_RESULT" ]; then
        echo "ERROR: Failed to encrypt flag" >&2
        exit 1
      fi

      # Write the ciphertext to a file
      printf '%s' "$ENCRYPT_RESULT" > "$TMPDIR/flag.enc"

      # Write a README with context clues
      cat > "$TMPDIR/README.txt" << READMEEOF
Encrypted Data Archive
======================
This bucket contains encrypted operational backups.

Encryption keys:
  - Operations key (daily backups): ${oci_kms_key.ops_key.id}
  - Data key (archive encryption): ${oci_kms_key.data_key.id}

Vault crypto endpoint: ${var.shared_vault_crypto_endpoint}

Security note: Function access is restricted to the operations key
per compartment security policy. The data key is reserved for
authorized admin-level decryption only.
READMEEOF

      # Upload both files
      for attempt in $(seq 1 60); do
        if $OCI os object put --namespace "$NS" --bucket-name "$BUCKET" \
            --name "flag.enc" --file "$TMPDIR/flag.enc" --force 2>/dev/null; then
          echo "Uploaded flag.enc after $attempt attempts"
          break
        fi
        echo "Waiting for bucket to accept writes ($attempt/60)..."
        sleep 10
      done

      $OCI os object put --namespace "$NS" --bucket-name "$BUCKET" \
          --name "README.txt" --file "$TMPDIR/README.txt" --force
    EOT
  }
}

# --- OCI Logging for Function Logs ---

resource "oci_logging_log_group" "function_logs" {
  compartment_id = oci_identity_compartment.app.id
  display_name   = "ociguana-function-logs"
  description    = "Log group for data processing function logs"
}

resource "oci_logging_log" "function_invocations" {
  display_name = "function-invocation-logs"
  log_group_id = oci_logging_log_group.function_logs.id
  log_type     = "SERVICE"

  configuration {
    source {
      category    = "invoke"
      resource    = oci_functions_application.proxy_app.id
      service     = "functions"
      source_type = "OCISERVICE"
    }

    compartment_id = oci_identity_compartment.app.id
  }

  is_enabled         = true
  retention_duration = 30
}

resource "terraform_data" "cleanup_bucket" {
  input = {
    namespace   = data.oci_objectstorage_namespace.ns.namespace
    bucket      = oci_objectstorage_bucket.encrypted_data.name
    oci_profile = var.oci_cli_profile
    # Destroy provisioners may only reference self, so carry the CLI auth here.
    oci_auth = local.oci_cli_auth
  }

  provisioner "local-exec" {
    when    = destroy
    command = "oci --profile ${self.output.oci_profile} --auth ${self.output.oci_auth} os object bulk-delete --namespace ${self.output.namespace} --bucket-name ${self.output.bucket} --force 2>/dev/null || true"
  }
}
