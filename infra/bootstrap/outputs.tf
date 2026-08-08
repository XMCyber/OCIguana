output "workshop_compartment_ocid" {
  description = "OCID of the workshop compartment (parent for all participant resources)"
  value       = oci_identity_compartment.workshop.id
}

output "mgmt_compartment_ocid" {
  description = "OCID of the management compartment (hosts the server instance)"
  value       = oci_identity_compartment.mgmt.id
}

output "server_dynamic_group_name" {
  description = "Name of the dynamic group matching the workshop server"
  value       = oci_identity_dynamic_group.workshop_server.name
}

output "shared_kms_vault_id" {
  description = "OCID of the shared KMS vault used by vault-hopper (one vault, keys per participant)"
  value       = data.oci_kms_vault.vault_hopper_shared.id
}

output "shared_kms_vault_management_endpoint" {
  description = "Management endpoint of the shared vault-hopper KMS vault"
  value       = data.oci_kms_vault.vault_hopper_shared.management_endpoint
}

output "shared_kms_vault_crypto_endpoint" {
  description = "Crypto endpoint of the shared vault-hopper KMS vault"
  value       = data.oci_kms_vault.vault_hopper_shared.crypto_endpoint
}
