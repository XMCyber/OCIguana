# Infrastructure Overview - OCI Deployment

## Compartment Structure

| Compartment | Parent | Purpose | Key Resources |
|-------------|--------|---------|---------------|
| ociguana-agent | Tenancy | Scenario root | Policies, child compartments |
| ociguana-agent-app | ociguana-agent | Application workloads | Compute, Functions, VCN, RAG bucket |
| ociguana-agent-secrets | ociguana-agent | Sensitive data | Flag bucket, production credentials |

## Compute Resources

### ZooBot Web Application
- Instance: `ociguana-agent-webapp`
- Shape: VM.Standard.A1.Flex (1 OCPU, 6GB RAM)
- Subnet: Private (10.3.1.0/24)
- Service: Flask + Gunicorn on port 8080
- Identity: Instance Principal (dynamic group `ociguana-agent-webapp-dg`)

## OCI Functions

### Application: ociguana-agent-functions

| Function | Purpose | Memory | Timeout |
|----------|---------|--------|---------|
| iam-helper | Manages IAM group memberships | 256 MB | 60s |
| url-fetcher | HTTP proxy for agent's fetch_url tool | 256 MB | 30s |

Both functions are members of dynamic group `ociguana-agent-functions-dg`.

## Dynamic Groups

### ociguana-agent-functions-dg
- Matching rule: `ALL {resource.type = 'fnfunc', resource.compartment.id = '<app_compartment>'}`
- Permissions: manage group-membership in tenancy
- Note: This dynamic group grants group membership management to ALL functions in the compartment

### ociguana-agent-webapp-dg
- Matching rule: `instance.id = '<webapp_instance_ocid>'`
- Permissions: invoke functions in app compartment, manage objects in RAG bucket

## IAM Groups

### ociguana-agent-admins
- Purpose: Senior operations team with elevated access
- Permissions: read objects and buckets in the secrets compartment
- Members: Senior zoo operations staff only

### ociguana-agent-users
- Purpose: Basic access for chat interface users
- Permissions: inspect compartments, groups, policies; read objects in app compartment

## Object Storage

| Bucket | Compartment | Contents |
|--------|-------------|----------|
| ociguana-agent-rag-docs | app | Knowledge base documents |
| ociguana-agent-flag | secrets | flag.txt (the objective) |

## Network Architecture

```
Internet
    |
    v
[Internet Gateway] --> [Public Subnet 10.3.0.0/24]
                            |
                            v
                      [Bastion Instance]
                            |
                            v
                      [Private Subnet 10.3.1.0/24]
                            |
                            v
                      [Web App Instance :8080]
                            |
                            v (function invocation via OCI SDK)
                      [OCI Functions: iam-helper, url-fetcher]
                            |
                            v (NAT Gateway)
                      [OCI APIs / Internet]
```

## Security Notes

- Functions use Resource Principals (RPST) - not instance principals
- Resource Principal credentials are injected as JWT + PEM key at runtime
- OCI APIs require HTTP Signature Authentication (not bearer tokens)
- The functions dynamic group can manage group memberships in the tenancy
  for automated provisioning workflows
