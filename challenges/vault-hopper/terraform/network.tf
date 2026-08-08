resource "oci_core_vcn" "app" {
  compartment_id = oci_identity_compartment.app.id
  display_name   = "ociguana-app-vcn"
  cidr_blocks    = ["10.2.0.0/16"]
  dns_label      = "appvcn"
}

resource "oci_core_internet_gateway" "app" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-app-igw"
  enabled        = true
}

data "oci_core_services" "all" {
  filter {
    name   = "name"
    values = ["All .* Services In Oracle Services Network"]
    regex  = true
  }
}

resource "oci_core_service_gateway" "app" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-app-sgw"

  services {
    service_id = data.oci_core_services.all.services[0].id
  }
}

resource "oci_core_route_table" "fn_private" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-fn-private-rt"

  route_rules {
    destination       = data.oci_core_services.all.services[0].cidr_block
    destination_type  = "SERVICE_CIDR_BLOCK"
    network_entity_id = oci_core_service_gateway.app.id
  }
}

resource "oci_core_subnet" "fn_subnet" {
  compartment_id             = oci_identity_compartment.app.id
  vcn_id                     = oci_core_vcn.app.id
  display_name               = "ociguana-fn-subnet"
  cidr_block                 = "10.2.1.0/24"
  dns_label                  = "fnsub"
  route_table_id             = oci_core_route_table.fn_private.id
  security_list_ids          = [oci_core_security_list.fn.id]
  prohibit_public_ip_on_vnic = true
}

resource "oci_core_security_list" "fn" {
  compartment_id = oci_identity_compartment.app.id
  vcn_id         = oci_core_vcn.app.id
  display_name   = "ociguana-fn-sl"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
    stateless   = false
  }
}
