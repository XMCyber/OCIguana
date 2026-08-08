# --- Variables for pre-created dynamic group names (managed by deployer hooks) ---

variable "dynamic_group_dev_name" {
  description = "Name of the pre-created dev dynamic group"
  type        = string
  default     = ""
}

variable "dynamic_group_prod_name" {
  description = "Name of the pre-created prod dynamic group"
  type        = string
  default     = ""
}

locals {
  dev_dg_name  = var.dynamic_group_dev_name != "" ? var.dynamic_group_dev_name : "${local.name_prefix}ociguana-tag-privesc-dev-dg"
  prod_dg_name = var.dynamic_group_prod_name != "" ? var.dynamic_group_prod_name : "${local.name_prefix}ociguana-tag-privesc-prod-dg"
}

# --- Tag namespace: used for dynamic group matching ---

resource "oci_identity_tag_namespace" "ociguana" {
  compartment_id = oci_identity_compartment.tag_privesc.id
  name           = "${local.name_prefix}Iguana"
  description    = "Tag namespace for OCIguana scenario tagging"
}

resource "oci_identity_tag" "environment" {
  tag_namespace_id = oci_identity_tag_namespace.ociguana.id
  name             = "Environment"
  description      = "Environment classification (dev / prod)"

  validator {
    validator_type = "ENUM"
    values         = ["dev", "prod"]
  }
}

resource "time_sleep" "wait_for_tag_propagation" {
  depends_on      = [oci_identity_tag.environment]
  create_duration = "15s"
}

# --- Policy: dev group can read dev-data bucket + update own instance ---
# The "use instances" permission is the misconfiguration: it lets the instance
# update its own tags, which is the privesc vector.

resource "oci_identity_policy" "dev" {
  compartment_id = oci_identity_compartment.tag_privesc.id
  name           = "ociguana-tag-privesc-dev-policy"
  description    = "Dev instances: read dev bucket, update own instance (the misconfiguration)"
  statements = [
    "allow dynamic-group ${local.dev_dg_name} to read objects in compartment ${oci_identity_compartment.tag_privesc.name} where target.bucket.name = '${oci_objectstorage_bucket.dev_data.name}'",
    "allow dynamic-group ${local.dev_dg_name} to read buckets in compartment ${oci_identity_compartment.tag_privesc.name} where target.bucket.name = '${oci_objectstorage_bucket.dev_data.name}'",
    "allow dynamic-group ${local.dev_dg_name} to use instances in compartment ${oci_identity_compartment.tag_privesc.name}",
    "allow dynamic-group ${local.dev_dg_name} to use tag-namespaces in compartment ${oci_identity_compartment.tag_privesc.name}",
  ]
}

# --- Policy: prod group can read secrets bucket ---

resource "oci_identity_policy" "prod" {
  compartment_id = oci_identity_compartment.tag_privesc.id
  name           = "ociguana-tag-privesc-prod-policy"
  description    = "Prod instances: read prod-secrets bucket"
  statements = [
    "allow dynamic-group ${local.prod_dg_name} to read objects in compartment ${oci_identity_compartment.tag_privesc.name} where target.bucket.name = '${oci_objectstorage_bucket.prod_secrets.name}'",
    "allow dynamic-group ${local.prod_dg_name} to read buckets in compartment ${oci_identity_compartment.tag_privesc.name} where target.bucket.name = '${oci_objectstorage_bucket.prod_secrets.name}'",
  ]
}
