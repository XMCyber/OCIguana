# --- Variables for pre-created tenancy-level resources (managed by deployer hooks) ---

variable "dynamic_group_functions_name" {
  description = "Name of the pre-created functions dynamic group"
  type        = string
  default     = ""
}

variable "dynamic_group_webapp_name" {
  description = "Name of the pre-created webapp dynamic group"
  type        = string
  default     = ""
}

variable "attacker_group_name" {
  description = "Name of the pre-created attacker group"
  type        = string
  default     = ""
}

variable "admins_group_name" {
  description = "Name of the pre-created admins group (escalation target)"
  type        = string
  default     = ""
}

variable "attacker_user_ocid" {
  description = "OCID of the pre-created attacker user"
  type        = string
  default     = ""
}

locals {
  fn_dg_name     = var.dynamic_group_functions_name != "" ? var.dynamic_group_functions_name : "${local.name_prefix}ociguana-agent-functions-dg"
  webapp_dg_name = var.dynamic_group_webapp_name != "" ? var.dynamic_group_webapp_name : "${local.name_prefix}ociguana-agent-webapp-dg"
  atk_group_name = var.attacker_group_name != "" ? var.attacker_group_name : "${local.name_prefix}ociguana-agent-users"
  adm_group_name = var.admins_group_name != "" ? var.admins_group_name : "${local.name_prefix}ociguana-agent-admins"
  atk_user_ocid  = var.attacker_user_ocid
}

# --- Policy: functions networking ---

resource "oci_identity_policy" "functions_network" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "ociguana-agent-functions-network-policy"
  description    = "Allow functions to use networking"
  statements = [
    "allow dynamic-group ${local.fn_dg_name} to use virtual-network-family in compartment ${oci_identity_compartment.app.name}",
  ]
}

# --- Policy: web app can invoke functions, manage RAG bucket, and use Gen AI Agent ---

resource "oci_identity_policy" "webapp_invoke" {
  compartment_id = oci_identity_compartment.app.id
  name           = "ociguana-agent-webapp-policy"
  description    = "Allow web app to invoke functions, manage objects, and use Gen AI agents"
  statements = [
    "allow dynamic-group ${local.webapp_dg_name} to use fn-function in compartment ${oci_identity_compartment.app.name}",
    "allow dynamic-group ${local.webapp_dg_name} to use fn-invocation in compartment ${oci_identity_compartment.app.name}",
    "allow dynamic-group ${local.webapp_dg_name} to manage objects in compartment ${oci_identity_compartment.app.name}",
    "allow dynamic-group ${local.webapp_dg_name} to read buckets in compartment ${oci_identity_compartment.app.name}",
    "allow dynamic-group ${local.webapp_dg_name} to manage genai-agent-family in compartment ${oci_identity_compartment.app.name}",
  ]
}

# --- Policy: Gen AI Agent service can read RAG bucket ---

resource "oci_identity_policy" "genai_agent" {
  compartment_id = oci_identity_compartment.app.id
  name           = "ociguana-agent-genai-policy"
  description    = "Allow Gen AI Agent service to access Object Storage for RAG"
  statements = [
    "allow any-user to manage object-family in compartment ${oci_identity_compartment.app.name} where any {request.principal.type='genaiagent'}",
    "allow any-user to manage genai-agent-family in compartment ${oci_identity_compartment.app.name} where any {request.principal.type='genaiagent'}",
  ]
}

# --- Policy: admins group can read secrets (escalation target) ---

resource "oci_identity_policy" "admins_secrets" {
  compartment_id = oci_identity_compartment.secrets.id
  name           = "ociguana-agent-admins-secrets-policy"
  description    = "Allow admins to read objects in secrets compartment"
  statements = [
    "allow group ${local.adm_group_name} to read objects in compartment ${oci_identity_compartment.secrets.name}",
    "allow group ${local.adm_group_name} to read buckets in compartment ${oci_identity_compartment.secrets.name}",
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
  filename        = "${path.root}/ociguana-agent-attacker-key.pem"
  file_permission = "0600"
}

resource "local_file" "attacker_oci_config" {
  count   = local.atk_user_ocid != "" ? 1 : 0
  content = templatefile("${path.module}/attacker-config.tpl", {
    user_ocid     = local.atk_user_ocid
    fingerprint   = oci_identity_api_key.attacker[0].fingerprint
    tenancy_ocid  = var.tenancy_ocid
    region        = var.region
    key_file_path = abspath("${path.root}/ociguana-agent-attacker-key.pem")
  })
  filename        = "${path.root}/attacker-oci-config"
  file_permission = "0600"
}

# --- Attacker permissions: inspect within the scenario's parent compartment ---

resource "oci_identity_policy" "attacker" {
  compartment_id = oci_identity_compartment.parent.id
  name           = "ociguana-agent-users-policy"
  description    = "Allow attacker to inspect IAM structure for reconnaissance"
  statements = [
    "allow group ${local.atk_group_name} to inspect compartments in compartment ${oci_identity_compartment.parent.name}",
    "allow group ${local.atk_group_name} to inspect policies in compartment ${oci_identity_compartment.parent.name}",
    "allow group ${local.atk_group_name} to read objects in compartment ${oci_identity_compartment.app.name}",
    "allow group ${local.atk_group_name} to read buckets in compartment ${oci_identity_compartment.app.name}",
    "allow group ${local.atk_group_name} to inspect groups in compartment ${oci_identity_compartment.parent.name}",
  ]
}
