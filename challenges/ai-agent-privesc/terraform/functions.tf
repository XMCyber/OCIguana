resource "oci_functions_application" "agent_app" {
  compartment_id = oci_identity_compartment.app.id
  display_name   = "ociguana-agent-functions"
  subnet_ids     = [oci_core_subnet.functions.id]
}

resource "oci_functions_function" "iam_helper" {
  application_id     = oci_functions_application.agent_app.id
  display_name       = "iam-helper"
  memory_in_mbs      = 256
  timeout_in_seconds = 60
  image              = "${var.ocir_prefix}/ociguana-iam-helper:latest"

  config = {
    TENANCY_OCID = var.tenancy_ocid
  }
}

resource "oci_functions_function" "url_fetcher" {
  application_id     = oci_functions_application.agent_app.id
  display_name       = "url-fetcher"
  memory_in_mbs      = 256
  timeout_in_seconds = 30
  image              = "${var.ocir_prefix}/ociguana-url-fetcher:latest"
}
