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

# ---------- prod bucket ----------

resource "oci_objectstorage_bucket" "prod" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "${local.name_prefix}bucket-petting-zoo-prod"
  access_type    = "NoPublicAccess"
}

resource "terraform_data" "upload_prod_objects" {
  depends_on = [oci_objectstorage_bucket.prod]

  input = {
    namespace = data.oci_objectstorage_namespace.ns.namespace
    bucket    = oci_objectstorage_bucket.prod.name
  }

  provisioner "local-exec" {
    command = <<-EOT
      NS="${data.oci_objectstorage_namespace.ns.namespace}"
      BUCKET="${oci_objectstorage_bucket.prod.name}"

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

      upload_with_retry "flag.txt" "$TMPDIR/flag.txt" || exit 1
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
    bucket    = oci_objectstorage_bucket.prod.name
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

# ---------- dev bucket ----------

resource "oci_objectstorage_bucket" "dev" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "${local.name_prefix}bucket-petting-zoo-dev"
  access_type    = "NoPublicAccess"
}

resource "terraform_data" "upload_dev_objects" {
  depends_on = [oci_objectstorage_bucket.dev]

  input = {
    namespace = data.oci_objectstorage_namespace.ns.namespace
    bucket    = oci_objectstorage_bucket.dev.name
  }

  provisioner "local-exec" {
    command = <<-EOT
      NS="${data.oci_objectstorage_namespace.ns.namespace}"
      BUCKET="${oci_objectstorage_bucket.dev.name}"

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

      cat > "$TMPDIR/config.json" << 'JSONEOF'
      ${jsonencode({ environment = "dev", debug = true, version = "0.1.0" })}
      JSONEOF

      upload_with_retry "config.json" "$TMPDIR/config.json" || exit 1
    EOT

    environment = {
      OCI_CLI_AUTH    = local.oci_cli_auth
      OCI_CLI_PROFILE = var.oci_cli_profile
    }
  }
}

resource "terraform_data" "cleanup_dev_bucket" {
  input = {
    namespace   = data.oci_objectstorage_namespace.ns.namespace
    bucket      = oci_objectstorage_bucket.dev.name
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
