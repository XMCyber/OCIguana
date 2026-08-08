terraform {
  required_version = ">= 1.5"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 5.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = ">= 4.0"
    }
  }
}

provider "oci" {
  tenancy_ocid        = var.tenancy_ocid
  region              = var.region
  auth                = var.auth
  config_file_profile = var.oci_profile
}

# --- Data sources ---

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

data "oci_core_images" "ol8" {
  compartment_id           = var.tenancy_ocid
  operating_system         = "Oracle Linux"
  operating_system_version = "8"
  shape                    = var.instance_shape
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"

  filter {
    name   = "display_name"
    values = ["^Oracle-Linux-8\\.\\d+-aarch64-.*"]
    regex  = true
  }
}

# --- Network: VCN, subnets, gateways ---

resource "oci_core_vcn" "workshop" {
  compartment_id = var.mgmt_compartment_ocid
  display_name   = "ociguana-mgmt-vcn"
  cidr_blocks    = ["10.200.0.0/16"]
  dns_label      = "ociguanamgmt"
}

resource "oci_core_internet_gateway" "igw" {
  compartment_id = var.mgmt_compartment_ocid
  vcn_id         = oci_core_vcn.workshop.id
  display_name   = "ociguana-mgmt-igw"
  enabled        = true
}

resource "oci_core_route_table" "public" {
  compartment_id = var.mgmt_compartment_ocid
  vcn_id         = oci_core_vcn.workshop.id
  display_name   = "ociguana-mgmt-public-rt"

  route_rules {
    network_entity_id = oci_core_internet_gateway.igw.id
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
  }
}

# Public subnet — for the load balancer
resource "oci_core_subnet" "lb" {
  compartment_id             = var.mgmt_compartment_ocid
  vcn_id                     = oci_core_vcn.workshop.id
  display_name               = "ociguana-mgmt-lb-subnet"
  cidr_block                 = "10.200.0.0/24"
  dns_label                  = "lb"
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.lb.id]
  prohibit_public_ip_on_vnic = false
}

# Private subnet — for the server instance
resource "oci_core_nat_gateway" "nat" {
  compartment_id = var.mgmt_compartment_ocid
  vcn_id         = oci_core_vcn.workshop.id
  display_name   = "ociguana-mgmt-nat"
}

resource "oci_core_route_table" "private" {
  compartment_id = var.mgmt_compartment_ocid
  vcn_id         = oci_core_vcn.workshop.id
  display_name   = "ociguana-mgmt-private-rt"

  route_rules {
    network_entity_id = oci_core_nat_gateway.nat.id
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
  }
}

resource "oci_core_subnet" "server" {
  compartment_id             = var.mgmt_compartment_ocid
  vcn_id                     = oci_core_vcn.workshop.id
  display_name               = "ociguana-mgmt-server-subnet"
  cidr_block                 = "10.200.1.0/24"
  dns_label                  = "server"
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.server.id]
  prohibit_public_ip_on_vnic = true
}

# --- Security Lists ---

resource "oci_core_security_list" "lb" {
  compartment_id = var.mgmt_compartment_ocid
  vcn_id         = oci_core_vcn.workshop.id
  display_name   = "ociguana-mgmt-lb-seclist"

  ingress_security_rules {
    protocol    = "6" # TCP
    source      = "0.0.0.0/0"
    source_type = "CIDR_BLOCK"
    tcp_options {
      min = 443
      max = 443
    }
  }

  ingress_security_rules {
    protocol    = "6"
    source      = "0.0.0.0/0"
    source_type = "CIDR_BLOCK"
    tcp_options {
      min = 80
      max = 80
    }
  }

  egress_security_rules {
    protocol         = "6"
    destination      = "10.200.1.0/24"
    destination_type = "CIDR_BLOCK"
    tcp_options {
      min = 9000
      max = 9000
    }
  }
}

resource "oci_core_security_list" "server" {
  compartment_id = var.mgmt_compartment_ocid
  vcn_id         = oci_core_vcn.workshop.id
  display_name   = "ociguana-mgmt-server-seclist"

  ingress_security_rules {
    protocol    = "6"
    source      = "10.200.0.0/24"
    source_type = "CIDR_BLOCK"
    tcp_options {
      min = 9000
      max = 9000
    }
  }

  ingress_security_rules {
    protocol    = "6"
    source      = "0.0.0.0/0"
    source_type = "CIDR_BLOCK"
    tcp_options {
      min = 22
      max = 22
    }
  }

  egress_security_rules {
    protocol         = "all"
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
  }
}

# --- SSH Key (auto-generated) ---

resource "tls_private_key" "ssh" {
  algorithm = "RSA"
  rsa_bits  = 4096
}

resource "local_file" "ssh_private_key" {
  content         = tls_private_key.ssh.private_key_pem
  filename        = "${path.root}/ociguana-server-ssh.pem"
  file_permission = "0600"
}

# --- Code Deploy Bucket ---

data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.tenancy_ocid
}

resource "oci_objectstorage_bucket" "deploy" {
  compartment_id = var.mgmt_compartment_ocid
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "ociguana-deploy"
  access_type    = "NoPublicAccess"
}

# --- Compute Instance ---

resource "oci_core_instance" "server" {
  compartment_id      = var.mgmt_compartment_ocid
  display_name        = "ociguana-workshop-server"
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[0].name
  shape               = var.instance_shape

  shape_config {
    ocpus         = var.instance_ocpus
    memory_in_gbs = var.instance_memory_gb
  }

  source_details {
    source_type = "image"
    source_id   = data.oci_core_images.ol8.images[0].id
  }

  create_vnic_details {
    subnet_id        = oci_core_subnet.server.id
    assign_public_ip = false
    display_name     = "ociguana-server-vnic"
  }

  metadata = {
    ssh_authorized_keys = tls_private_key.ssh.public_key_openssh
    user_data = base64encode(templatefile("${path.module}/cloud-init.yaml", {
      admin_passphrase        = var.admin_passphrase
      workshop_compartment_id = var.workshop_compartment_ocid
      tenancy_ocid            = var.tenancy_ocid
      region                  = var.region
      namespace               = data.oci_objectstorage_namespace.ns.namespace
      bucket_name             = oci_objectstorage_bucket.deploy.name
      account_tier            = var.account_tier
      ocir_prefix             = var.ocir_prefix
      ocir_public_prefix      = var.ocir_public_prefix
      shared_vault_id                  = var.shared_vault_id
      shared_vault_management_endpoint = var.shared_vault_management_endpoint
      shared_vault_crypto_endpoint     = var.shared_vault_crypto_endpoint
    }))
  }

  instance_options {
    are_legacy_imds_endpoints_disabled = false
  }

  # data.oci_core_images.ol8 always resolves to the latest matching image, which
  # drifts out from under a live instance over time. OCI's in-place image swap
  # then fails validating the new image's default boot volume size against the
  # current minimum (observed: "47GB" vs. the 50GB floor). The image should only
  # matter at initial creation, so ignore drift here instead of fighting it.
  lifecycle {
    ignore_changes = [source_details]
  }
}

# --- TLS Certificate ---
# Real trusted cert for ociguana.com, issued out-of-band via
# `certbot certonly --dns-route53 -d ociguana.com` and dropped in ./certs
# (gitignored via the repo-wide *.pem rule). certificate_name embeds a hash
# of the cert content so each renewal gets a distinct OCI certificate
# resource and rotates via create_before_destroy without a name collision.

locals {
  tls_cert_dir = "${path.module}/certs"
}

# --- Load Balancer ---

resource "oci_load_balancer_load_balancer" "workshop" {
  compartment_id = var.mgmt_compartment_ocid
  display_name   = "ociguana-workshop-lb"
  shape          = var.lb_shape
  subnet_ids     = [oci_core_subnet.lb.id]

  dynamic "shape_details" {
    for_each = var.lb_shape == "flexible" ? [1] : []
    content {
      minimum_bandwidth_in_mbps = var.lb_min_bandwidth_mbps
      maximum_bandwidth_in_mbps = var.lb_max_bandwidth_mbps
    }
  }

  is_private = false
}

resource "oci_load_balancer_backend_set" "workshop" {
  load_balancer_id = oci_load_balancer_load_balancer.workshop.id
  name             = "ociguana-backend-set"
  policy           = "ROUND_ROBIN"

  health_checker {
    protocol          = "HTTP"
    url_path          = "/health"
    port              = 9000
    return_code       = 200
    interval_ms       = 10000
    timeout_in_millis = 3000
    retries           = 3
  }

  session_persistence_configuration {
    cookie_name = "session"
  }
}

resource "oci_load_balancer_backend" "server" {
  load_balancer_id = oci_load_balancer_load_balancer.workshop.id
  backendset_name  = oci_load_balancer_backend_set.workshop.name
  ip_address       = oci_core_instance.server.private_ip
  port             = 9000
}

resource "oci_load_balancer_certificate" "workshop" {
  load_balancer_id   = oci_load_balancer_load_balancer.workshop.id
  certificate_name   = "ociguana-workshop-cert-${substr(sha256(file("${local.tls_cert_dir}/fullchain.pem")), 0, 10)}"
  public_certificate = file("${local.tls_cert_dir}/fullchain.pem")
  private_key        = file("${local.tls_cert_dir}/privkey.pem")
  ca_certificate     = file("${local.tls_cert_dir}/chain.pem")

  lifecycle {
    create_before_destroy = true
  }
}

resource "oci_load_balancer_listener" "https" {
  load_balancer_id         = oci_load_balancer_load_balancer.workshop.id
  name                     = "https"
  default_backend_set_name = oci_load_balancer_backend_set.workshop.name
  port                     = 443
  protocol                 = "HTTP"

  ssl_configuration {
    certificate_name        = oci_load_balancer_certificate.workshop.certificate_name
    verify_peer_certificate = false
  }

  # Keep long-lived attacker-shell WebSocket connections alive (default is 60s).
  connection_configuration {
    idle_timeout_in_seconds = 600
  }
}

resource "oci_load_balancer_listener" "http_redirect" {
  load_balancer_id         = oci_load_balancer_load_balancer.workshop.id
  name                     = "http-redirect"
  default_backend_set_name = oci_load_balancer_backend_set.workshop.name
  port                     = 80
  protocol                 = "HTTP"

  rule_set_names = [oci_load_balancer_rule_set.redirect_to_https.name]
}

resource "oci_load_balancer_rule_set" "redirect_to_https" {
  load_balancer_id = oci_load_balancer_load_balancer.workshop.id
  name             = "redirect_to_https"

  items {
    action      = "REDIRECT"
    description = "Redirect HTTP to HTTPS"

    conditions {
      attribute_name  = "PATH"
      attribute_value = "/"
      operator        = "FORCE_LONGEST_PREFIX_MATCH"
    }

    redirect_uri {
      protocol = "HTTPS"
      port     = 443
      host     = "{host}"
      path     = "{path}"
      query    = "{query}"
    }

    response_code = 301
  }
}
