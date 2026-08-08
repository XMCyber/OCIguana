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

variable "mgmt_compartment_ocid" {
  description = "OCID of the ociguana-mgmt compartment (from bootstrap output)"
  type        = string
}

variable "workshop_compartment_ocid" {
  description = "OCID of the ociguana-workshop compartment (from bootstrap output)"
  type        = string
}


variable "instance_shape" {
  description = "Compute instance shape"
  type        = string
  default     = "VM.Standard.A1.Flex"
}

variable "instance_ocpus" {
  description = "Number of OCPUs for flex shapes. Sized for concurrent challenge deploys (each deploy is CPU-bound: terraform + oci CLI). The deployer caps concurrent terraform ops to the core count."
  type        = number
  default     = 4
}

variable "instance_memory_gb" {
  description = "Memory in GB for flex shapes (A1.Flex uses a 1 OCPU : 6 GB ratio)."
  type        = number
  default     = 24
}

variable "admin_passphrase" {
  description = "Admin passphrase for the workshop server"
  type        = string
  sensitive   = true
}

# --- Workshop deployer config (written into the server's /opt/ociguana/.ociguana.json) ---
# The server's .ociguana.json is the single source of truth for challenge deploys
# and is preserved across code redeploys by ociguana-pull, so every key the
# deployer needs must be set here (not just carried in the code bundle).

variable "account_tier" {
  description = "OCI account tier: 'always-free' forces micro shapes; anything else uses the challenge default (E4.Flex)."
  type        = string
  default     = "paid"
}

variable "ocir_prefix" {
  description = "OCIR registry prefix for challenge FUNCTION images (vault-hopper, ai-agent), e.g. 'fra.ocir.io/<namespace>'. Empty to disable."
  type        = string
  default     = ""
}

variable "ocir_public_prefix" {
  description = "Public OCIR prefix for the attacker-shell container image, e.g. 'fra.ocir.io/<namespace>/ociguana'. Empty = bastions use built-in tools."
  type        = string
  default     = ""
}

variable "shared_vault_id" {
  description = "OCID of the shared KMS vault for vault-hopper (from infra/bootstrap output). Empty disables the shared-vault deploy path."
  type        = string
  default     = ""
}

variable "shared_vault_management_endpoint" {
  description = "Management endpoint of the shared KMS vault for vault-hopper (from infra/bootstrap output)."
  type        = string
  default     = ""
}

variable "shared_vault_crypto_endpoint" {
  description = "Crypto endpoint of the shared KMS vault for vault-hopper (from infra/bootstrap output)."
  type        = string
  default     = ""
}

variable "lb_shape" {
  description = "Load balancer shape (flexible or fixed)"
  type        = string
  default     = "flexible"
}

variable "lb_min_bandwidth_mbps" {
  description = "Minimum bandwidth for flexible LB (Mbps)"
  type        = number
  default     = 10
}

variable "lb_max_bandwidth_mbps" {
  description = "Maximum bandwidth for flexible LB (Mbps)"
  type        = number
  default     = 10
}
