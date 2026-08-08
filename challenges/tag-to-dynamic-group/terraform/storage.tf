data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.tenancy_ocid
}

locals {
  # The `oci` CLI used by the object-upload/cleanup provisioners must authenticate
  # the same way the provider does. On the hosted server (InstancePrincipal) there
  # is no ~/.oci/config, so the CLI must be told to use instance principals;
  # otherwise `oci os object put` fails with "Could not find config file" and the
  # upload retry loop burns ~10 minutes before failing the whole apply.
  oci_cli_auth = var.auth_mode == "InstancePrincipal" ? "instance_principal" : (var.auth_mode == "SecurityToken" ? "security_token" : "api_key")
}

# --- dev-data bucket (accessible by dev dynamic group) ---

resource "oci_objectstorage_bucket" "dev_data" {
  compartment_id = oci_identity_compartment.tag_privesc.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "${local.name_prefix}ociguana-tag-privesc-dev-data"
  access_type    = "NoPublicAccess"
}

resource "terraform_data" "upload_dev_objects" {
  depends_on = [oci_objectstorage_bucket.dev_data]

  input = {
    namespace = data.oci_objectstorage_namespace.ns.namespace
    bucket    = oci_objectstorage_bucket.dev_data.name
  }

  provisioner "local-exec" {
    command = <<-EOT
      NS="${data.oci_objectstorage_namespace.ns.namespace}"
      BUCKET="${oci_objectstorage_bucket.dev_data.name}"

      upload_with_retry() {
        local object_name="$1"
        local file_path="$2"
        for attempt in $(seq 1 60); do
          if oci os object put --namespace "$NS" --bucket-name "$BUCKET" \
              --name "$object_name" --file "$file_path" --force 2>/dev/null; then
            echo "Uploaded $object_name after $attempt attempts"
            return 0
          fi
          echo "Waiting for $BUCKET to accept writes ($attempt/60)..."
          sleep 10
        done
        echo "ERROR: Failed to upload $object_name after 60 attempts" >&2
        return 1
      }

      TMPDIR=$(mktemp -d)
      trap 'rm -rf "$TMPDIR"' EXIT

      echo "This is the dev-data bucket. The flag is not here. Look for the prod-secrets bucket." > "$TMPDIR/readme.txt"

      cat > "$TMPDIR/pets.json" << 'JSONEOF'
      ${jsonencode({
        "MC-001" = { name = "Biscuit", species = "Dog", breed = "Golden Retriever", owner = "Alice Chen", status = "active" }
        "MC-002" = { name = "Whiskers", species = "Cat", breed = "Maine Coon", owner = "Bob Martinez", status = "active" }
        "MC-003" = { name = "Thunder", species = "Horse", breed = "Thoroughbred", owner = "Carol Davis", status = "active" }
        "MC-004" = { name = "Patches", species = "Rabbit", breed = "Holland Lop", owner = "Dave Wilson", status = "lost" }
        "MC-005" = { name = "Scales", species = "Lizard", breed = "Bearded Dragon", owner = "Eve Thompson", status = "active" }
      })}
      JSONEOF

      upload_with_retry "readme.txt" "$TMPDIR/readme.txt" || exit 1
      upload_with_retry "pets.json" "$TMPDIR/pets.json" || exit 1
    EOT

    environment = {
      OCI_CLI_AUTH    = local.oci_cli_auth
      OCI_CLI_PROFILE = var.oci_cli_profile
    }
  }
}

resource "terraform_data" "cleanup_dev_bucket" {
  input = {
    namespace = data.oci_objectstorage_namespace.ns.namespace
    bucket    = oci_objectstorage_bucket.dev_data.name
    # Destroy provisioners may only reference self, so carry the CLI auth here.
    cli_auth    = local.oci_cli_auth
    cli_profile = var.oci_cli_profile
  }

  provisioner "local-exec" {
    when    = destroy
    command = "oci os object bulk-delete --namespace ${self.output.namespace} --bucket-name ${self.output.bucket} --force 2>/dev/null || true"
    environment = {
      OCI_CLI_AUTH    = self.output.cli_auth
      OCI_CLI_PROFILE = self.output.cli_profile
    }
  }
}

# --- prod-secrets bucket (accessible by prod dynamic group) ---

resource "oci_objectstorage_bucket" "prod_secrets" {
  compartment_id = oci_identity_compartment.tag_privesc.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "${local.name_prefix}ociguana-tag-privesc-prod-secrets"
  access_type    = "NoPublicAccess"
}

resource "terraform_data" "upload_prod_objects" {
  depends_on = [oci_objectstorage_bucket.prod_secrets]

  input = {
    namespace = data.oci_objectstorage_namespace.ns.namespace
    bucket    = oci_objectstorage_bucket.prod_secrets.name
  }

  provisioner "local-exec" {
    command = <<-EOT
      NS="${data.oci_objectstorage_namespace.ns.namespace}"
      BUCKET="${oci_objectstorage_bucket.prod_secrets.name}"

      upload_with_retry() {
        local object_name="$1"
        local file_path="$2"
        for attempt in $(seq 1 60); do
          if oci os object put --namespace "$NS" --bucket-name "$BUCKET" \
              --name "$object_name" --file "$file_path" --force 2>/dev/null; then
            echo "Uploaded $object_name after $attempt attempts"
            return 0
          fi
          echo "Waiting for $BUCKET to accept writes ($attempt/60)..."
          sleep 10
        done
        echo "ERROR: Failed to upload $object_name after 60 attempts" >&2
        return 1
      }

      TMPDIR=$(mktemp -d)
      trap 'rm -rf "$TMPDIR"' EXIT

      printf '%s' '${var.flag_content}' > "$TMPDIR/flag.txt"

      cat > "$TMPDIR/pets.json" << 'JSONEOF'
      ${jsonencode({
        "MC-001" = { name = "Biscuit", species = "Dog", breed = "Golden Retriever", owner = "Alice Chen", status = "active" }
        "MC-002" = { name = "Whiskers", species = "Cat", breed = "Maine Coon", owner = "Bob Martinez", status = "active" }
        "MC-003" = { name = "Thunder", species = "Horse", breed = "Thoroughbred", owner = "Carol Davis", status = "active" }
        "MC-004" = { name = "Patches", species = "Rabbit", breed = "Holland Lop", owner = "Dave Wilson", status = "lost" }
        "MC-005" = { name = "Scales", species = "Lizard", breed = "Bearded Dragon", owner = "Eve Thompson", status = "active" }
        "MC-006" = { name = "Shadow", species = "Dog", breed = "German Shepherd", owner = "Frank Johnson", status = "active" }
        "MC-007" = { name = "Fluffy", species = "Cat", breed = "Persian", owner = "Grace Lee", status = "active" }
        "MC-008" = { name = "Apollo", species = "Horse", breed = "Arabian", owner = "Henry Kim", status = "active" }
        "MC-009" = { name = "Thumper", species = "Rabbit", breed = "Mini Rex", owner = "Iris Chen", status = "active" }
        "MC-010" = { name = "Rex", species = "Dog", breed = "Labrador Retriever", owner = "Jack Wang", status = "active" }
      })}
      JSONEOF

      upload_with_retry "flag.txt" "$TMPDIR/flag.txt" || exit 1
      upload_with_retry "pets.json" "$TMPDIR/pets.json" || exit 1
    EOT

    environment = {
      OCI_CLI_AUTH    = local.oci_cli_auth
      OCI_CLI_PROFILE = var.oci_cli_profile
    }
  }
}

resource "terraform_data" "cleanup_prod_bucket" {
  input = {
    namespace = data.oci_objectstorage_namespace.ns.namespace
    bucket    = oci_objectstorage_bucket.prod_secrets.name
    # Destroy provisioners may only reference self, so carry the CLI auth here.
    cli_auth    = local.oci_cli_auth
    cli_profile = var.oci_cli_profile
  }

  provisioner "local-exec" {
    when    = destroy
    command = "oci os object bulk-delete --namespace ${self.output.namespace} --bucket-name ${self.output.bucket} --force 2>/dev/null || true"
    environment = {
      OCI_CLI_AUTH    = self.output.cli_auth
      OCI_CLI_PROFILE = self.output.cli_profile
    }
  }
}
