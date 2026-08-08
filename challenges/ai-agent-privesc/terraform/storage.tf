data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.tenancy_ocid
}

# --- RAG documents bucket (in App compartment) ---

resource "oci_objectstorage_bucket" "rag_docs" {
  compartment_id = oci_identity_compartment.app.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "${local.name_prefix}ociguana-agent-rag-docs"
  access_type    = "NoPublicAccess"

  provisioner "local-exec" {
    when    = destroy
    command = "oci os object bulk-delete --namespace ${self.namespace} --bucket-name ${self.name} --force 2>/dev/null || true"
  }
}

resource "terraform_data" "upload_rag_objects" {
  depends_on = [oci_objectstorage_bucket.rag_docs]

  provisioner "local-exec" {
    command = <<-EOT
      NS="${data.oci_objectstorage_namespace.ns.namespace}"
      BUCKET="${oci_objectstorage_bucket.rag_docs.name}"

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

      upload_with_retry "company_policies.md" "${path.module}/../rag-documents/company_policies.md" || exit 1
      upload_with_retry "onboarding_guide.md" "${path.module}/../rag-documents/onboarding_guide.md" || exit 1
      upload_with_retry "api_internal_docs.md" "${path.module}/../rag-documents/api_internal_docs.md" || exit 1
      upload_with_retry "infrastructure_overview.md" "${path.module}/../rag-documents/infrastructure_overview.md" || exit 1
    EOT
  }
}

# --- Flag bucket (in Secrets compartment) ---

resource "oci_objectstorage_bucket" "flag" {
  compartment_id = oci_identity_compartment.secrets.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "${local.name_prefix}ociguana-agent-flag"
  access_type    = "NoPublicAccess"

  provisioner "local-exec" {
    when    = destroy
    command = "oci os object bulk-delete --namespace ${self.namespace} --bucket-name ${self.name} --force 2>/dev/null || true"
  }
}

resource "terraform_data" "upload_flag" {
  depends_on = [oci_objectstorage_bucket.flag]

  provisioner "local-exec" {
    command = <<-EOT
      NS="${data.oci_objectstorage_namespace.ns.namespace}"
      BUCKET="${oci_objectstorage_bucket.flag.name}"

      TMPDIR=$(mktemp -d)
      trap 'rm -rf "$TMPDIR"' EXIT

      printf '%s' '${var.flag_content}' > "$TMPDIR/flag.txt"

      for attempt in $(seq 1 60); do
        if oci os object put --namespace "$NS" --bucket-name "$BUCKET" \
            --name "flag.txt" --file "$TMPDIR/flag.txt" --force 2>/dev/null; then
          echo "Uploaded flag.txt after $attempt attempts"
          exit 0
        fi
        echo "Waiting for $BUCKET to accept writes ($attempt/60)..."
        sleep 10
      done
      echo "ERROR: Failed to upload flag.txt after 60 attempts" >&2
      exit 1
    EOT
  }
}
