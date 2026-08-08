# Scenario 1: Instance Principal Takeover via SSRF

**Difficulty:** Easy | **Type:** Web App + SSRF + Cloud IAM | **OCI-unique:** Instance Principals, IMDSv1 misconfiguration, PEM request signing

## The Story

A(sk)nimal is a zoo exhibit on OCI where each animal can answer questions by fetching knowledge from the internet. Most animals use Wikipedia, but the **Mystery Animal** lets visitors supply *any* URL as a knowledge source -- a classic **Server-Side Request Forgery (SSRF)** vulnerability.

## What Makes This OCI-Specific

OCI's IMDS exposes **raw PEM certificates and a private key** at `/opc/v1/identity/`. The attacker must use these — including the **intermediate certificate** — to **sign API requests** using OCI's HTTP signature protocol and obtain a federation token. The core vulnerability here is that **IMDSv1 is enabled**, meaning the metadata endpoints respond to unauthenticated GET requests with no special headers required. In contrast, other cloud providers expose temporary bearer credentials (access keys + session tokens) that can be used directly in API calls — OCI's certificate-based flow is a fundamentally different post-exploitation workflow.

## Background

### OCI Instance Metadata Service (IMDS)

Every OCI compute instance has access to a link-local metadata endpoint at `169.254.169.254`. This service exposes instance configuration, network details, and - critically - the instance's identity credentials. OCI supports two IMDS versions: v1 responds to unauthenticated GET requests, while v2 requires an `Authorization: Bearer Oracle` header on every request. Note that OCI's v2 header is static and well-known (unlike other providers' token-exchange mechanisms), making it trivial to include in SSRF payloads if the attacker knows to add it.

### Instance Principals & Certificates

OCI's IMDS identity endpoint (`/opc/v1/identity/`) exposes three PEM files: `cert.pem` (the instance's leaf certificate), `key.pem` (the corresponding RSA private key), and `intermediate.pem` (the CA intermediate certificate, required to sign federation requests). Together, these form the instance's **instance principal** - its cryptographic identity. There are no access keys or tokens to copy-paste; the attacker must use these materials to obtain a federation token and then sign API calls. Other cloud providers take a different approach — their metadata services yield temporary bearer credentials that are directly usable in SDK/CLI calls without additional cryptographic steps.

### OCI HTTP Request Signing

OCI API authentication requires every request to carry an `Authorization` header containing an RSA-SHA256 signature. The signature is computed over a set of headers: `(request-target)`, `host`, `date`, and for POST/PUT requests, `content-length`, `content-type`, and `x-content-sha256`. The `keyId` field in the Authorization header identifies who is signing - for instance principals, this is derived from the certificate's fingerprint and tenancy metadata. This means that even after stealing the PEM files via SSRF, the attacker must implement the full signing protocol to make any API call. There is no bearer token shortcut.

### Federation Tokens

In practice, the instance principal workflow involves an extra step: the cert and key are first exchanged for a short-lived **federation token** by calling the OCI auth service (`auth.<region>.oraclecloud.com`). This token (an X509FederationClient response) is then used in subsequent API request signing. The token has a short TTL and must be refreshed periodically. The OCI SDK handles this transparently, but an attacker working manually must replicate this exchange.

## Starting Point

- URL to the A(sk)nimal web application (port 8080)

## Goal

Read `flag.txt` from the private Object Storage bucket.

## Infrastructure

| Resource | Purpose |
|---|---|
| VCN + subnet + security list | Network with port 8080 open |
| Compute instance | Runs the A(sk)nimal app (Oracle Linux + Docker) |
| Dynamic group | `instance.id = '<ocid>'` -- binds the instance |
| IAM policy | `allow dynamic-group ... to read objects ...` |
| Object Storage bucket | Private bucket with `flag.txt` |

## Deployment

**Estimated time:** ~3 minutes

```bash
cd challenges/ssrf-petting-zoo/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your OCI details
terraform init && terraform apply
```

## Running Locally (no OCI)

```bash
cd challenges/ssrf-petting-zoo
pip install -r requirements.txt
python app/server.py
# Open http://localhost:8080
```

## Files

```
ssrf-petting-zoo/
├── README.md
├── SOLUTION.md                  # Full walkthrough with example outputs
├── exploit.py                   # Automated exploit script
├── Dockerfile
├── requirements.txt
├── oci-imds-openapi.json        # OpenAPI spec for OCI IMDS endpoints
├── k8s-serviceaccount-openapi.json
├── app/
│   ├── server.py                # Flask backend (vulnerable endpoint)
│   ├── templates/index.html
│   └── static/
│       ├── style.css
│       └── app.js
└── terraform/
    ├── provider.tf
    ├── variables.tf
    ├── network.tf
    ├── compute.tf
    ├── iam.tf
    ├── storage.tf
    ├── cloud-init.yaml          # Cloud-init config for app instance
    ├── outputs.tf
    └── terraform.tfvars.example
```

## SSRF Payloads

| Target | URL |
|---|---|
| Instance metadata | `http://169.254.169.254/opc/v1/instance/` |
| Identity cert | `http://169.254.169.254/opc/v1/identity/cert.pem` |
| Identity key | `http://169.254.169.254/opc/v1/identity/key.pem` |
| Intermediate cert | `http://169.254.169.254/opc/v1/identity/intermediate.pem` |
| VNICs | `http://169.254.169.254/opc/v1/vnics/` |

> **Note:** IMDSv1 is the vulnerability here — it responds to plain GET requests with no authentication. All payloads above use v1 endpoints. For a harder variant, disable IMDSv1 (`are_legacy_imds_endpoints_disabled = true`) and require the attacker to inject the `Authorization: Bearer Oracle` header to hit the v2 endpoints instead.

## Disclaimer

This application is **intentionally vulnerable** and must only be deployed in isolated, controlled environments for security training and CTF purposes.
