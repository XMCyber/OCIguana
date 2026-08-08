# OCIguana

OCI attack scenarios — vulnerable by design. A CLI tool (`ociguana.py`) that deploys, manages, and destroys intentionally vulnerable OCI environments for security training.

## Workflow

**Feature branches required.** Never commit directly to `main`. For every new feature or significant change:

1. `git checkout -b feature/<descriptive-name>`
2. Do the work, commit as needed
3. When done: `git checkout main && git merge feature/<name>`

## Project Structure

- `ociguana.py` — Main CLI (deploy/destroy/status/configure/workshop)
- `challenges/` — Each subdirectory is a challenge with its own Terraform, app code, and docs
- `workshop_server.py` — Web UI for multi-participant workshop provisioning
- `.ociguana.json` — Local config (OCI profile, tenancy, region, OCIR creds)

## Development

- Python 3.10+, no virtualenv required for the CLI
- Terraform must be installed and `oci` CLI configured
- Workshop server requires Flask + google-auth dependencies (see requirements.txt)

## Conventions

- Challenge compartments are named `ociguana-<challenge-name>[-<participant>]`
- Each challenge has its own Terraform state, isolated per participant in workshop mode
- SSH keys are auto-generated per deployment by Terraform (`tls_private_key`)
