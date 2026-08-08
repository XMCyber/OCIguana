terraform {
  required_version = ">= 1.5"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 5.0"
    }
  }
}

provider "oci" {
  tenancy_ocid        = var.tenancy_ocid
  region              = var.region
  auth                = var.auth
  config_file_profile = var.oci_profile
}

resource "oci_identity_compartment" "workshop" {
  compartment_id = var.tenancy_ocid
  name           = "ociguana-workshop"
  description    = "OCIguana workshop - ceiling compartment for all participant resources"
  enable_delete  = true
}

resource "oci_identity_compartment" "mgmt" {
  compartment_id = var.tenancy_ocid
  name           = "ociguana-mgmt"
  description    = "OCIguana management - hosts the workshop server instance"
  enable_delete  = true
}

resource "oci_identity_dynamic_group" "workshop_server" {
  compartment_id = var.tenancy_ocid
  name           = "ociguana-workshop-server"
  description    = "Matches the OCIguana workshop server compute instance"
  matching_rule  = var.server_instance_ocid != "" ? "instance.id = '${var.server_instance_ocid}'" : "ALL {instance.compartment.id = '${oci_identity_compartment.mgmt.id}'}"
}

# Shared across ALL vault-hopper participants -- deliberately NOT a managed
# resource. OCI tenancies (especially Always Free/trial) cap the number of
# KMS vaults tenancy-wide, and a *deleted* vault still occupies that quota
# for its mandatory 7-30 day pending-deletion window (which cannot be
# expedited) -- so every past per-participant vault-hopper deploy+destroy
# cycle left a zombie vault consuming quota for up to a month, and the
# tenancy can be caught with the quota fully exhausted by pending deletions
# (observed 2026-08-01). A key's compartment_id is independent of its
# vault's compartment, so per-participant Terraform still creates its own
# keys (in its own per-participant compartment, preserving isolation) inside
# this one shared vault -- but the vault itself is created/recovered
# manually, once, outside Terraform, and only ever referenced here by OCID
# so a `terraform destroy` of this module can never schedule its deletion.
data "oci_kms_vault" "vault_hopper_shared" {
  vault_id = var.vault_hopper_shared_vault_ocid
}

resource "oci_identity_policy" "workshop_server" {
  compartment_id = var.tenancy_ocid
  name           = "ociguana-workshop-server-policy"
  description    = "Grants the workshop server permissions to manage workshop resources"
  statements = [
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to manage all-resources in compartment id ${oci_identity_compartment.workshop.id}",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to manage objects in compartment id ${oci_identity_compartment.mgmt.id}",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to read buckets in compartment id ${oci_identity_compartment.mgmt.id}",
    # The Object Storage namespace is a tenancy-level resource, so the
    # `manage all-resources in compartment <workshop>` grant above does NOT
    # cover it. Without this, `data.oci_objectstorage_namespace` resolves empty
    # under instance-principal auth and every challenge that creates a bucket
    # (e.g. ssrf-petting-zoo) fails apply with "namespace is required".
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to read objectstorage-namespaces in tenancy",
    # Instances boot from Oracle platform images, which live outside the workshop
    # compartment, so `manage all-resources in compartment <workshop>` does not
    # let the server read them. Without this, LaunchInstance fails with
    # 404-NotAuthorizedOrNotFound even though the image data source resolves at
    # plan time.
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to read instance-images in tenancy",
    # Deploy hooks look up tenancy-level IAM resources by name before creating
    # them (idempotency). A bulk list has no single target, so the name-scoped
    # `manage` statements below don't authorize it (list_dynamic_groups etc.
    # returns NotAuthorizedOrNotFound). Grant unconditional read to enable the
    # lookups; writes stay scoped to /ociguana-ws-*/ names.
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to inspect dynamic-groups in tenancy",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to inspect groups in tenancy",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to inspect users in tenancy",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to inspect policies in tenancy",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to manage dynamic-groups in tenancy where target.dynamic-group.name = /ociguana-ws-*/",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to manage groups in tenancy where target.group.name = /ociguana-ws-*/",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to manage users in tenancy where target.user.name = /ociguana-ws-*/",
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to manage policies in tenancy where target.policy.name = /ociguana-ws-*/",
    # Container images (vault-hopper's proxy function) live in OCIR repos,
    # which are a tenancy-level resource like objectstorage-namespaces and
    # instance-images above -- not covered by `manage all-resources in
    # compartment <workshop>`. Without this, CreateFunction fails with
    # "Invalid Image ... does not exist or you do not have access to use it"
    # even though the image is present and correctly referenced, because the
    # *caller* (this dynamic group, via instance-principal auth) is the one
    # that needs read access to resolve/validate the image, not a separate
    # service principal.
    "allow dynamic-group ${oci_identity_dynamic_group.workshop_server.name} to read repos in tenancy",
  ]
}

# Required only for OCI's *signed*-image verification feature (not used here,
# since our functions use plain unsigned images) -- harmless to leave, but the
# real fix for CreateFunction's "Invalid Image" error is the dynamic-group
# `read repos in tenancy` grant above, since the calling identity for
# instance-principal-driven Terraform applies is the dynamic group, not FaaS.
resource "oci_identity_policy" "functions_service" {
  compartment_id = var.tenancy_ocid
  name           = "ociguana-functions-service-policy"
  description    = "Allow the OCI Functions service to read signed-image signatures from OCIR"
  statements = [
    "allow service faas to read repos in tenancy where request.operation='ListContainerImageSignatures'",
  ]
}

# vault-hopper's proxy function calls GetNamespace() with no compartment_id
# (objectstorage-namespaces is a tenancy-level singleton that a
# compartment-attached policy cannot scope, and a policy attached below the
# tenancy root cannot grant "in tenancy" either -- broader than its own
# attachment point). This was assumed to need no IAM grant at all, but that's
# wrong for resource-principal (dynamic-group) callers: GetNamespace() still
# requires `read objectstorage-namespaces` even with no compartment_id.
# Confirmed live (2026-08-01): the grant below is the only thing that fixes
# it. It must live here (tenancy-root-attached) rather than in each
# participant's own vault-hopper Terraform, since only a tenancy-root policy
# can grant "in tenancy" scope. Two statements to cover both naming schemes:
# unprefixed/local (`[<participant->]ociguana-functions-dg`) and the hosted
# workshop server's hook-created name (`ociguana-ws-<participant>-fn-dg`).
# OCI's glob only supports a wildcard at one end of the pattern (not
# sandwiched between literals), so this can't be a single statement.
resource "oci_identity_policy" "vault_hopper_functions_namespace" {
  compartment_id = var.tenancy_ocid
  name           = "ociguana-vault-hopper-functions-namespace-policy"
  description    = "Allow vault-hopper function dynamic groups to resolve the Object Storage namespace"
  statements = [
    "allow any-user to read objectstorage-namespaces in tenancy where all {request.principal.type='dynamicgroup', request.principal.name=/*ociguana-functions-dg/}",
    "allow any-user to read objectstorage-namespaces in tenancy where all {request.principal.type='dynamicgroup', request.principal.name=/*-fn-dg/}",
  ]
}
