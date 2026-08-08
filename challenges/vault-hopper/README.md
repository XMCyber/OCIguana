# Scenario 3: Cross-Compartment Policy Union Exploitation via pOliCI

**Difficulty:** Moderate-Hard | **Type:** IAM Policy Analysis + Serverless Pivot | **OCI-unique:** Policy additivity across compartment hierarchy, `use keys` verb scope, pOliCI-driven reconnaissance

## The Story

A development team uses OCI Functions to process encrypted data. Security hardened the function's KMS access: the policy in the secrets compartment restricts `use keys` to a single operational key using a `where target.key.id` condition. The encrypted flag uses a separate data key that appears inaccessible.

But an old "legacy migration" policy at the parent compartment level still grants unrestricted `use keys` access to the secrets compartment. OCI policies are purely additive — the unconditional parent-level grant unions with the restrictive child-level policy, making the data key accessible for decrypt. You must discover this cross-compartment policy delta and exploit it.

## What Makes This OCI-Specific

OCI evaluates IAM policies as a **pure union of all matching Allow statements**. Unlike systems where a more-specific policy might override a broader one, in OCI:

- A conditional `Allow` (with `where` clause) does NOT negate or restrict an unconditional `Allow` at a different compartment level
- Multiple `Allow` statements targeting the same principal and resource are **cumulative** — the most permissive combination wins
- A policy attached to a parent compartment applies to all its child compartments

This means that a security restriction at one compartment level can be silently overridden by a broader policy higher in the hierarchy. The only way to get a complete picture is to enumerate policies at ALL accessible compartment levels and compute their union — which is exactly what pOliCI does.

**Comparison with other providers:**

| Aspect | OCI | AWS | GCP |
|--------|-----|-----|-----|
| Policy evaluation | Pure additive (union of Allows) | Explicit Deny > Allow > Default Deny | Binding-level inheritance with org policies |
| Compartment hierarchy | Policies at parent apply to all children | Resource policies are per-resource | Folder-level policies inherit downward |
| Fine-grained KMS | `where target.key.id` conditions possible but easily overridden by unconditional grants | `kms:Encrypt` and `kms:Decrypt` are separate actions | Separate encrypt/decrypt permissions |

## Background

### pOliCI

pOliCI is an OCI policy analysis tool that parses policy statements, expands them against Oracle's permission reference data, and computes effective permissions per principal. In this challenge, you use it in `local` mode — paste collected policy statements into `data/statements.txt` and run `uv run main.py local` to see the full effective permissions including cross-compartment grants.

### OCI Policy Additivity

When OCI evaluates whether a principal can perform an action, it collects ALL matching `Allow` statements from ALL policies in the applicable compartment hierarchy. If ANY matching statement permits the action (regardless of other statements having conditions), the action is allowed.

### Compartment-Scoped Dynamic Groups

A dynamic group matching `resource.type = 'fnfunc', resource.compartment.id = '...'` grants the same permissions to **every function** in that compartment via any policy that references the dynamic group.

## Kill Chain

```
1. Authenticate             → use attacker API key from terraform output
2. Enumerate compartments   → find parent ("ociguana-vault-hopper"), app, secrets
3. Inspect dynamic groups   → find broad matching rule (all functions in app compartment)
4. Inspect policies (parent)   → see restrictive policy (use keys WHERE target.key.id = key-A)
5. Spot the delta              → see broad "legacy" policy (use keys, NO condition — the vuln)
6. Run pOliCI (local mode)  → compute effective permissions → KEY_DECRYPT on ALL keys
7. Invoke list_buckets      → discover "ociguana-fn-encrypted-data" bucket
8. Invoke read_object       → download flag.enc + README.txt (key-B OCID, crypto endpoint)
9. Invoke kms_decrypt       → decrypt flag.enc using key-B → FLAG
```

## Starting Point

- IAM user credentials (`ociguana-fn-attacker`) with `use fn-invocation` and `inspect policies` across the compartment hierarchy
- pOliCI pre-installed

## Goal

Decrypt `flag.enc` from the `ociguana-fn-encrypted-data` bucket using the data key (key-B), despite the restrictive policy suggesting access is limited to key-A only.

## Infrastructure

| Resource | Purpose |
|---|---|
| Compartment `ociguana-vault-hopper` | Parent compartment (contains the broad "legacy" policy) |
| Compartment `ociguana-app` | Contains the Functions application |
| Compartment `ociguana-secrets` | Contains KMS keys and encrypted data bucket (the vault itself is a shared platform resource) |
| VCN + Service Gateway | Functions access OCI APIs via Oracle Services Network |
| OCI Functions application | Hosts the `data-fetcher` function |
| `data-fetcher` function | Proxy with fetch_url, read_object, list_buckets, kms_encrypt, kms_decrypt |
| Dynamic group | `ALL {resource.type = 'fnfunc', resource.compartment.id = '...'}` |
| Policy (restrictive) | `use keys WHERE target.key.id = key-A` — the "secure" restriction |
| Policy (legacy) | `use keys` — no condition, the vulnerability |
| KMS key-A (ops) | Operational key, explicitly permitted by restrictive policy |
| KMS key-B (data) | Data encryption key, encrypts the flag — appears inaccessible |
| Object Storage bucket | Contains `flag.enc` and `README.txt` |
| IAM user + group | Attacker with function invoke + IAM inspect permissions |

## Deployment

```bash
# 1. Build and push the function image to OCIR
cd challenges/vault-hopper/proxy-func
fn build
docker tag <image> <region>.ocir.io/<namespace>/ociguana-data-fetcher:latest
docker push <region>.ocir.io/<namespace>/ociguana-data-fetcher:latest

# 2. Deploy the Terraform
cd ../terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your OCI details
terraform init && terraform apply
```

## Function API

The `data-fetcher` function accepts JSON payloads:

**List buckets in a compartment:**
```json
{
  "action": "list_buckets",
  "compartment_id": "ocid1.compartment..."
}
```

**Read an object from Object Storage:**
```json
{
  "action": "read_object",
  "namespace": "...",
  "bucket": "ociguana-fn-encrypted-data",
  "object": "flag.enc"
}
```

**Decrypt ciphertext using KMS:**
```json
{
  "action": "kms_decrypt",
  "ciphertext": "<base64-ciphertext>",
  "key_id": "ocid1.key...",
  "crypto_endpoint": "https://...-crypto.kms.<region>.oraclecloud.com"
}
```

## Invocation Example

```bash
oci fn function invoke \
  --function-id <function_ocid> \
  --body '{"action": "list_buckets", "compartment_id": "<secrets_compartment_ocid>"}' \
  --file -
```

## Files

```
vault-hopper/
├── README.md
├── SOLUTION.md                  # Full walkthrough
├── exploit.py                   # Automated exploit script
├── proxy-func/
│   ├── func.py                  # Function code (fetch_url, read_object, list_buckets, kms_encrypt, kms_decrypt)
│   ├── func.yaml
│   ├── requirements.txt
│   └── Dockerfile
└── terraform/
    ├── provider.tf
    ├── variables.tf
    ├── compartments.tf          # 3-level hierarchy (parent → app + secrets)
    ├── network.tf               # Service Gateway (no NAT — always-free compatible)
    ├── functions.tf
    ├── iam.tf                   # Split policies: restrictive (child) + broad (parent)
    ├── storage.tf               # Two KMS keys + encrypted flag bucket
    ├── outputs.tf
    ├── attacker-config.tpl
    └── terraform.tfvars.example
```

## Key OCI Concepts

- **Policy Additivity:** Multiple Allow statements are unioned — a broad unconditional grant overrides restrictive conditions elsewhere
- **Compartment Hierarchy:** Policies at a parent compartment apply to all children
- **`where target.key.id` Conditions:** Scope KMS access to specific keys — but ineffective when a broader policy exists
- **Resource Principals:** Functions get RPST-based identity via dynamic group membership
- **Service Gateway:** Functions access OCI APIs without NAT (always-free)

## Mitigations

- Audit policies at ALL compartment levels, not just the resource compartment — use pOliCI or OCI Cloud Guard
- Remove stale "legacy" or "migration" policies when the project they served is complete
- Use explicit deny policies (at tenancy level) to enforce restrictions that cannot be overridden by Allow statements
- Scope dynamic group rules to specific function OCIDs when possible
- Implement policy-as-code reviews in CI/CD to catch overly-broad grants before deployment

## Disclaimer

This scenario is **intentionally misconfigured** and must only be deployed in isolated, controlled environments for security training and CTF purposes.
