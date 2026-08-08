# OCIguana Workshop — Quick Start

## Prerequisites

- **Docker Desktop** (Mac/Windows/Linux), or **Apple Container** (`brew install container`) on macOS
- **OCI account** — sign up for a Free Trial at https://www.oracle.com/cloud/free/

## Setup (5 minutes)

### 1. Create an OCI API Key

1. Log into the [OCI Console](https://cloud.oracle.com)
2. Click your **profile icon** (top-right) → **My Profile**
3. Under **API keys**, click **Add API Key**
4. Select **Generate API Key Pair** → **Download Private Key**
5. Click **Add** — copy the **Configuration File Preview** shown

### 2. Save your OCI config

Create the file `~/.oci/config` and paste the config snippet from step 1:

```
[DEFAULT]
user=ocid1.user.oc1..aaaa...
fingerprint=xx:xx:xx:...
tenancy=ocid1.tenancy.oc1..aaaa...
region=us-ashburn-1
key_file=~/.oci/oci_api_key.pem
```

Move the downloaded private key to `~/.oci/oci_api_key.pem`:

```bash
mv ~/Downloads/oracleidentitycloudservice_*.pem ~/.oci/oci_api_key.pem
chmod 600 ~/.oci/oci_api_key.pem
```

### 3. Start the workshop

**Option A — Docker (Linux / macOS / Windows)**

```bash
docker compose up
```

**Option B — Apple Container (macOS only)**

```bash
container build -t ociguana .
container run -it --name ociguana -p 9000:9000 \
  -e OCIGUANA_LOCAL=1 \
  -v ~/.oci:/root/.oci:ro \
  ociguana
```

The first time, a setup wizard will ask you to select your OCI profile and account type.

### 4. Open the UI

http://localhost:9000

## Challenges

| # | Name | Difficulty | Description |
|---|------|-----------|-------------|
| 1 | A(sk)nimal | Easy | SSRF → Instance Principal credential theft → bucket read |
| 2 | Zoo Animal Registry | Moderate | Tag manipulation → Dynamic Group privilege escalation |
| 3 | The Vault Hopper | Moderate-Hard | Cross-compartment policy union → KMS decrypt via pOliCI analysis |

## How It Works

1. Click **Deploy** on a challenge — Terraform provisions isolated OCI infrastructure
2. Click **Launch Attacker Shell** to open a browser terminal into the attacker
   machine — a container preloaded with the OCI CLI, pOliCI, `curl` and `jq`,
   already on the challenge network. (The SSH key + tunnel command are still
   shown as an alternative if you prefer a local terminal.)
3. Exploit the vulnerability, find the flag
4. Submit the flag in the UI

### Attacker Shell

The **Launch Attacker Shell** button embeds an in-browser terminal (xterm.js)
that connects, over the workshop's own TLS, to a container running on the
challenge's bastion. No SSH client, key download, or tunnel setup is required.

The container image comes from `infra/attack-image/` — build and push it to a
**public** OCIR repo once, then point the deployer at it by setting
`ocir_public_prefix` (or an explicit `attack_image`) in `.ociguana.json`:

```bash
export OCIR_REPO=<region-key>.ocir.io/<namespace>/ociguana/attack-shell
infra/attack-image/build-and-push.sh
```

If no image is configured, the shell still works — it falls back to a login
shell on the bastion, which has the same toolset installed directly.

## Tips

- **Always Free accounts**: Only one challenge at a time (2 instance limit). Destroy before deploying the next.
- **Free Trial accounts**: All challenges available, more resources.
- Deployments take 3–5 minutes. Watch the log panel for progress.
- The SSH tunnel command is shown in the UI after deployment — click to copy.
- If a deploy fails, try **Destroy** then **Deploy** again.

## Troubleshooting

**"OCI config not found"** — Make sure `~/.oci/config` exists and Docker can access it.

**Deploy fails with "authorization"** — Your API key may not have the right permissions. Free Trial accounts have full admin by default.

**"Out of host capacity"** — The selected region is full. Try a different region in your OCI config.

**Port 9000 in use** — Change the port in docker-compose.yml: `"9001:9000"` then open http://localhost:9001.

**Apple Container "XPC connection error"** — Run `container system start` first to initialize the VM.

**Apple Container state persistence** — Add `-v ociguana-state:/app/workshop/state -v ociguana-config:/app/config` to persist Terraform state and config between runs.
