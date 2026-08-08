locals {
  name_prefix = var.participant_name != "" ? "${var.participant_name}-" : ""
}

resource "oci_identity_compartment" "tag_privesc" {
  compartment_id = var.parent_compartment_ocid
  name           = "${local.name_prefix}ociguana-tag-privesc"
  description    = "Isolated compartment for the tag-based dynamic group privesc scenario${var.participant_name != "" ? " (${var.participant_name})" : ""}"
  enable_delete  = true
}
