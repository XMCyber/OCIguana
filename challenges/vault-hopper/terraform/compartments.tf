locals {
  name_prefix = var.participant_name != "" ? "${var.participant_name}-" : ""
}

resource "oci_identity_compartment" "parent" {
  compartment_id = var.parent_compartment_ocid
  name           = "${local.name_prefix}ociguana-vault-hopper"
  description    = "Vault Hopper challenge - contains app and secrets compartments${var.participant_name != "" ? " (${var.participant_name})" : ""}"
  enable_delete  = true
}

resource "oci_identity_compartment" "app" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "${local.name_prefix}ociguana-app"
  description    = "Application compartment - functions live here"
  enable_delete  = true
}

resource "oci_identity_compartment" "secrets" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "${local.name_prefix}ociguana-secrets"
  description    = "Secrets compartment - KMS keys and encrypted data"
  enable_delete  = true
}
