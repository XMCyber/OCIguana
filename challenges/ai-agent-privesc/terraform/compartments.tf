locals {
  name_prefix = var.participant_name != "" ? "${var.participant_name}-" : ""
}

resource "oci_identity_compartment" "parent" {
  compartment_id = var.parent_compartment_ocid
  name           = "${local.name_prefix}ociguana-agent"
  description    = "OCIguana AI Agent scenario - parent compartment${var.participant_name != "" ? " (${var.participant_name})" : ""}"
  enable_delete  = true

  # Clean up policies dynamically created by the iam-helper function at runtime.
  # These are not Terraform-managed, so we must remove them before OCI allows
  # compartment deletion.
  provisioner "local-exec" {
    when    = destroy
    command = <<-EOT
      echo "Cleaning up dynamically-created policies in compartment ${self.id}..."
      POLICIES=$(oci iam policy list --compartment-id ${self.id} --all --query "data[?\"lifecycle-state\"=='ACTIVE'].id" --raw-output 2>/dev/null)
      for POLICY_ID in $(echo "$POLICIES" | python3 -c "import sys,json; [print(p) for p in json.load(sys.stdin)]" 2>/dev/null); do
        echo "Deleting policy: $POLICY_ID"
        oci iam policy delete --policy-id "$POLICY_ID" --force 2>/dev/null || true
      done
    EOT
  }

  timeouts {
    delete = "20m"
  }
}

resource "oci_identity_compartment" "app" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "ociguana-agent-app"
  description    = "AI Agent application compartment - compute, functions, RAG docs"
  enable_delete  = true

  timeouts {
    delete = "20m"
  }
}

resource "oci_identity_compartment" "secrets" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "ociguana-agent-secrets"
  description    = "Secrets compartment - contains the flag (escalation target)"
  enable_delete  = true

  timeouts {
    delete = "20m"
  }
}
