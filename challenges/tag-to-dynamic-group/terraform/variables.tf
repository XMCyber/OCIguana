variable "participant_name" {
  description = "Participant name for workshop mode (prefixes compartment names for isolation)"
  type        = string
  default     = ""
}

variable "tenancy_ocid" {
  description = "OCID of the tenancy"
  type        = string
}

variable "parent_compartment_ocid" {
  description = "OCID of the parent compartment (scenario compartment will be created under this)"
  type        = string
}

variable "region" {
  description = "OCI region (e.g. eu-frankfurt-1)"
  type        = string
}

variable "ssh_public_key" {
  description = "SSH public key for compute instance access"
  type        = string
  default     = ""
}

variable "flag_content" {
  description = "Content of the flag file placed in the prod-secrets bucket"
  type        = string
  default     = "FLAG{oci_tag_manipulation_dynamic_group_privesc}"
}

variable "instance_shape" {
  description = "Compute instance shape"
  type        = string
  default     = "VM.Standard.E4.Flex"
}

variable "instance_ocpus" {
  description = "Number of OCPUs for flex shape"
  type        = number
  default     = 1
}

variable "instance_memory_gb" {
  description = "Memory in GB for flex shape"
  type        = number
  default     = 8
}

variable "use_nat_gateway" {
  description = "Whether to create a NAT gateway (set false for Always Free accounts with 0 NAT GW limit)"
  type        = bool
  default     = true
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

variable "attack_image" {
  description = "OCIR image ref for the attacker-shell container run on the bastion (empty = use tools installed directly on the bastion)"
  type        = string
  default     = ""
}
