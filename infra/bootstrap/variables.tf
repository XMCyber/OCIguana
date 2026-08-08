variable "tenancy_ocid" {
  description = "OCID of the tenancy"
  type        = string
}

variable "region" {
  description = "OCI region (e.g. eu-frankfurt-1)"
  type        = string
}

variable "auth" {
  description = "OCI provider auth method (SecurityToken, APIKey, InstancePrincipal)"
  type        = string
  default     = "APIKey"
}

variable "oci_profile" {
  description = "OCI config file profile name"
  type        = string
  default     = "DEFAULT"
}

variable "server_instance_ocid" {
  description = "OCID of the workshop server compute instance (set after provisioning)"
  type        = string
  default     = ""
}

variable "vault_hopper_shared_vault_ocid" {
  description = "OCID of the pre-existing shared KMS vault for vault-hopper. Vaults are quota-scarce and cannot be created/destroyed casually, so this is created/recovered manually once (see infra/bootstrap README note in main.tf) and referenced here rather than managed by Terraform."
  type        = string
}
