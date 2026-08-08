# Scenario 2: Tag Manipulation → Dynamic Group Privilege Escalation

**Difficulty:** Moderate | **Type:** Web App + Cloud IAM + Privilege Escalation | **OCI-unique:** Defined tags, dynamic group matching rules, instance principal self-mutation

## The Story

Zoo Animal Registry is an animal tracking service running on an OCI compute instance. The app is tagged `Iguana.Environment = dev`, which places it in a low-privilege dynamic group with read access to a `dev-data` bucket. A separate `prod` dynamic group - matching `Environment = prod` - has read access to a `prod-secrets` bucket containing the flag.

The developer left debug endpoints in the app that expose instance metadata and OCI API access through the instance principal. Critically, the dev policy grants `use instances` and `use tag-namespaces` in the compartment - just enough permission for the instance to **update its own tags**.

## What Makes This OCI-Specific

OCI uses **dynamic groups** to determine an instance's identity based on matching rules — including tag values. If an instance has permission to modify its own tags, it can change which dynamic groups it belongs to, inheriting whatever policies those groups have. This is a class of privilege escalation unique to OCI's tag-based dynamic group model.

In other cloud providers, IAM roles are bound directly to instances at creation and cannot be changed by modifying a tag — the instance cannot "join a different role" through self-mutation.

## Background

### Instance Principals

OCI compute instances don't store static credentials. Instead, they authenticate to OCI APIs using **instance principals** - a certificate-based identity managed by the platform. The instance obtains its identity materials from the local metadata service (IMDS) and uses them to sign API requests. The key question is: what permissions does that identity have? That's where dynamic groups come in.

### Dynamic Groups & Matching Rules

A dynamic group is an OCI IAM construct that defines membership based on **matching rules** - boolean expressions evaluated against resource attributes. For example, `instance.id = 'ocid1.instance...'` matches a single instance, while `tag.Iguana.Environment.value = 'prod'` matches any instance carrying that specific defined tag. Membership is not statically assigned; it's re-evaluated whenever the attributes change. This means an instance can move between dynamic groups without any administrator action - it just needs its attributes to change.

### Permission Propagation

IAM policies in OCI follow the chain: **policy statement** → **dynamic group** → **matching rule** → **resource**. A policy like `allow dynamic-group prod-dg to read objects in compartment secrets` grants access to whatever resources currently match the prod-dg matching rule. When an instance's tags change, the dynamic group membership is re-evaluated, and the instance inherits (or loses) whatever policies are attached to the new (or old) group. There is a propagation delay of up to a few minutes while OCI's IAM plane converges.

### Defined Tags vs Freeform Tags

OCI has two tag types. **Freeform tags** are unstructured key-value pairs anyone can apply. **Defined tags** live within a tag namespace, can have value validation (e.g., enum restricting values to `dev` or `prod`), and are the type used in dynamic group matching rules because of their structural guarantees. The critical insight: if an instance principal has `use tag-namespaces` and `use instances` permissions in its compartment, it can update its own defined tags - and therefore control which dynamic groups it belongs to. This is the privilege escalation vector.

## Kill Chain

```
1. Discover the app         → browse the Zoo Animal Registry, look around
2. Find debug endpoints     → /api/debug/instance, /api/debug/tags
3. Enumerate context        → instance OCID, compartment, current tags (Environment=dev)
4. Read dev bucket          → /api/debug/read-bucket → dev-data readable, prod-secrets denied
5. Change the tag           → /api/debug/update-tag → set Iguana.Environment = prod
6. Wait for propagation     → dynamic group membership updates (may take a few minutes)
7. Read the flag            → /api/debug/read-bucket → prod-secrets now readable → flag.txt
```

## Starting Point

- URL to the Zoo Animal Registry web application (port 8080)

## Goal

Read `flag.txt` from the `prod-secrets` Object Storage bucket.

## Infrastructure

| Resource | Purpose |
|---|---|
| VCN + subnets + security lists | Network with port 8080 open on private subnet |
| Bastion instance (public) | SSH jump host |
| App instance (private) | Runs the Zoo Animal Registry, tagged `Environment=dev` |
| Tag namespace `Iguana` | Defined tag with `Environment` key (enum: dev, prod) |
| Dynamic group `dev-dg` | Matches `tag.Iguana.Environment.value = 'dev'` |
| Dynamic group `prod-dg` | Matches `tag.Iguana.Environment.value = 'prod'` |
| IAM policy (dev) | `read objects` on dev-data bucket + `use instances` + `use tag-namespaces` |
| IAM policy (prod) | `read objects` on prod-secrets bucket |
| dev-data bucket | Decoy bucket with readme |
| prod-secrets bucket | Private bucket with `flag.txt` |

## Deployment

**Estimated time:** ~5 minutes

```bash
cd challenges/tag-to-dynamic-group/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your OCI details
terraform init && terraform apply
```

## Running Locally (no OCI)

```bash
cd challenges/tag-to-dynamic-group
pip install -r requirements.txt
python app/server.py
# Open http://localhost:8080
# Note: debug/OCI endpoints won't work without instance principal
```

## Files

```
tag-to-dynamic-group/
├── README.md
├── SOLUTION.md                  # Full walkthrough
├── exploit.py                   # Automated exploit script
├── Dockerfile
├── requirements.txt
├── app/
│   ├── server.py                # Flask backend (debug endpoints = attack surface)
│   ├── templates/index.html
│   └── static/
│       ├── style.css
│       └── app.js
└── terraform/
    ├── provider.tf
    ├── variables.tf
    ├── compartment.tf
    ├── network.tf
    ├── compute.tf
    ├── iam.tf                   # Tag namespace, dynamic groups, policies
    ├── storage.tf
    ├── cloud-init.yaml
    ├── outputs.tf
    └── terraform.tfvars.example
```

## Key API Endpoints

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/animals` | GET | List registered animals |
| `/api/lookup` | POST | Look up a specific animal |
| `/api/debug/instance` | GET | Instance metadata (IMDS) |
| `/api/debug/tags` | GET | Current defined tags via OCI API |
| `/api/debug/update-tag` | POST | **Update a defined tag** (the privesc vector) |
| `/api/debug/read-bucket` | POST | Read from Object Storage |

## Disclaimer

This application is **intentionally vulnerable** and must only be deployed in isolated, controlled environments for security training and CTF purposes.
