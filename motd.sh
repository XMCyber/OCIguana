#!/bin/bash
cat <<'EOF'

  OCIguana Attack Shell
  ─────────────────────
  oci        OCI CLI — query resources, policies, vaults       oci --help
  terraform  Inspect deployed infrastructure state             terraform show
  ssh        Connect to challenge instances                    ssh -i /app/keys/.../<key>.pem opc@<ip>
  curl/jq    HTTP requests + JSON parsing                      curl -s <url> | jq .
  polici     OCI policy analysis                               polici local

  Keys:          /app/keys/<challenge>/
  Workshop UI:   http://localhost:9000

EOF
