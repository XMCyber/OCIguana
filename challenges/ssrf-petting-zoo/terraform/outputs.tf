output "compartment_ocid" {
  description = "OCID of the scenario compartment"
  value       = oci_identity_compartment.petting_zoo.id
}

output "bastion_public_ip" {
  description = "Public IP of the bastion (SSH jump host)"
  value       = oci_core_instance.bastion.public_ip
}

output "app_private_ip" {
  description = "Private IP of the petting zoo instance (access via bastion)"
  value       = oci_core_instance.petting_zoo.private_ip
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
  description = "SSH tunnel command to access the petting zoo app at localhost:8080"
  value       = "ssh -i ${abspath(local_file.private_key.filename)} -fN -L 8080:${oci_core_instance.petting_zoo.private_ip}:8080 opc@${oci_core_instance.bastion.public_ip}"
}

output "app_url_via_tunnel" {
  description = "URL to access the app after starting the SSH tunnel"
  value       = "http://localhost:8080"
}

output "instance_ocid" {
  description = "OCID of the petting zoo compute instance"
  value       = oci_core_instance.petting_zoo.id
}

output "prod_bucket_name" {
  description = "Name of the prod bucket containing the flag"
  value       = oci_objectstorage_bucket.prod.name
}

output "dev_bucket_name" {
  description = "Name of the dev bucket"
  value       = oci_objectstorage_bucket.dev.name
}

output "object_storage_namespace" {
  description = "Object Storage namespace"
  value       = data.oci_objectstorage_namespace.ns.namespace
}

output "dynamic_group_name" {
  description = "Dynamic group assigned to the petting zoo instance"
  value       = local.dg_name
}

output "iam_context" {
  description = "Policy statements for pOliCI (paste into data/statements.txt)"
  value = join("\n", concat(
    ["# Dynamic Groups"],
    ["# ${local.dg_name}: (matches petting zoo instance)"],
    [""],
    ["# Policy: ${oci_identity_policy.petting_zoo_bucket_read.name}"],
    oci_identity_policy.petting_zoo_bucket_read.statements,
  ))
}
