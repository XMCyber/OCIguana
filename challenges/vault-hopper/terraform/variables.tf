variable "participant_name" {
  description = "Participant name for workshop mode (prefixes resource names for isolation)"
  type        = string
  default     = ""
}

variable "tenancy_ocid" {
  description = "OCID of the tenancy"
  type        = string
}

variable "parent_compartment_ocid" {
  description = "OCID of the parent compartment (App and Secrets will be created under this)"
  type        = string
}

variable "region" {
  description = "OCI region (e.g. us-phoenix-1)"
  type        = string
}

variable "attacker_user_name" {
  description = "Name for the attacker IAM user"
  type        = string
  default     = "ociguana-fn-attacker"
}

variable "flag_content" {
  description = "Flag content to be encrypted with KMS"
  type        = string
  default     = "FLAG{oci_policy_union_cross_compartment_delta}"
}

variable "auth_mode" {
  description = "OCI provider auth mode (InstancePrincipal for server, SecurityToken/APIKey for local)"
  type        = string
  default     = "InstancePrincipal"
}

variable "oci_cli_profile" {
  description = "OCI CLI profile name (used when auth_mode is not InstancePrincipal)"
  type        = string
  default     = "DEFAULT"
}

variable "ocir_prefix" {
  description = "OCIR registry prefix (e.g. fra.ocir.io/mynamespace)"
  type        = string

  validation {
    condition     = var.ocir_prefix != ""
    error_message = "ocir_prefix is required. Set it to your OCIR registry prefix, e.g. 'fra.ocir.io/mynamespace'. Run: oci os ns get --query 'data' --raw-output"
  }
}

# --- Shared KMS vault (created once, outside this challenge's Terraform) ---
# Every participant creates their own keys inside this one vault instead of
# their own vault, since OCI caps the number of vaults per tenancy far below
# the number of keys per vault. See infra/bootstrap/main.tf.

variable "shared_vault_id" {
  description = "OCID of the pre-created shared KMS vault (see infra/bootstrap outputs)"
  type        = string

  validation {
    condition     = var.shared_vault_id != ""
    error_message = "shared_vault_id is required. Create one shared vault once (see infra/bootstrap) and set its OCID here."
  }
}

variable "shared_vault_management_endpoint" {
  description = "Management endpoint of the pre-created shared KMS vault"
  type        = string

  validation {
    condition     = var.shared_vault_management_endpoint != ""
    error_message = "shared_vault_management_endpoint is required. Get it from the shared vault (see infra/bootstrap outputs)."
  }
}

variable "shared_vault_crypto_endpoint" {
  description = "Crypto endpoint of the pre-created shared KMS vault"
  type        = string

  validation {
    condition     = var.shared_vault_crypto_endpoint != ""
    error_message = "shared_vault_crypto_endpoint is required. Get it from the shared vault (see infra/bootstrap outputs)."
  }
}
