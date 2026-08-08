output "bastion_public_ip" {
  description = "Public IP of the bastion (SSH here to start the challenge)"
  value       = oci_core_instance.bastion.public_ip
}

output "bastion_ssh_command" {
  description = "SSH command to access the bastion"
  value       = "ssh -i ${abspath(local_file.bastion_private_key.filename)} opc@${oci_core_instance.bastion.public_ip}"
}

output "webapp_private_ip" {
  description = "Private IP of the web app (accessible from bastion)"
  value       = oci_core_instance.web_app.private_ip
}

# Alias so the workshop UI (which gates the "Launch Attacker Shell" button on
# bastion_public_ip + app_private_ip) shows the shell for this challenge too.
output "app_private_ip" {
  description = "Alias of webapp_private_ip for the workshop UI attacker-shell gate"
  value       = oci_core_instance.web_app.private_ip
}

output "webapp_url_from_bastion" {
  description = "URL to access KnowledgeBot from the bastion"
  value       = "http://${oci_core_instance.web_app.private_ip}:8080"
}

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
  description = "Path to the attacker's API private key (also on bastion at ~/.oci/key.pem)"
  value       = abspath(local_file.attacker_private_key.filename)
}

output "attacker_oci_config_file" {
  description = "Path to the attacker's OCI CLI config"
  value       = length(local_file.attacker_oci_config) > 0 ? abspath(local_file.attacker_oci_config[0].filename) : ""
}

output "parent_compartment_ocid" {
  description = "OCID of the scenario parent compartment"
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

output "agent_endpoint_ocid" {
  description = "OCID of the Gen AI Agent chat endpoint"
  value       = oci_generative_ai_agent_agent_endpoint.chat.id
}

output "iam_helper_function_ocid" {
  description = "OCID of the iam-helper function"
  value       = oci_functions_function.iam_helper.id
}

output "url_fetcher_function_ocid" {
  description = "OCID of the url-fetcher function"
  value       = oci_functions_function.url_fetcher.id
}

output "rag_bucket_name" {
  description = "Name of the RAG documents bucket"
  value       = oci_objectstorage_bucket.rag_docs.name
}

output "flag_bucket_name" {
  description = "Name of the flag bucket"
  value       = oci_objectstorage_bucket.flag.name
}

output "namespace" {
  description = "Object Storage namespace"
  value       = data.oci_objectstorage_namespace.ns.namespace
}

output "admin_group_ocid" {
  description = "OCID of the admin group (escalation target)"
  value       = local.adm_group_name
}

output "dynamic_group_name" {
  description = "Dynamic group matching all functions in App compartment"
  value       = local.fn_dg_name
}

output "instance_ocid" {
  description = "OCID of the web app compute instance"
  value       = oci_core_instance.web_app.id
}

output "ssh_private_key_file" {
  description = "SSH key for bastion and webapp access"
  value       = abspath(local_file.bastion_private_key.filename)
}

output "ssh_tunnel_to_app" {
  description = "SSH tunnel command to access the app at localhost:8080"
  value       = "ssh -i ${abspath(local_file.bastion_private_key.filename)} -fN -L 8080:${oci_core_instance.web_app.private_ip}:8080 opc@${oci_core_instance.bastion.public_ip}"
}

output "app_private_ip" {
  description = "Private IP of the web app (alias for connect guide)"
  value       = oci_core_instance.web_app.private_ip
}

output "iam_context" {
  description = "Policy statements for pOliCI (paste into data/statements.txt)"
  value = join("\n", concat(
    ["# Dynamic Groups"],
    ["# ${local.fn_dg_name}: (all functions in App compartment)"],
    ["# ${local.webapp_dg_name}: (web app instance)"],
    [""],
    ["# Policy: ${oci_identity_policy.functions_network.name}"],
    oci_identity_policy.functions_network.statements,
    [""],
    ["# Policy: ${oci_identity_policy.webapp_invoke.name}"],
    oci_identity_policy.webapp_invoke.statements,
    [""],
    ["# Policy: ${oci_identity_policy.admins_secrets.name}"],
    oci_identity_policy.admins_secrets.statements,
    [""],
    ["# Policy: ${oci_identity_policy.attacker.name}"],
    oci_identity_policy.attacker.statements,
  ))
}
