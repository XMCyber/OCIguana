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
  description = "OCID of the parent compartment (App and Secrets will be created under this)"
  type        = string
}

variable "region" {
  description = "OCI region (e.g. eu-frankfurt-1)"
  type        = string
}

variable "attacker_user_name" {
  description = "Name for the attacker IAM user"
  type        = string
  default     = "ociguana-agent-attacker"
}

variable "flag_content" {
  description = "Content of the flag"
  type        = string
  default     = "FLAG{oci_genai_agent_prompt_injection_privesc_via_resource_principal}"
}

variable "ocir_prefix" {
  description = "OCIR registry prefix (e.g. fra.ocir.io/mynamespace)"
  type        = string

  validation {
    condition     = var.ocir_prefix != ""
    error_message = "ocir_prefix is required. Set it to your OCIR registry prefix, e.g. 'fra.ocir.io/mynamespace'."
  }
}

variable "instance_shape" {
  description = "Compute instance shape"
  type        = string
  default     = "VM.Standard.A1.Flex"
}

variable "instance_ocpus" {
  description = "Number of OCPUs for the instance"
  type        = number
  default     = 1
}

variable "instance_memory_gb" {
  description = "Memory in GB for the instance"
  type        = number
  default     = 6
}

variable "ssh_public_key" {
  description = "Optional SSH public key for debugging access to the web app instance"
  type        = string
  default     = ""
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
