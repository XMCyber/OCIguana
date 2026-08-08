output "compartment_ocid" {
  description = "OCID of the scenario compartment"
  value       = oci_identity_compartment.tag_privesc.id
}

output "bastion_public_ip" {
  description = "Public IP of the bastion (SSH jump host)"
  value       = oci_core_instance.bastion.public_ip
}

output "app_private_ip" {
  description = "Private IP of the app instance (access via bastion)"
  value       = oci_core_instance.app.private_ip
}

output "app_instance_ocid" {
  description = "OCID of the app instance (needed for the exploit)"
  value       = oci_core_instance.app.id
}

output "ssh_private_key_file" {
  description = "Path to the generated SSH private key"
  value       = abspath(local_file.private_key.filename)
}

output "ssh_to_bastion" {
  description = "SSH command to connect to the bastion"
  value       = "ssh -i ${abspath(local_file.private_key.filename)} opc@${oci_core_instance.bastion.public_ip}"
}

output "ssh_tunnel_to_app" {
  description = "SSH tunnel command to access the app at localhost:8080"
  value       = "ssh -i ${abspath(local_file.private_key.filename)} -L 8080:${oci_core_instance.app.private_ip}:8080 opc@${oci_core_instance.bastion.public_ip}"
}

output "app_url_via_tunnel" {
  description = "URL to access the app after starting the SSH tunnel"
  value       = "http://localhost:8080"
}

output "dev_bucket_name" {
  description = "Name of the dev-data bucket"
  value       = oci_objectstorage_bucket.dev_data.name
}

output "prod_bucket_name" {
  description = "Name of the prod-secrets bucket (contains the flag)"
  value       = oci_objectstorage_bucket.prod_secrets.name
}

output "object_storage_namespace" {
  description = "Object Storage namespace"
  value       = data.oci_objectstorage_namespace.ns.namespace
}

output "dev_dynamic_group" {
  description = "Dynamic group for dev-tagged instances"
  value       = local.dev_dg_name
}

output "prod_dynamic_group" {
  description = "Dynamic group for prod-tagged instances"
  value       = local.prod_dg_name
}

output "tag_namespace" {
  description = "Tag namespace used for dynamic group matching"
  value       = oci_identity_tag_namespace.ociguana.name
}

output "tag_namespace_name" {
  description = "Tag namespace name (for hook matching rule updates)"
  value       = oci_identity_tag_namespace.ociguana.name
}

output "iam_context" {
  description = "Policy statements for pOliCI (paste into data/statements.txt)"
  value = join("\n", concat(
    ["# Dynamic Groups"],
    ["# ${local.dev_dg_name}: (instances tagged Environment=dev)"],
    ["# ${local.prod_dg_name}: (instances tagged Environment=prod)"],
    [""],
    ["# Policy: ${oci_identity_policy.dev.name}"],
    oci_identity_policy.dev.statements,
    [""],
    ["# Policy: ${oci_identity_policy.prod.name}"],
    oci_identity_policy.prod.statements,
  ))
}
