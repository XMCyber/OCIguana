resource "oci_core_vcn" "app" {
  compartment_id = oci_identity_compartment.app.id
  display_name   = "ociguana-agent-vcn"
  cidr_blocks    = ["10.3.0.0/16"]
  dns_label      = "agentvcn"
}

resource "oci_core_internet_gateway" "app" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-agent-igw"
  enabled        = true
}

resource "oci_core_nat_gateway" "app" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-agent-natgw"
}

resource "oci_core_route_table" "public" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-agent-public-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_internet_gateway.app.id
  }
}

resource "oci_core_route_table" "private" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-agent-private-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_nat_gateway.app.id
  }
}

# Public subnet security list: SSH from internet only
resource "oci_core_security_list" "bastion" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-agent-bastion-sl"

  ingress_security_rules {
    source   = "0.0.0.0/0"
    protocol = "6"
    tcp_options {
      min = 22
      max = 22
    }
  }

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
    stateless   = false
  }
}

# Private subnet security list: allow 8080 from VCN, all egress
resource "oci_core_security_list" "app" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-agent-app-sl"

  ingress_security_rules {
    source   = "10.3.0.0/16"
    protocol = "6"
    tcp_options {
      min = 8080
      max = 8080
    }
  }

  ingress_security_rules {
    source   = "10.3.0.0/16"
    protocol = "6"
    tcp_options {
      min = 22
      max = 22
    }
  }

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
    stateless   = false
  }
}

# Functions subnet security list: egress only
resource "oci_core_security_list" "fn" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-agent-fn-sl"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
    stateless   = false
  }
}

resource "oci_core_subnet" "public" {
  compartment_id             = oci_identity_compartment.app.id
  vcn_id                     = oci_core_vcn.app.id
  display_name               = "ociguana-agent-public-subnet"
  cidr_block                 = "10.3.0.0/24"
  dns_label                  = "pubsub"
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.bastion.id]
  prohibit_public_ip_on_vnic = false
}

resource "oci_core_subnet" "private" {
  compartment_id             = oci_identity_compartment.app.id
  vcn_id                     = oci_core_vcn.app.id
  display_name               = "ociguana-agent-private-subnet"
  cidr_block                 = "10.3.1.0/24"
  dns_label                  = "privsub"
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.app.id]
  prohibit_public_ip_on_vnic = true
}

resource "oci_core_subnet" "functions" {
  compartment_id             = oci_identity_compartment.app.id
  vcn_id                     = oci_core_vcn.app.id
  display_name               = "ociguana-agent-fn-subnet"
  cidr_block                 = "10.3.2.0/24"
  dns_label                  = "fnsub"
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.fn.id]
  prohibit_public_ip_on_vnic = true
}
