terraform {
  required_version = ">= 1.5"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 5.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = ">= 4.0"
    }
    local = {
      source  = "hashicorp/local"
      version = ">= 2.0"
    }
    time = {
      source  = "hashicorp/time"
      version = ">= 0.9"
    }
  }
}

provider "oci" {
  tenancy_ocid           = var.tenancy_ocid
  region                 = var.region
  auth                   = var.auth_mode
  config_file_profile    = var.auth_mode == "InstancePrincipal" ? null : var.oci_cli_profile
  retry_duration_seconds = 120
}
