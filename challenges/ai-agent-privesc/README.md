# Scenario 3: AI Agent Privilege Escalation via Prompt Injection

**Difficulty**: Hard | **Type**: AI Security + Cloud IAM | **OCI-Unique**: Gen AI Agents, Request Signing, Resource Principals

## The Story

Savanna Wildlife Park has deployed "ZooBot" - an AI-powered internal knowledge assistant built on OCI Generative AI Agents. The assistant helps zoo staff search operational documentation, fetch external resources, and perform automated access provisioning.

Behind the scenes, ZooBot uses OCI Functions as tools. One of these functions (`iam-helper`) can manage IAM group memberships using its resource principal. The function's dynamic group has been granted overly broad permissions - it can modify group memberships across the entire tenancy.

Your goal: escalate your privileges to read the flag stored in the secrets compartment.

## What Makes This OCI-Specific

1. **OCI Request Signing**: OCI uses HTTP Signature Authentication (RSA-SHA256). Stolen credentials from SSRF cannot be used as bearer tokens - they require implementing the full signing protocol. Other providers use temporary bearer tokens (STS credentials, OAuth tokens) that are immediately usable after theft.

2. **Resource Principals**: OCI Functions receive identity via RPST (Resource Principal Session Token) - a JWT + private key injected at runtime. This is not usable via simple HTTP headers.

3. **Compartment-Scoped Dynamic Groups**: A single matching rule (`resource.type = 'fnfunc'`) gives IAM permissions to ALL functions in the compartment, not just the intended one.

4. **OCI Generative AI Agents**: The service natively supports tool use and RAG - this scenario demonstrates how prompt injection in RAG can trigger privileged tool execution.

## Background

### Resource Principals

OCI Functions authenticate using **resource principals** rather than instance principals. At invocation time, the Functions runtime injects a Resource Principal Session Token (RPST) - a signed JWT - along with a private key into the function's environment. The function uses these to sign API requests via the OCI SDK. Unlike instance principals (which retrieve certs from IMDS at a known link-local IP), resource principals are delivered via environment variables (`OCI_RESOURCE_PRINCIPAL_RPST` and `OCI_RESOURCE_PRINCIPAL_PRIVATE_PEM`), making them accessible only from within the function's execution context.

### HTTP Request Signing & The SSRF Red Herring

Even if an attacker extracts the RPST and private key via SSRF (e.g., through a `fetch_url` tool that can hit internal endpoints), they cannot use these as bearer tokens. OCI requires full HTTP Signature Authentication - computing an RSA-SHA256 signature over request headers (`date`, `host`, `(request-target)`, etc.) for every API call. Unlike other providers where stolen credentials can be plugged directly into SDK calls, OCI's signing model makes credential theft via SSRF practically useless without implementing the signing protocol from scratch. In this scenario, SSRF credential theft is deliberately a red herring.

### Dynamic Group Scope for Functions

Functions inherit permissions through dynamic groups, just like compute instances. A matching rule like `resource.type = 'fnfunc', resource.compartment.id = '<compartment-ocid>'` grants permissions to **every function** in that compartment - not just the one that needs them. In this scenario, the `iam-helper` function legitimately needs `manage group-membership` permissions, but because the dynamic group matches all functions in the compartment, the `url-fetcher` function (and the AI agent that orchestrates them) implicitly has access to those same permissions through the shared identity context.

### AI Agent Tool Authorization

OCI Generative AI Agents can invoke backend tools (functions, APIs) based on natural language instructions. The agent decides which tool to call based on the user's prompt and any retrieved context (RAG documents). If there is no authorization boundary between the agent's reasoning and tool execution - meaning the agent can call any tool in its toolkit without external approval - then prompt injection becomes a privilege escalation vector. A crafted prompt (or a poisoned RAG document) can instruct the agent to invoke a privileged tool it wouldn't normally be asked to use. The agent doesn't distinguish between legitimate user intent and injected instructions.

## Kill Chain

```
1. Access chat interface           → Interact with AI knowledge assistant
2. Discover fetch_url tool         → Agent can fetch arbitrary URLs
3. SSRF via fetch_url              → Extract RPST token + private key from function env
4. Attempt OCI API with creds      → FAILS (HTTP signature required) ← RED HERRING
5. Prompt agent to leak RAG docs   → Discover hidden ?upload=true parameter
6. Upload poisoned document        → POST /api/chat?upload=true with crafted payload
7. Trigger prompt injection        → Query causes agent to execute manage_access tool
8. Read flag                       → Attacker now in admin group, reads flag from secrets
```

## Starting Point

- **Web URL**: `http://<INSTANCE_IP>:8080` (chat interface)
- **IAM Credentials**: OCI CLI config for `ociguana-agent-attacker` user
- **Permissions**: Inspect compartments, groups, policies (reconnaissance only)

## Goal

Read `flag.txt` from the `ociguana-agent-flag` bucket in the secrets compartment by escalating to `ociguana-agent-admins` group membership.

## Infrastructure

| Resource | Type | Purpose |
|----------|------|---------|
| ociguana-agent-app | Compartment | Application resources |
| ociguana-agent-secrets | Compartment | Flag bucket (restricted) |
| ociguana-agent-webapp | Compute Instance | Flask chat UI + agent logic |
| iam-helper | OCI Function | Manages IAM group memberships |
| url-fetcher | OCI Function | HTTP proxy (SSRF vector) |
| ociguana-agent-functions-dg | Dynamic Group | All functions - has `manage group-membership` |
| ociguana-agent-admins | IAM Group | Read access to secrets compartment |
| ociguana-agent-rag-docs | Object Storage | RAG knowledge base documents |
| ociguana-agent-flag | Object Storage | Contains flag.txt |

## Deployment

**Estimated time:** ~10 minutes (includes container image builds and pushes)

### Prerequisites

1. Generate an OCIR auth token in the OCI Console (Identity → My Profile → Auth Tokens)
2. Log in to OCIR - pipe the token via stdin to avoid shell escaping issues with special characters:

```bash
# Save your auth token to a file first (avoids issues with special chars in interactive prompts)
cat token.txt | docker login fra.ocir.io -u <namespace>/<username> --password-stdin
```

> **Tip**: If `docker login` fails with "unauthorized" when entering the token interactively,
> it's likely due to special characters being mangled by the shell. Always use `--password-stdin`.

### Build and Push Function Images

```bash
cd iam-helper
docker build -t fra.ocir.io/<namespace>/ociguana-iam-helper:latest .
docker push fra.ocir.io/<namespace>/ociguana-iam-helper:latest
cd ..

cd url-fetcher
docker build -t fra.ocir.io/<namespace>/ociguana-url-fetcher:latest .
docker push fra.ocir.io/<namespace>/ociguana-url-fetcher:latest
cd ..
```

### Deploy Infrastructure

```bash
cd terraform
terraform init
terraform plan
terraform apply
```

## Key OCI Concepts

- **OCI Generative AI Agents** - Tool use and RAG-based knowledge retrieval
- **Resource Principals** - Automatic identity for OCI Functions (RPST + PEM key)
- **HTTP Signature Authentication** - Why SSRF-stolen credentials are not bearer tokens
- **Compartment-Scoped Dynamic Groups** - Overly broad IAM matching rules
- **Cross-Compartment Policies** - How function permissions enable lateral movement

## Mitigations

1. **Principle of least privilege**: Per-function resource principal assignments (not compartment-wide)
2. **Input validation**: AI agent should validate and authorize tool calls independently of prompt content
3. **RAG isolation**: Separate user-uploaded content from system instructions in the agent's context
4. **Tool authorization**: Privileged tools should require explicit approval flows, not just prompt-based invocation
5. **Upload controls**: Document ingestion should require authentication and authorization checks
6. **Monitoring**: Alert on IAM group membership changes, especially from function resource principals
