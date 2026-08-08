locals {
  name_prefix = var.participant_name != "" ? "${var.participant_name}-" : ""
}

resource "oci_identity_compartment" "petting_zoo" {
  compartment_id = var.parent_compartment_ocid
  name           = "${local.name_prefix}ociguana-ssrf-petting-zoo"
  description    = "Isolated compartment for the SSRF petting zoo scenario${var.participant_name != "" ? " (${var.participant_name})" : ""}"
  enable_delete  = true
}
