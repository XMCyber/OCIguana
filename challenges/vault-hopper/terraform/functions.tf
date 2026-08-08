resource "oci_functions_application" "proxy_app" {
  compartment_id = oci_identity_compartment.app.id
  display_name   = "ociguana-proxy-app"
  subnet_ids     = [oci_core_subnet.fn_subnet.id]
}

resource "oci_functions_function" "proxy" {
  application_id = oci_functions_application.proxy_app.id
  display_name   = "data-fetcher"
  memory_in_mbs  = 256
  timeout_in_seconds = 60
  image          = "${var.ocir_prefix}/ociguana-data-fetcher:latest"

  config = {
    DEFAULT_BUCKET_NS = data.oci_objectstorage_namespace.ns.namespace
  }
}
