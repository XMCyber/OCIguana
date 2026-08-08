output "lb_public_ip" {
  description = "Public IP of the load balancer (point DNS here)"
  value       = oci_load_balancer_load_balancer.workshop.ip_address_details[0].ip_address
}

output "server_instance_ocid" {
  description = "OCID of the server instance (use in bootstrap's server_instance_ocid var)"
  value       = oci_core_instance.server.id
}

output "server_private_ip" {
  description = "Private IP of the server instance"
  value       = oci_core_instance.server.private_ip
}

output "workshop_url" {
  description = "Workshop URL (access via LB public IP)"
  value       = "https://${oci_load_balancer_load_balancer.workshop.ip_address_details[0].ip_address}"
}

output "workshop_url_domain" {
  description = "Workshop URL via the trusted-cert domain (ociguana.com points here in Route53)"
  value       = "https://ociguana.com"
}

output "ssh_private_key_file" {
  description = "Path to the generated SSH private key for the server"
  value       = abspath(local_file.ssh_private_key.filename)
}

output "ssh_command" {
  description = "SSH to server (needs bastion, VPN, or OCI Cloud Shell since instance is in private subnet)"
  value       = "ssh -i ${abspath(local_file.ssh_private_key.filename)} opc@${oci_core_instance.server.private_ip}"
}

output "deploy_bucket" {
  description = "Object Storage bucket name for code deployment"
  value       = oci_objectstorage_bucket.deploy.name
}

output "deploy_namespace" {
  description = "Object Storage namespace"
  value       = data.oci_objectstorage_namespace.ns.namespace
}
