variable "dynamic_group_name" {
  description = "Name of the pre-created dynamic group for this challenge's instance"
  type        = string
  default     = ""
}

locals {
  dg_name = var.dynamic_group_name != "" ? var.dynamic_group_name : "${local.name_prefix}ociguana-petting-zoo-dg"
}

resource "oci_identity_policy" "petting_zoo_bucket_read" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  name           = "ociguana-petting-zoo-policy"
  description    = "Allow the petting zoo instance to read from prod and dev buckets"
  statements = [
    "allow dynamic-group ${local.dg_name} to read objects in compartment ${oci_identity_compartment.petting_zoo.name} where any {target.bucket.name = '${oci_objectstorage_bucket.prod.name}', target.bucket.name = '${oci_objectstorage_bucket.dev.name}'}",
    "allow dynamic-group ${local.dg_name} to read buckets in compartment ${oci_identity_compartment.petting_zoo.name} where any {target.bucket.name = '${oci_objectstorage_bucket.prod.name}', target.bucket.name = '${oci_objectstorage_bucket.dev.name}'}",
  ]
}
