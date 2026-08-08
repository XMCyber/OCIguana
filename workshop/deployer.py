"""Terraform deployment logic for workshop participants."""
from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from .config import (
    CHALLENGES_DIR,
    KEYS_DIR,
    REPO_ROOT,
    STATE_DIR,
    load_manifest,
    update_manifest_entry,
)
from . import hooks

# In-memory log store: {participant: {challenge: [{"ts": ..., "line": ...}, ...]}}
_deploy_logs = {}
_logs_lock = threading.Lock()

# Per-(participant, challenge) locks to prevent concurrent terraform operations
_operation_locks = {}
_operation_locks_lock = threading.Lock()

# Global cap on how many terraform operations (deploy OR destroy) run at once.
# Each op spawns terraform + repeated `oci` CLI subprocesses and is CPU-bound, so
# letting ~20 participants deploy simultaneously thrashes the server into a near
# halt (deploys crawl and time out). Instead we queue: only this many run at a
# time, the rest wait their turn. Defaults to the host core count; override with
# WORKSHOP_MAX_CONCURRENT_DEPLOYS.
_MAX_CONCURRENT_OPS = max(1, int(os.environ.get("WORKSHOP_MAX_CONCURRENT_DEPLOYS", os.cpu_count() or 4)))
_deploy_slots = threading.BoundedSemaphore(_MAX_CONCURRENT_OPS)

# Auto-destroy a participant's challenge this long after a successful deploy,
# so a short workshop (e.g. a 2h DefCon session) doesn't leave paid resources
# running indefinitely if someone forgets to tear down or walks away. Shared
# resources (e.g. vault-hopper's KMS vault, see infra/bootstrap) live outside
# any participant's terraform state and are untouched by this. Set
# WORKSHOP_CHALLENGE_TIMEOUT_HOURS=0 to disable.
_CHALLENGE_TIMEOUT_SECONDS = max(0.0, float(os.environ.get("WORKSHOP_CHALLENGE_TIMEOUT_HOURS", 4)) * 3600)
_EXPIRY_SWEEP_INTERVAL_SECONDS = max(30, int(os.environ.get("WORKSHOP_EXPIRY_SWEEP_INTERVAL_SECONDS", 300)))
_expiry_thread_started = False
_expiry_thread_lock = threading.Lock()

_TERRAFORM_VERSION = "1.9.8"
_terraform_bin_lock = threading.Lock()
_terraform_bin_cache = None


def _tf_cache_dir() -> Path:
    """A writable dir for a downloaded terraform that survives code redeploys.

    ociguana-pull wipes /opt/ociguana on redeploy, so cache outside it (opc's
    home), falling back to /var/tmp.
    """
    for base in (os.environ.get("HOME"), "/home/opc", "/var/tmp"):
        if base and os.path.isdir(base) and os.access(base, os.W_OK):
            return Path(base) / ".ociguana" / "bin"
    return Path("/var/tmp/ociguana/bin")


def _download_terraform(dest: Path) -> None:
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(
        platform.machine().lower(), "amd64"
    )
    url = (
        f"https://releases.hashicorp.com/terraform/{_TERRAFORM_VERSION}"
        f"/terraform_{_TERRAFORM_VERSION}_linux_{arch}.zip"
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = dest.parent / "terraform.zip"
    urllib.request.urlretrieve(url, tmp_zip)
    with zipfile.ZipFile(tmp_zip) as z:
        z.extract("terraform", dest.parent)
    tmp_zip.unlink()
    dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _terraform_bin() -> str:
    """Return a usable terraform executable.

    Prefers a system-installed terraform (provisioned by cloud-init). Servers
    brought up before terraform was added to cloud-init have none on PATH, so
    download and cache a copy on first use. Result is memoised per process.
    """
    global _terraform_bin_cache
    if _terraform_bin_cache and os.path.exists(_terraform_bin_cache):
        return _terraform_bin_cache
    with _terraform_bin_lock:
        if _terraform_bin_cache and os.path.exists(_terraform_bin_cache):
            return _terraform_bin_cache
        found = shutil.which("terraform")
        if found:
            _terraform_bin_cache = found
            return found
        dest = _tf_cache_dir() / "terraform"
        if not dest.exists():
            _download_terraform(dest)
        _terraform_bin_cache = str(dest)
        return _terraform_bin_cache


def _get_operation_lock(participant: str, challenge: str) -> threading.Lock:
    key = (participant, challenge)
    with _operation_locks_lock:
        if key not in _operation_locks:
            _operation_locks[key] = threading.Lock()
        return _operation_locks[key]


def _append_log(participant: str, challenge: str, line: str):
    with _logs_lock:
        _deploy_logs.setdefault(participant, {}).setdefault(challenge, [])
        _deploy_logs[participant][challenge].append(
            {
                "ts": time.time(),
                "line": line,
            }
        )


def get_deploy_logs(participant: str, challenge: str, since: int = 0) -> list[dict]:
    with _logs_lock:
        logs = _deploy_logs.get(participant, {}).get(challenge, [])
        return logs[since:]


def clear_deploy_logs(participant: str, challenge: str):
    with _logs_lock:
        if participant in _deploy_logs and challenge in _deploy_logs[participant]:
            _deploy_logs[participant][challenge] = []


def _get_ociguana_config() -> dict:
    config_file = REPO_ROOT / ".ociguana.json"
    if config_file.exists():
        return json.loads(config_file.read_text())
    return {}


# Maps challenge name -> ordered list of (terraform resource address,
# compartment name suffix, parent resource address or None, prefixed).
#
# A `None` parent means the compartment sits directly under the
# workshop/parent OCID from config. Otherwise the parent is another entry's
# resource address in this same list, and its OCID is resolved first --
# entries must be listed parent-before-child.
#
# `prefixed` mirrors whether that resource's `name` in compartments.tf
# actually gets `local.name_prefix` (participant name) prepended -- it must
# match exactly or the OCI lookup searches for the wrong name and silently
# finds nothing.
_COMPARTMENT_RESOURCES = {
    "ssrf-petting-zoo": [
        ("oci_identity_compartment.petting_zoo", "ociguana-ssrf-petting-zoo", None, True),
    ],
    "tag-to-dynamic-group": [
        ("oci_identity_compartment.tag_privesc", "ociguana-tag-privesc", None, True),
    ],
    # vault-hopper's compartments.tf creates "parent" directly under
    # parent_compartment_ocid, then "app" and "secrets" as its children. All
    # three must be self-healed independently: a stale/lost local state can
    # leave any subset of the three already existing in OCI, and apply fails
    # on the first one it tries to (re)create. All three use name_prefix.
    "vault-hopper": [
        ("oci_identity_compartment.parent", "ociguana-vault-hopper", None, True),
        ("oci_identity_compartment.app", "ociguana-app", "oci_identity_compartment.parent", True),
        ("oci_identity_compartment.secrets", "ociguana-secrets", "oci_identity_compartment.parent", True),
    ],
    # Same parent/app/secrets shape as vault-hopper -- see compartments.tf --
    # but unlike vault-hopper, "app" and "secrets" there do NOT use
    # name_prefix (their names are hardcoded), so prefixed=False for those two.
    "ai-agent-privesc": [
        ("oci_identity_compartment.parent", "ociguana-agent", None, True),
        ("oci_identity_compartment.app", "ociguana-agent-app", "oci_identity_compartment.parent", False),
        ("oci_identity_compartment.secrets", "ociguana-agent-secrets", "oci_identity_compartment.parent", False),
    ],
}


def _find_compartment_ocid(
    state_dir: Path, parent_ocid: str, compartment_name: str, cli_auth: str
) -> str:
    """Look up a compartment's OCID by name under a given parent, or "" if not found."""
    try:
        result = subprocess.run(
            [
                "oci",
                "iam",
                "compartment",
                "list",
                "--auth",
                cli_auth,
                "--compartment-id",
                parent_ocid,
                "--name",
                compartment_name,
                "--lifecycle-state",
                "ACTIVE",
                "--query",
                "data[0].id",
                "--raw-output",
            ],
            cwd=state_dir,
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "OCI_CLI_SUPPRESS_FILE_PERMISSIONS_WARNING": "True"},
        )
        compartment_ocid = result.stdout.strip().strip('"')
        if compartment_ocid and "ocid1.compartment" in compartment_ocid:
            return compartment_ocid
    except (subprocess.TimeoutExpired, OSError):
        pass
    return ""


def _import_existing_compartment(state_dir: Path, participant: str, challenge: str):
    """Import any compartment(s) for this participant/challenge that already exist in OCI.

    Walks the challenge's compartment hierarchy top-down so that, for
    nested compartments, the child lookup is scoped to the actual parent
    (not the workshop root) -- otherwise a child search under the wrong
    parent silently finds nothing and `terraform apply` still fails with
    "compartment already exists / use terraform import".
    """
    resources = _COMPARTMENT_RESOURCES.get(challenge)
    if not resources:
        return

    config = _get_ociguana_config()
    # Participant compartments are created under the workshop compartment (see
    # _write_participant_tfvars), so look there. Falling back to
    # parent_compartment_ocid — using the wrong/empty parent means we never find
    # a lingering compartment and `terraform apply` then fails with
    # "compartment already exists / use terraform import" (the provider won't
    # auto-import when enable_delete=true).
    root_parent_ocid = config.get("workshop_compartment_ocid") or config.get("parent_compartment_ocid", "")
    if not root_parent_ocid:
        return

    # Use OCI CLI to find existing compartments. Must pass --auth explicitly:
    # the hosted server has no ~/.oci/config, so without this the CLI prompts
    # to create one, gets EOF on stdin, and silently aborts -- this function
    # then finds nothing and the "compartment already exists" apply error
    # from before goes uncaught.
    local_mode = os.environ.get("OCIGUANA_LOCAL", "").strip() in ("1", "true", "yes")
    cli_auth = "security_token" if local_mode else "instance_principal"

    resolved_ocids = {}  # resource_addr -> ocid, for resolving children's parents
    for resource_addr, suffix, parent_addr, prefixed in resources:
        if parent_addr is None:
            parent_ocid = root_parent_ocid
        else:
            parent_ocid = resolved_ocids.get(parent_addr)
            if not parent_ocid:
                # Parent doesn't exist in OCI (or lookup failed) -- a child of
                # it can't exist either, so nothing to self-heal here. It'll
                # be created fresh once the parent is.
                continue

        compartment_name = f"{participant}-{suffix}" if (participant and prefixed) else suffix
        compartment_ocid = _find_compartment_ocid(state_dir, parent_ocid, compartment_name, cli_auth)
        if not compartment_ocid:
            continue
        resolved_ocids[resource_addr] = compartment_ocid

        # Check if already in state
        state_check = subprocess.run(
            [_terraform_bin(), "state", "show", resource_addr],
            cwd=state_dir,
            capture_output=True,
            text=True,
        )
        if state_check.returncode == 0:
            continue  # Already in state

        # Import it
        _append_log(
            participant,
            challenge,
            f"Importing existing compartment {compartment_name}...",
        )
        try:
            subprocess.run(
                [_terraform_bin(), "import", "-input=false", resource_addr, compartment_ocid],
                cwd=state_dir,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (subprocess.TimeoutExpired, OSError):
            pass


def get_participant_state_dir(participant: str, challenge: str) -> Path:
    return STATE_DIR / participant / challenge


def get_deploy_status(participant: str, challenge: str) -> str:
    manifest = load_manifest()
    entry = manifest.get(participant, {}).get(challenge, {})
    return entry.get("status", "not_deployed")


def get_deploy_outputs(participant: str, challenge: str) -> dict:
    manifest = load_manifest()
    return manifest.get(participant, {}).get(challenge, {}).get("outputs", {})


def _run_with_logging(
    cmd: list[str], cwd: Path, participant: str, challenge: str, timeout: int = 300
) -> subprocess.CompletedProcess:
    """Run a command, streaming stdout/stderr to the deploy log store."""
    _append_log(participant, challenge, f"$ {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    output_lines = []
    try:
        for line in proc.stdout:
            stripped = line.rstrip("\n")
            output_lines.append(stripped)
            _append_log(participant, challenge, stripped)
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        _append_log(participant, challenge, "[TIMEOUT] Process killed after timeout")
        raise

    result = subprocess.CompletedProcess(
        args=cmd,
        returncode=proc.returncode,
        stdout="\n".join(output_lines),
        stderr="",
    )
    return result


def deploy_challenge(participant: str, challenge: str, callback=None):
    """Deploy a challenge for a participant. Runs terraform in a separate directory.

    callback(status, message) is called with progress updates.
    """
    lock = _get_operation_lock(participant, challenge)
    if not lock.acquire(blocking=False):
        if callback:
            callback("error", "Another operation is already in progress")
        return

    try:
        # Mark as queued while we wait for a free terraform slot, so the
        # participant sees "queued" instead of a silent gap before "deploying".
        if not _deploy_slots.acquire(blocking=False):
            _update_manifest(participant, challenge, "queued", {})
            if callback:
                callback("queued", "Waiting for a free deployment slot")
            _deploy_slots.acquire()
        try:
            _deploy_challenge_locked(participant, challenge, callback)
        finally:
            _deploy_slots.release()
    finally:
        lock.release()


def _deploy_challenge_locked(participant: str, challenge: str, callback=None):
    state_dir = get_participant_state_dir(participant, challenge)
    tf_source = CHALLENGES_DIR / challenge / "terraform"

    if not tf_source.is_dir():
        if callback:
            callback("error", f"No terraform directory for {challenge}")
        return

    clear_deploy_logs(participant, challenge)
    _update_manifest(participant, challenge, "deploying", {})
    _append_log(
        participant, challenge, f"=== Deploying {challenge} for {participant} ==="
    )

    state_dir.mkdir(parents=True, exist_ok=True)

    # Copy terraform files (not state) into participant's directory
    for f in tf_source.iterdir():
        if f.name in (".terraform", "terraform.tfstate", "terraform.tfstate.backup"):
            continue
        dest = state_dir / f.name
        if f.is_file():
            shutil.copy2(f, dest)
        elif f.is_dir() and not dest.exists():
            shutil.copytree(f, dest)

    _append_log(participant, challenge, "Terraform files copied. Running init...")

    # Write participant-specific tfvars
    config = _get_ociguana_config()
    _write_participant_tfvars(state_dir, participant, challenge, config)

    # Run pre-deploy hooks (create tenancy-level resources)
    parent_ocid = config.get("workshop_compartment_ocid") or config.get("parent_compartment_ocid", "")
    try:
        _append_log(participant, challenge, "Running pre-deploy hooks...")
        hook_outputs = hooks.pre_deploy(participant, challenge, parent_ocid)
        if hook_outputs:
            _append_log(participant, challenge, f"Pre-deploy hooks created: {', '.join(hook_outputs.keys())}")
    except Exception as e:
        _append_log(participant, challenge, f"[ERROR] Pre-deploy hook failed: {e}")
        _update_manifest(participant, challenge, "error", {"error": f"Pre-deploy hook: {e}"})
        if callback:
            callback("error", f"Pre-deploy hook failed: {e}")
        return

    # Run terraform init + apply
    try:
        result = _run_with_logging(
            [_terraform_bin(), "init", "-input=false"],
            cwd=state_dir,
            participant=participant,
            challenge=challenge,
            timeout=300,
        )
        if result.returncode != 0:
            _append_log(participant, challenge, "[ERROR] terraform init failed")
            _update_manifest(
                participant, challenge, "error", {"error": result.stdout[-500:]}
            )
            if callback:
                callback("error", f"terraform init failed")
            return

        _append_log(
            participant, challenge, "Init complete. Checking for existing resources..."
        )
        _import_existing_compartment(state_dir, participant, challenge)

        _append_log(participant, challenge, "Running apply...")

        result = _run_with_logging(
            [_terraform_bin(), "apply", "-input=false", "-auto-approve"],
            cwd=state_dir,
            participant=participant,
            challenge=challenge,
            timeout=900,
        )
        if result.returncode != 0:
            _append_log(participant, challenge, "[ERROR] terraform apply failed")
            _update_manifest(
                participant, challenge, "error", {"error": result.stdout[-500:]}
            )
            if callback:
                callback("error", f"terraform apply failed")
            return

        # Collect outputs
        outputs = _collect_outputs(state_dir)
        _publish_keys(challenge, outputs)

        # Run post-deploy hooks (e.g., update dynamic group matching rules)
        try:
            hooks.post_deploy(participant, challenge, outputs)
        except Exception as e:
            _append_log(participant, challenge, f"[WARNING] Post-deploy hook failed: {e}")

        _update_manifest(participant, challenge, "deployed", outputs)
        _append_log(participant, challenge, "=== Deployment complete ===")
        if callback:
            callback("deployed", "Deployment complete")

    except subprocess.TimeoutExpired:
        _update_manifest(
            participant, challenge, "error", {"error": "Deployment timed out"}
        )
        if callback:
            callback("error", "Deployment timed out")
    except Exception as e:
        _append_log(participant, challenge, f"[ERROR] {e}")
        _update_manifest(participant, challenge, "error", {"error": str(e)})
        if callback:
            callback("error", str(e))


def _terraform_destroy_with_retry(
    state_dir: Path,
    participant: str,
    challenge: str,
    max_attempts: int = 6,
    wait_seconds: int = 30,
) -> subprocess.CompletedProcess:
    """Run `terraform destroy`, retrying when OCI rejects a compartment delete.

    OCI compartment deletion is asynchronous: if the compartment still contains
    untracked leftovers right after an instance is terminated (e.g. console
    history captures, which Terraform doesn't manage and which OCI takes a few
    minutes to reap), the delete work request fails and the compartment
    reverts to ACTIVE. Terraform surfaces this as "reported unexpected state:
    ACTIVE" and does not retry on its own — but the underlying leftovers clear
    up shortly after, so a plain retry usually succeeds.
    """
    # Any compartment in the challenge's hierarchy (parent, app, secrets, ...)
    # can be the one OCI is already deleting, so try all of them -- `state rm`
    # on an address not currently in state is a harmless no-op.
    resource_addrs = [addr for addr, _, _, _ in _COMPARTMENT_RESOURCES.get(challenge, [])]

    for attempt in range(1, max_attempts + 1):
        result = _run_with_logging(
            [_terraform_bin(), "destroy", "-input=false", "-auto-approve"],
            cwd=state_dir,
            participant=participant,
            challenge=challenge,
            timeout=600,
        )
        if result.returncode == 0:
            return result

        if "Deleting non active compartment" in result.stdout and resource_addrs:
            _append_log(
                participant,
                challenge,
                "Compartment already being deleted by OCI — removing from state...",
            )
            for resource_addr in resource_addrs:
                subprocess.run(
                    [_terraform_bin(), "state", "rm", resource_addr],
                    cwd=state_dir,
                    capture_output=True,
                )
            continue

        if "reported unexpected state: ACTIVE" in result.stdout:
            if attempt >= max_attempts:
                break
            _append_log(
                participant,
                challenge,
                f"Compartment delete rejected by OCI (likely a transient leftover "
                f"such as console history) — retrying in {wait_seconds}s "
                f"(attempt {attempt + 1}/{max_attempts})...",
            )
            time.sleep(wait_seconds)
            continue

        return result

    return result


def destroy_challenge(participant: str, challenge: str, callback=None):
    """Destroy a challenge deployment for a participant."""
    lock = _get_operation_lock(participant, challenge)
    if not lock.acquire(blocking=False):
        if callback:
            callback("error", "Another operation is already in progress")
        return

    try:
        # Share the same slot pool as deploys — destroys also run terraform and
        # would otherwise thrash the CPU alongside a deploy burst.
        with _deploy_slots:
            _destroy_challenge_locked(participant, challenge, callback)
    finally:
        lock.release()


def _destroy_challenge_locked(participant: str, challenge: str, callback=None):
    state_dir = get_participant_state_dir(participant, challenge)

    if not state_dir.exists() or not (state_dir / "terraform.tfstate").exists():
        _update_manifest(participant, challenge, "not_deployed", {})
        if callback:
            callback("destroyed", "Nothing to destroy")
        return

    clear_deploy_logs(participant, challenge)
    _update_manifest(participant, challenge, "destroying", {})
    _append_log(
        participant, challenge, f"=== Destroying {challenge} for {participant} ==="
    )

    try:
        result = _terraform_destroy_with_retry(
            state_dir, participant=participant, challenge=challenge
        )
        if result.returncode != 0:
            _append_log(participant, challenge, "[ERROR] terraform destroy failed")
            _update_manifest(
                participant, challenge, "error", {"error": result.stdout[-500:]}
            )
            if callback:
                callback("error", f"terraform destroy failed")
            return

        _cleanup_keys(challenge)

        # Run post-destroy hooks (clean up tenancy-level resources)
        try:
            _append_log(participant, challenge, "Cleaning up tenancy-level resources...")
            hooks.post_destroy(participant, challenge)
        except Exception as e:
            _append_log(participant, challenge, f"[WARNING] Post-destroy hook failed: {e}")

        _update_manifest(participant, challenge, "not_deployed", {})
        _append_log(participant, challenge, "=== Destroy complete ===")
        if callback:
            callback("destroyed", "Destroy complete")

    except subprocess.TimeoutExpired:
        _update_manifest(
            participant, challenge, "error", {"error": "Destroy timed out"}
        )
        if callback:
            callback("error", "Destroy timed out")


def deploy_async(participant: str, challenge: str):
    """Deploy in a background thread."""
    thread = threading.Thread(
        target=deploy_challenge,
        args=(participant, challenge),
        daemon=True,
    )
    thread.start()
    return thread


def destroy_async(participant: str, challenge: str):
    """Destroy in a background thread."""
    thread = threading.Thread(
        target=destroy_challenge,
        args=(participant, challenge),
        daemon=True,
    )
    thread.start()
    return thread


_SHAPE_PROFILES = {
    "always-free": {
        "instance_shape": "VM.Standard.E2.1.Micro",
        "use_nat_gateway": False,
    },
}


def _write_participant_tfvars(
    state_dir: Path, participant: str, challenge: str, config: dict
):
    """Write terraform.tfvars with participant-specific values."""
    # Use workshop_compartment_ocid as parent if set, otherwise fall back to parent_compartment_ocid
    parent_ocid = config.get("workshop_compartment_ocid") or config.get("parent_compartment_ocid", "")

    # Determine auth mode: instance principal on server, config file profile locally
    local_mode = os.environ.get("OCIGUANA_LOCAL", "").strip() in ("1", "true", "yes")
    auth_mode = "SecurityToken" if local_mode else "InstancePrincipal"
    oci_profile = config.get("oci_profile", "DEFAULT")

    lines = [
        f'participant_name        = "{participant}"',
        f'tenancy_ocid            = "{config.get("tenancy_ocid", "")}"',
        f'parent_compartment_ocid = "{parent_ocid}"',
        f'region                  = "{config.get("region", "")}"',
        f'auth_mode               = "{auth_mode}"',
        f'oci_cli_profile         = "{oci_profile}"',
    ]

    if config.get("ssh_public_key"):
        lines.append(f'ssh_public_key          = "{config["ssh_public_key"]}"')

    if config.get("ocir_prefix") and challenge in ("vault-hopper", "ai-agent-privesc"):
        lines.append(f'ocir_prefix             = "{config["ocir_prefix"]}"')

    # Shared KMS vault (one vault for all participants -- see infra/bootstrap).
    if challenge == "vault-hopper":
        for key in (
            "shared_vault_id",
            "shared_vault_management_endpoint",
            "shared_vault_crypto_endpoint",
        ):
            if config.get(key):
                lines.append(f'{key:<24}= "{config[key]}"')

    # Attacker-shell container image for the bastion's browser shell. Explicit
    # config wins; otherwise derive it from the public OCIR prefix. Empty means
    # the bastion falls back to tools installed directly on the host.
    attack_image = config.get("attack_image") or (
        f'{config["ocir_public_prefix"]}/attack-shell:latest'
        if config.get("ocir_public_prefix") else ""
    )
    if attack_image and challenge in ("ssrf-petting-zoo", "tag-to-dynamic-group", "ai-agent-privesc"):
        lines.append(f'attack_image            = "{attack_image}"')

    account_tier = config.get("account_tier", "paid")
    overrides = _SHAPE_PROFILES.get(account_tier, {})
    for key, value in overrides.items():
        if isinstance(value, bool):
            lines.append(f"{key:<24}= {'true' if value else 'false'}")
        elif isinstance(value, str):
            lines.append(f'{key:<24}= "{value}"')
        else:
            lines.append(f"{key:<24}= {value}")

    tfvars_path = state_dir / "terraform.tfvars"
    tfvars_path.write_text("\n".join(lines) + "\n")


def _publish_keys(challenge: str, outputs: dict):
    """Copy PEM/config files to /app/keys/<challenge>/ for shell access."""
    challenge_keys_dir = KEYS_DIR / challenge
    challenge_keys_dir.mkdir(parents=True, exist_ok=True)

    for key_name in ("ssh_private_key_file", "attacker_private_key_file", "attacker_oci_config_file"):
        key_path = outputs.get(key_name, "")
        if key_path and os.path.isfile(key_path):
            dest = challenge_keys_dir / Path(key_path).name
            shutil.copy2(key_path, dest)
            os.chmod(dest, 0o600)


def _cleanup_keys(challenge: str):
    """Remove published keys for a challenge."""
    challenge_keys_dir = KEYS_DIR / challenge
    if challenge_keys_dir.exists():
        shutil.rmtree(challenge_keys_dir)


def _collect_outputs(state_dir: Path) -> dict:
    """Collect terraform outputs as a dict."""
    result = subprocess.run(
        [_terraform_bin(), "output", "-json"],
        cwd=state_dir,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return {}

    try:
        raw = json.loads(result.stdout)
        return {k: v.get("value", "") for k, v in raw.items()}
    except (json.JSONDecodeError, AttributeError):
        return {}


def _update_manifest(participant: str, challenge: str, status: str, outputs: dict):
    """Update the manifest with deployment status and outputs (thread-safe)."""
    deployed_at = time.time() if status == "deployed" else None
    update_manifest_entry(participant, challenge, status, outputs, deployed_at=deployed_at)


def sweep_expired_challenges():
    """Auto-destroy any participant challenge that's past the timeout.

    Only acts on entries with status "deployed" and a deployed_at timestamp;
    in-progress/errored/already-destroyed entries are left alone. Destroy
    goes through the normal destroy_async/lock/slot path, so a challenge
    already being destroyed or redeployed by the participant is skipped
    (the per-(participant, challenge) lock is held for its whole duration).
    """
    if _CHALLENGE_TIMEOUT_SECONDS <= 0:
        return

    manifest = load_manifest()
    now = time.time()
    for participant, challenges in manifest.items():
        for challenge, entry in challenges.items():
            if entry.get("status") != "deployed":
                continue
            deployed_at = entry.get("deployed_at")
            if not deployed_at or (now - deployed_at) < _CHALLENGE_TIMEOUT_SECONDS:
                continue
            _append_log(
                participant,
                challenge,
                f"=== Auto-destroying: exceeded {_CHALLENGE_TIMEOUT_SECONDS / 3600:.1f}h challenge timeout ===",
            )
            destroy_async(participant, challenge)


def _expiry_sweep_loop():
    while True:
        try:
            sweep_expired_challenges()
        except Exception:
            pass
        time.sleep(_EXPIRY_SWEEP_INTERVAL_SECONDS)


def start_expiry_sweeper():
    """Start the background auto-expiry sweep thread, once per process."""
    global _expiry_thread_started
    if _CHALLENGE_TIMEOUT_SECONDS <= 0:
        return
    with _expiry_thread_lock:
        if _expiry_thread_started:
            return
        _expiry_thread_started = True
    threading.Thread(target=_expiry_sweep_loop, daemon=True).start()
