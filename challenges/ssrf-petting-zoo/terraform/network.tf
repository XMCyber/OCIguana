resource "oci_core_vcn" "petting_zoo" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  display_name   = "ociguana-petting-zoo-vcn"
  cidr_blocks    = ["10.0.0.0/16"]
  dns_label      = "pettingzoo"
}

resource "oci_core_internet_gateway" "petting_zoo" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  vcn_id         = oci_core_vcn.petting_zoo.id
  display_name   = "ociguana-petting-zoo-igw"
  enabled        = true
}

resource "oci_core_nat_gateway" "petting_zoo" {
  count          = var.use_nat_gateway ? 1 : 0
  compartment_id = oci_identity_compartment.petting_zoo.id
  vcn_id         = oci_core_vcn.petting_zoo.id
  display_name   = "ociguana-petting-zoo-natgw"
}

# --- Public subnet (bastion) ---

resource "oci_core_route_table" "public" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  vcn_id         = oci_core_vcn.petting_zoo.id
  display_name   = "ociguana-public-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_internet_gateway.petting_zoo.id
  }
}

resource "oci_core_security_list" "bastion" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  vcn_id         = oci_core_vcn.petting_zoo.id
  display_name   = "ociguana-bastion-sl"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
    stateless   = false
  }

  ingress_security_rules {
    source    = "0.0.0.0/0"
    protocol  = "6"
    stateless = false
    tcp_options {
      min = 22
      max = 22
    }
  }
}

resource "oci_core_subnet" "public" {
  compartment_id             = oci_identity_compartment.petting_zoo.id
  vcn_id                     = oci_core_vcn.petting_zoo.id
  display_name               = "ociguana-bastion-subnet"
  cidr_block                 = "10.0.0.0/24"
  dns_label                  = "bastion"
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.bastion.id]
  prohibit_public_ip_on_vnic = false
}

# --- Private subnet (petting zoo app) - used when NAT gateway is available ---

resource "oci_core_route_table" "private" {
  count          = var.use_nat_gateway ? 1 : 0
  compartment_id = oci_identity_compartment.petting_zoo.id
  vcn_id         = oci_core_vcn.petting_zoo.id
  display_name   = "ociguana-private-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_nat_gateway.petting_zoo[0].id
  }
}

resource "oci_core_security_list" "app" {
  compartment_id = oci_identity_compartment.petting_zoo.id
  vcn_id         = oci_core_vcn.petting_zoo.id
  display_name   = "ociguana-app-sl"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
    stateless   = false
  }

  # SSH from bastion subnet
  ingress_security_rules {
    source    = "10.0.0.0/24"
    protocol  = "6"
    stateless = false
    tcp_options {
      min = 22
      max = 22
    }
  }

  # App port from VCN
  ingress_security_rules {
    source    = "10.0.0.0/16"
    protocol  = "6"
    stateless = false
    tcp_options {
      min = 8080
      max = 8080
    }
  }
}

resource "oci_core_subnet" "private" {
  count                      = var.use_nat_gateway ? 1 : 0
  compartment_id             = oci_identity_compartment.petting_zoo.id
  vcn_id                     = oci_core_vcn.petting_zoo.id
  display_name               = "ociguana-app-subnet"
  cidr_block                 = "10.0.1.0/24"
  dns_label                  = "app"
  route_table_id             = oci_core_route_table.private[0].id
  security_list_ids          = [oci_core_security_list.app.id]
  prohibit_public_ip_on_vnic = true
}

# --- App subnet (public, no public IP) - used on Always Free without NAT gateway ---

resource "oci_core_subnet" "app_public" {
  count                      = var.use_nat_gateway ? 0 : 1
  compartment_id             = oci_identity_compartment.petting_zoo.id
  vcn_id                     = oci_core_vcn.petting_zoo.id
  display_name               = "ociguana-app-subnet"
  cidr_block                 = "10.0.1.0/24"
  dns_label                  = "app"
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.app.id]
  prohibit_public_ip_on_vnic = false
}

locals {
  app_subnet_id = var.use_nat_gateway ? oci_core_subnet.private[0].id : oci_core_subnet.app_public[0].id
}
