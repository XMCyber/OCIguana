resource "tls_private_key" "bastion" {
  algorithm = "RSA"
  rsa_bits  = 4096
}

resource "local_file" "bastion_private_key" {
  content         = tls_private_key.bastion.private_key_pem
  filename        = "${path.root}/ociguana-agent-bastion.pem"
  file_permission = "0600"
}

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

data "oci_core_images" "oracle_linux" {
  compartment_id           = oci_identity_compartment.app.id
  operating_system         = "Oracle Linux"
  operating_system_version = "8"
  shape                    = var.instance_shape
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

locals {
  ssh_authorized_keys = join("\n", compact([
    tls_private_key.bastion.public_key_openssh,
    var.ssh_public_key,
  ]))
}

# --- Bastion instance (public subnet, SSH access for the player) ---

resource "oci_core_instance" "bastion" {
  compartment_id      = oci_identity_compartment.app.id
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[0].name
  display_name        = "ociguana-agent-bastion"
  shape               = var.instance_shape

  shape_config {
    ocpus         = var.instance_ocpus
    memory_in_gbs = var.instance_memory_gb
  }

  source_details {
    source_type = "image"
    source_id   = data.oci_core_images.oracle_linux.images[0].id
  }

  create_vnic_details {
    subnet_id        = oci_core_subnet.public.id
    assign_public_ip = true
    display_name     = "ociguana-agent-bastion-vnic"
  }

  metadata = {
    ssh_authorized_keys = local.ssh_authorized_keys
    user_data           = data.cloudinit_config.bastion.rendered
    attack_image        = var.attack_image
  }

  instance_options {
    are_legacy_imds_endpoints_disabled = false
  }
}

data "cloudinit_config" "bastion" {
  gzip          = false
  base64_encode = true

  part {
    content_type = "text/cloud-config"
    content      = file("${path.module}/shared/bastion-cloud-init.yaml")
    merge_type   = "list(append)+dict(recurse_array)+str()"
  }

  part {
    content_type = "text/cloud-config"
    content = templatefile("${path.module}/bastion-cloud-init.tpl", {
      attacker_oci_config = templatefile("${path.module}/attacker-config.tpl", {
        user_ocid     = local.atk_user_ocid
        fingerprint   = length(oci_identity_api_key.attacker) > 0 ? oci_identity_api_key.attacker[0].fingerprint : ""
        tenancy_ocid  = var.tenancy_ocid
        region        = var.region
        key_file_path = "/home/opc/.oci/key.pem"
      })
      attacker_private_key = tls_private_key.attacker.private_key_pem
      webapp_private_ip    = oci_core_instance.web_app.private_ip
    })
  }
}

# --- Web App instance (private subnet, runs KnowledgeBot) ---

data "cloudinit_config" "webapp" {
  gzip          = true
  base64_encode = true

  part {
    content_type = "text/cloud-config"
    content      = file("${path.module}/cloud-init.yaml")
    merge_type   = "list(append)+dict(recurse_array)+str()"
  }

  part {
    content_type = "text/cloud-config"
    content = templatefile("${path.module}/config-env.tpl", {
      agent_endpoint_ocid      = oci_generative_ai_agent_agent_endpoint.chat.id
      iam_helper_fn_ocid       = oci_functions_function.iam_helper.id
      url_fetcher_fn_ocid      = oci_functions_function.url_fetcher.id
      parent_compartment_ocid  = oci_identity_compartment.parent.id
      app_compartment_ocid     = oci_identity_compartment.app.id
      secrets_compartment_ocid = oci_identity_compartment.secrets.id
      attacker_user_ocid       = local.atk_user_ocid
      attacker_group_name      = local.atk_group_name
      dynamic_group_name       = local.fn_dg_name
      namespace                = data.oci_objectstorage_namespace.ns.namespace
      rag_bucket_name          = oci_objectstorage_bucket.rag_docs.name
      flag_bucket_name         = oci_objectstorage_bucket.flag.name
      data_source_ocid         = oci_generative_ai_agent_data_source.rag_docs.id
      region                   = var.region
    })
    merge_type = "list(append)+dict(recurse_array)+str()"
  }
}

resource "oci_core_instance" "web_app" {
  compartment_id      = oci_identity_compartment.app.id
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[0].name
  display_name        = "ociguana-agent-webapp"
  shape               = var.instance_shape

  shape_config {
    ocpus         = var.instance_ocpus
    memory_in_gbs = var.instance_memory_gb
  }

  source_details {
    source_type = "image"
    source_id   = data.oci_core_images.oracle_linux.images[0].id
  }

  create_vnic_details {
    subnet_id        = oci_core_subnet.private.id
    assign_public_ip = false
    display_name     = "ociguana-agent-webapp-vnic"
  }

  metadata = {
    ssh_authorized_keys = local.ssh_authorized_keys
    user_data           = data.cloudinit_config.webapp.rendered
  }

  instance_options {
    are_legacy_imds_endpoints_disabled = false
  }
}
