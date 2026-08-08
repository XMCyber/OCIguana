# --- Variables for pre-created tenancy-level resources (managed by deployer hooks) ---

variable "dynamic_group_name" {
  description = "Name of the pre-created functions dynamic group"
  type        = string
  default     = ""
}

variable "attacker_group_name" {
  description = "Name of the pre-created attacker group"
  type        = string
  default     = ""
}

variable "attacker_user_ocid" {
  description = "OCID of the pre-created attacker user"
  type        = string
  default     = ""
}

locals {
  fn_dg_name       = var.dynamic_group_name != "" ? var.dynamic_group_name : "${local.name_prefix}ociguana-functions-dg"
  atk_group_name   = var.attacker_group_name != "" ? var.attacker_group_name : "${local.name_prefix}ociguana-fn-users"
  atk_user_ocid    = var.attacker_user_ocid
}

# --- Policy in parent compartment: RESTRICTIVE (key-A only) ---
# This policy looks secure — KMS access is scoped to the ops key via a
# target.key.id condition. Players inspecting this compartment will think
# key-B (the data key) is inaccessible.
#
# No objectstorage-namespaces grant here: it's a tenancy-level singleton that
# can't be scoped "in compartment id X", and this policy is attached below
# the tenancy root so it can't grant "in tenancy" either (broader than its
# own attachment point). The actual grant the function's GetNamespace() call
# needs lives in infra/bootstrap/main.tf (tenancy-root-attached, scoped by
# dynamic-group name pattern).

resource "oci_identity_policy" "functions_secrets_restricted" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "${local.name_prefix}ociguana-functions-secrets-policy"
  description    = "Allow functions to read objects and use ops key only"
  statements = [
    "allow dynamic-group ${local.fn_dg_name} to use keys in compartment id ${oci_identity_compartment.secrets.id} where target.key.id = '${oci_kms_key.ops_key.id}'",
    "allow dynamic-group ${local.fn_dg_name} to read objects in compartment id ${oci_identity_compartment.secrets.id}",
    "allow dynamic-group ${local.fn_dg_name} to read buckets in compartment id ${oci_identity_compartment.secrets.id}",
  ]
}

# --- Policy in parent compartment: BROAD (the vulnerability) ---
# A "legacy migration" policy left behind after a data migration project.
# No target.key.id condition — grants use keys on ALL keys in secrets,
# including the data key (key-B) that encrypts the flag.

resource "oci_identity_policy" "legacy_migration" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "${local.name_prefix}ociguana-legacy-migration-policy"
  description    = "Legacy data migration - broad KMS access (TODO: restrict after migration)"
  statements = [
    "allow dynamic-group ${local.fn_dg_name} to use keys in compartment id ${oci_identity_compartment.secrets.id}",
  ]
}

# --- Infrastructure policy at parent level (noise/camouflage) ---

resource "oci_identity_policy" "functions_infra" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "${local.name_prefix}ociguana-functions-infra-policy"
  description    = "Functions infrastructure - networking and logging"
  statements = [
    "allow dynamic-group ${local.fn_dg_name} to use virtual-network-family in compartment id ${oci_identity_compartment.app.id}",
    "allow dynamic-group ${local.fn_dg_name} to use log-content in compartment id ${oci_identity_compartment.app.id}",
  ]
}

# --- Attacker API key (generated in Terraform, user managed by hooks) ---

resource "tls_private_key" "attacker" {
  algorithm = "RSA"
  rsa_bits  = 2048
}

resource "oci_identity_api_key" "attacker" {
  count     = local.atk_user_ocid != "" ? 1 : 0
  user_id   = local.atk_user_ocid
  key_value = tls_private_key.attacker.public_key_pem
}

resource "local_file" "attacker_private_key" {
  content         = tls_private_key.attacker.private_key_pem
  filename        = "${path.root}/${local.name_prefix}ociguana-fn-attacker-key.pem"
  file_permission = "0600"
}

resource "local_file" "attacker_oci_config" {
  count   = local.atk_user_ocid != "" ? 1 : 0
  content = templatefile("${path.module}/attacker-config.tpl", {
    user_ocid     = local.atk_user_ocid
    fingerprint   = oci_identity_api_key.attacker[0].fingerprint
    tenancy_ocid  = var.tenancy_ocid
    region        = var.region
    key_file_path = abspath("${path.root}/${local.name_prefix}ociguana-fn-attacker-key.pem")
  })
  filename        = "${path.root}/attacker-oci-config"
  file_permission = "0600"
}

# --- Attacker permissions: invoke functions + IAM reconnaissance (compartment-scoped) ---

resource "oci_identity_policy" "attacker_fn" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "${local.name_prefix}ociguana-fn-users-policy"
  description    = "Allow attacker to invoke functions and inspect IAM in challenge compartments"
  statements = [
    "allow group ${local.atk_group_name} to use fn-function in compartment id ${oci_identity_compartment.app.id}",
    "allow group ${local.atk_group_name} to use fn-invocation in compartment id ${oci_identity_compartment.app.id}",
    "allow group ${local.atk_group_name} to read fn-app in compartment id ${oci_identity_compartment.app.id}",
    "allow group ${local.atk_group_name} to inspect policies in compartment id ${oci_identity_compartment.parent.id}",
    "allow group ${local.atk_group_name} to inspect policies in compartment id ${oci_identity_compartment.secrets.id}",
    "allow group ${local.atk_group_name} to inspect policies in compartment id ${oci_identity_compartment.app.id}",
    "allow group ${local.atk_group_name} to read log-groups in compartment id ${oci_identity_compartment.app.id}",
    "allow group ${local.atk_group_name} to read log-content in compartment id ${oci_identity_compartment.app.id}",
  ]
}
