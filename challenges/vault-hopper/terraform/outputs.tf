output "attacker_username" {
  description = "Username for the attacker IAM user"
  value       = var.attacker_user_name
}

output "attacker_user_ocid" {
  description = "OCID of the attacker IAM user"
  value       = local.atk_user_ocid
}

output "attacker_api_key_fingerprint" {
  description = "API key fingerprint for the attacker user"
  value       = length(oci_identity_api_key.attacker) > 0 ? oci_identity_api_key.attacker[0].fingerprint : ""
}

output "attacker_private_key_file" {
  description = "Path to the attacker's API private key"
  value       = abspath(local_file.attacker_private_key.filename)
}

output "attacker_oci_config_file" {
  description = "Path to the attacker's OCI CLI config file"
  value       = length(local_file.attacker_oci_config) > 0 ? abspath(local_file.attacker_oci_config[0].filename) : ""
}

output "attacker_oci_cli_usage" {
  description = "How to use the OCI CLI as the attacker"
  value       = length(local_file.attacker_oci_config) > 0 ? "oci --config-file ${abspath(local_file.attacker_oci_config[0].filename)} iam user get --user-id ${local.atk_user_ocid}" : ""
}

output "parent_compartment_ocid" {
  description = "OCID of the parent (vault-hopper) compartment"
  value       = oci_identity_compartment.parent.id
}

output "app_compartment_ocid" {
  description = "OCID of the App compartment"
  value       = oci_identity_compartment.app.id
}

output "secrets_compartment_ocid" {
  description = "OCID of the Secrets compartment"
  value       = oci_identity_compartment.secrets.id
}

output "function_ocid" {
  description = "OCID of the proxy function"
  value       = oci_functions_function.proxy.id
}

output "function_invoke_endpoint" {
  description = "Invoke endpoint for the proxy function"
  value       = oci_functions_function.proxy.invoke_endpoint
}

output "vault_id" {
  description = "OCID of the shared OCI Vault"
  value       = var.shared_vault_id
}

output "kms_ops_key_id" {
  description = "OCID of the operations KMS key (key-A, restricted policy)"
  value       = oci_kms_key.ops_key.id
}

output "kms_data_key_id" {
  description = "OCID of the data KMS key (key-B, encrypts the flag)"
  value       = oci_kms_key.data_key.id
}

output "vault_crypto_endpoint" {
  description = "Vault crypto endpoint for encrypt/decrypt operations"
  value       = var.shared_vault_crypto_endpoint
}

output "encrypted_data_bucket" {
  description = "Name of the bucket containing encrypted data"
  value       = oci_objectstorage_bucket.encrypted_data.name
}

output "log_group_id" {
  description = "OCID of the OCI Logging log group"
  value       = oci_logging_log_group.function_logs.id
}

output "dynamic_group_name" {
  description = "Dynamic group matching all functions in App compartment"
  value       = local.fn_dg_name
}

output "namespace" {
  description = "Object Storage namespace"
  value       = data.oci_objectstorage_namespace.ns.namespace
}

output "iam_context" {
  description = "All policy statements for pOliCI analysis (paste into data/statements.txt)"
  value = join("\n", concat(
    ["# Policy: ${oci_identity_policy.functions_secrets_restricted.name} (compartment: ${oci_identity_compartment.secrets.name})"],
    oci_identity_policy.functions_secrets_restricted.statements,
    [""],
    ["# Policy: ${oci_identity_policy.legacy_migration.name} (compartment: ${oci_identity_compartment.parent.name})"],
    oci_identity_policy.legacy_migration.statements,
    [""],
    ["# Policy: ${oci_identity_policy.functions_infra.name} (compartment: ${oci_identity_compartment.parent.name})"],
    oci_identity_policy.functions_infra.statements,
    [""],
    ["# Policy: ${oci_identity_policy.attacker_fn.name} (compartment: ${oci_identity_compartment.parent.name})"],
    oci_identity_policy.attacker_fn.statements,
  ))
}
