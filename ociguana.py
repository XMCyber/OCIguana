#!/usr/bin/env python3
"""
OCIguana CLI - deploy, destroy, and manage OCI attack scenarios.

Usage:
    python ociguana.py                          # interactive menu
    python ociguana.py configure                # full config wizard
    python ociguana.py configure --profile mort # quick: just pick a profile
    python ociguana.py config show              # display current config
    python ociguana.py config get region        # get a single config value
    python ociguana.py config set region us-ashburn-1  # set a config value
    python ociguana.py push my-image            # push a container image to OCIR
    python ociguana.py push my-image -t v2 --local-image myapp:dev
    python ociguana.py --profile mort deploy 1  # deploy using a specific profile
    python ociguana.py list                     # list all scenarios
    python ociguana.py status                   # show deployment status
    python ociguana.py deploy <name>            # deploy a scenario
    python ociguana.py destroy <name>           # destroy a scenario
    python ociguana.py redeploy <name>          # destroy then deploy
    python ociguana.py info <name>              # show scenario details
    python ociguana.py outputs <name>           # show terraform outputs

    python ociguana.py --no-hints list                              # hide spoilers, show cover names only
    python ociguana.py --debug deploy <name>                  # show full terraform output
    python ociguana.py --manually-approve-terraform deploy <name>  # require manual 'yes'
"""

import argparse
import configparser
import itertools
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
CHALLENGES_DIR = REPO_ROOT / "challenges"
CONFIG_FILE = REPO_ROOT / ".ociguana.json"
OCI_CONFIG_PATH = Path.home() / ".oci" / "config"

BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
RESET = "\033[0m"

BANNER = rf"""
{CYAN}{BOLD}
 ▄▄▄  ▄▄▄▄ ▄▄                               
██▀██ ██▀█ ██                               
▓▓ ▓▓ ▓▓   ▓▓                               
▓▓ ▓▓ ▓▓   ▓▓  ▄▄▄▄                         
▒▒ ▒▒ ▒▒   ▒▒ ▒▒ ▒▒ ▄▄ ▄▄  ▄▄▄▄ ▄▄▄▄   ▄▄▄▄ 
▒▒ ▒▒ ▒▒   ▒▒ ░░ ░░ ▒▒ ▒▒ ▒▒ ▒▒ ▒▒ ▒▒ ▒▒ ▒▒ 
░░ ░░ ░░   ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ 
░░ ░░ ░░   ░░ ██ ██ ░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░ 
██▄██ ██▄█ ██  ▀▀██ ██ ██ ██ ██ ██ ██ ██ ██ 
 ▀▀▀  ▀▀▀▀ ▀▀ ▄█ ██  ▀▀▀▀  ▀▀▀▀ ▀▀ ▀▀  ▀▀▀▀ 
              ▀█ ██                         
                ▀██
{RESET}{DIM}  OCI attack scenarios - vulnerable by design{RESET}
"""


@dataclass
class Scenario:
    name: str
    path: Path
    title: str
    difficulty: str
    description: str
    deploy_time: str = ""
    cover_name: str = ""
    container_images: list = field(default_factory=list)

    @property
    def tf_dir(self) -> Path:
        return self.path / "terraform"

    @property
    def has_terraform(self) -> bool:
        return self.tf_dir.is_dir()

    @property
    def tfvars_file(self) -> Path:
        return self.tf_dir / "terraform.tfvars"

    @property
    def tfvars_example(self) -> Path:
        return self.tf_dir / "terraform.tfvars.example"

    @property
    def is_configured(self) -> bool:
        return self.tfvars_file.exists()


SCENARIOS = [
    Scenario(
        name="ssrf-petting-zoo",
        path=CHALLENGES_DIR / "ssrf-petting-zoo",
        title="Instance Principal Takeover via SSRF",
        difficulty="Easy",
        deploy_time="~3 min",
        description="Exploit SSRF in a web app to steal instance principal PEM certs from IMDS and read from a private Object Storage bucket.",
        cover_name="A(sk)nimal",
    ),
    Scenario(
        name="tag-to-dynamic-group",
        path=CHALLENGES_DIR / "tag-to-dynamic-group",
        title="Tag Manipulation → Dynamic Group Privesc",
        difficulty="Moderate",
        deploy_time="~5 min",
        description="Exploit debug endpoints in a zoo animal tracking app to manipulate instance tags, join a privileged dynamic group, and read secrets cross-compartment.",
        cover_name="Zoo Animal Registry",
    ),
    Scenario(
        name="vault-hopper",
        path=CHALLENGES_DIR / "vault-hopper",
        title="Cross-Compartment Policy Union via pOliCI",
        difficulty="Moderate-Hard",
        deploy_time="~5 min",
        description="Exploit a cross-compartment policy delta to decrypt data with an unauthorized KMS key. A restrictive child-level policy is overridden by a broad parent-level policy — discovered using pOliCI.",
        cover_name="The Vault Hopper",
        container_images=[
            {"build_dir": "proxy-func", "image_name": "ociguana-data-fetcher"},
        ],
    ),
]

SCENARIO_MAP = {s.name: s for s in SCENARIOS}

CONFIG_KEYS = {
    "oci_profile": "OCI CLI config profile name",
    "tenancy_ocid": "Tenancy OCID",
    "region": "OCI region (e.g. eu-frankfurt-1)",
    "parent_compartment_ocid": "Parent compartment OCID for challenge compartments",
    "account_tier": "Account tier: paid, free-trial, or always-free",
    "ssh_public_key": "SSH public key for compute instances",
    "ocir_prefix": "OCIR registry prefix (e.g. fra.ocir.io/mynamespace)",
    "ocir_username": "OCIR username (namespace/username or namespace/oracleidentitycloudservice/email)",
    "ocir_auth_token": "OCI Auth Token for OCIR (Identity > Users > Auth Tokens)",
    "shared_vault_id": "OCID of a pre-created shared KMS vault for vault-hopper (oci kms vault create ...)",
    "shared_vault_management_endpoint": "Management endpoint of the shared KMS vault (vault-hopper)",
    "shared_vault_crypto_endpoint": "Crypto endpoint of the shared KMS vault (vault-hopper)",
}

ACCOUNT_TIERS = ("paid", "free-trial", "always-free")

SHAPE_PROFILES = {
    "paid": {},
    "free-trial": {},
    "always-free": {
        "instance_shape": "VM.Standard.E2.1.Micro",
        "use_nat_gateway": False,
    },
}

ALWAYS_FREE_BLOCKED = set()


# ---------------------------------------------------------------------------
# Terraform helpers
# ---------------------------------------------------------------------------

_debug_mode = False
_no_hints = False


def _spinner_run(cmd: list[str], cwd: Path, label: str) -> subprocess.CompletedProcess:
    """Run a command with a spinner, suppressing stdout/stderr unless it fails."""
    spinner_chars = itertools.cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")
    stop_event = threading.Event()

    def _spin():
        while not stop_event.is_set():
            frame = next(spinner_chars)
            print(f"\r  {CYAN}{frame}{RESET} {label}...", end="", flush=True)
            time.sleep(0.08)

    t = threading.Thread(target=_spin, daemon=True)
    t.start()

    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)

    stop_event.set()
    t.join()

    if result.returncode == 0:
        print(f"\r  {GREEN}✓{RESET} {label}   ")
    else:
        print(f"\r  {RED}✗{RESET} {label}   ")
        if result.stderr:
            print(f"\n{RED}{result.stderr}{RESET}")
        if result.stdout:
            print(result.stdout)

    return result


_manually_approve_terraform = False


def _display_title(scenario: Scenario) -> str:
    """Return the scenario title or cover name depending on hints mode."""
    if _no_hints:
        return scenario.cover_name or scenario.name
    return scenario.title


def _run_terraform(
    tf_dir: Path, *args, capture: bool = False
) -> subprocess.CompletedProcess:
    cmd = ["terraform", *args]

    if _debug_mode or _manually_approve_terraform or capture:
        print(f"{DIM}  → {' '.join(cmd)}{RESET}")
        return subprocess.run(
            cmd,
            cwd=tf_dir,
            capture_output=capture,
            text=True,
        )

    label = f"terraform {args[0]}" if args else "terraform"
    return _spinner_run(cmd, tf_dir, label)


def _tf_state_exists(tf_dir: Path) -> bool:
    return (tf_dir / "terraform.tfstate").exists() or (tf_dir / ".terraform").exists()


def _get_deployment_status(scenario: Scenario) -> str:
    if not scenario.has_terraform:
        return f"{DIM}no terraform{RESET}"
    if not scenario.is_configured:
        return f"{YELLOW}not configured{RESET}"

    state_file = scenario.tf_dir / "terraform.tfstate"
    if not state_file.exists():
        return f"{DIM}not deployed{RESET}"

    try:
        state = json.loads(state_file.read_text())
        resources = state.get("resources", [])
        if not resources:
            return f"{DIM}not deployed{RESET}"
        return f"{GREEN}deployed{RESET} ({len(resources)} resources)"
    except (json.JSONDecodeError, KeyError):
        return f"{YELLOW}unknown{RESET}"


def _get_account_tier(args) -> str:
    """Resolve account tier from CLI flag > config > default."""
    tier = getattr(args, "account_tier", None)
    if tier:
        return tier
    config = _load_ociguana_config()
    return config.get("account_tier", "paid")


def _check_always_free_limits(scenario: Scenario, account_tier: str):
    """Block deploy if Always Free constraints are violated."""
    if account_tier != "always-free":
        return

    if scenario.name in ALWAYS_FREE_BLOCKED:
        _die(
            f"'{scenario.name}' requires GenAI Agent Service, which is not available on Always Free accounts.\n"
            f"Use a Free Trial or paid account instead."
        )

    deployed = []
    for s in SCENARIOS:
        if s.name == scenario.name:
            continue
        state_file = s.tf_dir / "terraform.tfstate"
        if not state_file.exists():
            continue
        try:
            state = json.loads(state_file.read_text())
            if state.get("resources"):
                deployed.append(s.name)
        except (json.JSONDecodeError, KeyError):
            pass

    if deployed:
        names = ", ".join(deployed)
        _die(
            f"Always Free accounts support only one challenge at a time (4 OCPU limit).\n"
            f"Currently deployed: {names}\n"
            f"Destroy first with: python ociguana.py destroy {deployed[0]}"
        )


# ---------------------------------------------------------------------------
# Container image helpers (OCIR build & push)
# ---------------------------------------------------------------------------


def _get_ocir_region_prefix(region: str) -> str:
    """Map OCI region to OCIR registry prefix (e.g. eu-frankfurt-1 → fra)."""
    region_map = {
        "us-phoenix-1": "phx",
        "us-ashburn-1": "iad",
        "eu-frankfurt-1": "fra",
        "uk-london-1": "lhr",
        "ca-toronto-1": "yyz",
        "ap-mumbai-1": "bom",
        "ap-tokyo-1": "nrt",
        "ap-seoul-1": "icn",
        "ap-sydney-1": "syd",
        "sa-saopaulo-1": "gru",
        "ap-osaka-1": "kix",
        "eu-zurich-1": "zrh",
        "me-jeddah-1": "jed",
        "eu-amsterdam-1": "ams",
        "ap-hyderabad-1": "hyd",
        "ca-montreal-1": "yul",
        "ap-melbourne-1": "mel",
        "sa-santiago-1": "scl",
        "ap-singapore-1": "sin",
        "il-jerusalem-1": "mtz",
        "eu-marseille-1": "mrs",
        "eu-milan-1": "lin",
        "eu-stockholm-1": "arn",
        "af-johannesburg-1": "jnb",
        "me-dubai-1": "dxb",
        "eu-paris-1": "cdg",
        "eu-madrid-1": "mad",
        "mx-queretaro-1": "qro",
        "us-chicago-1": "ord",
        "us-saltlake-2": "aga",
    }
    return region_map.get(region, region.split("-")[0][:3])


def _get_ocir_namespace() -> str:
    """Get the Object Storage namespace (used as OCIR namespace)."""
    result = subprocess.run(
        ["oci", "os", "ns", "get", "--query", "data", "--raw-output"],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return ""


def _ensure_ocir_login(region_prefix: str, namespace: str):
    """Ensure we're logged into OCIR. Uses auth token from OCI CLI config."""
    registry = f"{region_prefix}.ocir.io"
    result = subprocess.run(
        [
            "docker",
            "manifest",
            "inspect",
            f"{registry}/{namespace}/ociguana-test:nonexistent",
        ],
        capture_output=True,
        text=True,
    )
    # If we get "unauthorized" it means we need to log in
    # If we get "not found" it means we're already authenticated
    if "unauthorized" in result.stderr.lower() or result.returncode != 0:
        print(f"\n{BOLD}OCIR Login Required{RESET}")
        print(f"  Registry: {CYAN}{registry}{RESET}")
        print(f"  Username format: {CYAN}{namespace}/<your-oci-username>{RESET}")
        print(f"  Password: Your OCI Auth Token")
        print(f"  (Create one at: Identity > Users > Auth Tokens)\n")
        print(
            f"  {DIM}Tip: If interactive login fails due to special characters in the token,"
        )
        print(f"  save your token to a file and run:{RESET}")
        print(
            f"  {CYAN}cat token.txt | docker login {registry} -u {namespace}/<username> --password-stdin{RESET}\n"
        )
        login_result = subprocess.run(
            ["docker", "login", registry],
            text=True,
        )
        if login_result.returncode != 0:
            _die(
                "OCIR login failed. Try using --password-stdin:\n"
                f"  cat token.txt | docker login {registry} -u {namespace}/<username> --password-stdin"
            )


def _build_and_push_images(scenario: Scenario, config: dict) -> bool:
    """Build and push container images required by a scenario. Returns True on success."""
    if not scenario.container_images:
        return True

    region = config.get("region", "")
    ocir_prefix = config.get("ocir_prefix", "")

    if not ocir_prefix:
        # Try to construct it from region + namespace
        namespace = _get_ocir_namespace()
        if not namespace or not region:
            _die(
                "ocir_prefix is required for this scenario.\n"
                f"Run {CYAN}python ociguana.py configure{RESET} and set the OCIR registry prefix.\n"
                "Example: fra.ocir.io/mynamespace"
            )
        region_prefix = _get_ocir_region_prefix(region)
        ocir_prefix = f"{region_prefix}.ocir.io/{namespace}"
        print(f"  {DIM}Auto-detected OCIR prefix: {ocir_prefix}{RESET}")

    # Extract region prefix and namespace for login
    parts = ocir_prefix.split("/", 1)
    registry = parts[0]  # e.g. fra.ocir.io
    region_prefix = registry.split(".")[0]  # e.g. fra
    namespace = parts[1] if len(parts) > 1 else _get_ocir_namespace()

    print(f"\n{BOLD}Building container images for: {scenario.title}{RESET}\n")

    for img_spec in scenario.container_images:
        build_dir = scenario.path / img_spec["build_dir"]
        image_name = img_spec["image_name"]
        full_tag = f"{ocir_prefix}/{image_name}:latest"

        if not build_dir.is_dir():
            _die(f"Build directory not found: {build_dir}")

        if not (build_dir / "Dockerfile").exists():
            _die(f"No Dockerfile in {build_dir}")

        # Build
        print(
            f"  {CYAN}Building{RESET} {image_name} from {build_dir.relative_to(REPO_ROOT)}"
        )
        result = subprocess.run(
            ["docker", "build", "--platform", "linux/amd64", "-t", full_tag, "."],
            cwd=build_dir,
            text=True,
        )
        if result.returncode != 0:
            _die(f"Docker build failed for {image_name}.")

        # Login to OCIR
        _ensure_ocir_login(region_prefix, namespace)

        # Push
        print(f"  {CYAN}Pushing{RESET} {full_tag}")
        result = subprocess.run(
            ["docker", "push", full_tag],
            text=True,
        )
        if result.returncode != 0:
            _die(f"Docker push failed for {full_tag}.")

        print(f"  {GREEN}Pushed{RESET} {full_tag}\n")

    return True


# ---------------------------------------------------------------------------
# OCI config helpers
# ---------------------------------------------------------------------------


def _load_ociguana_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_ociguana_config(config: dict):
    CONFIG_FILE.write_text(json.dumps(config, indent=2) + "\n")


def _parse_oci_config() -> dict[str, dict[str, str]]:
    """Parse ~/.oci/config and return {profile_name: {key: value}} dict."""
    profiles: dict[str, dict[str, str]] = {}
    if not OCI_CONFIG_PATH.exists():
        return profiles

    # configparser treats [DEFAULT] specially - it won't appear in sections().
    # OCI config files commonly use [DEFAULT] as the primary profile, so we
    # use RawConfigParser which exposes it as a regular section.
    cp = configparser.RawConfigParser()
    cp.read(OCI_CONFIG_PATH)

    if cp.defaults():
        profiles["DEFAULT"] = dict(cp.defaults())

    for section in cp.sections():
        profiles[section] = dict(cp[section])

    return profiles


def _get_active_profile(args) -> str:
    """Resolve the active OCI profile from --profile flag, config file, or default."""
    if args and getattr(args, "profile", None):
        return args.profile
    config = _load_ociguana_config()
    return config.get("oci_profile", "DEFAULT")


def _get_profile_data(profile_name: str) -> dict[str, str]:
    """Return the profile data dict for a given profile name, or empty dict."""
    profiles = _parse_oci_config()
    return profiles.get(profile_name, {})


def _prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"  {label}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(1)
    return value or default


def _find_ssh_pubkeys() -> list[Path]:
    ssh_dir = Path.home() / ".ssh"
    if not ssh_dir.is_dir():
        return []
    return sorted(ssh_dir.glob("*.pub"))


def _write_tfvars(scenario: Scenario, config: dict, account_tier: str = "paid"):
    """Generate terraform.tfvars for a scenario from the shared config."""
    lines = []
    var_names = _get_tf_var_names(scenario)

    lines.append(f'tenancy_ocid            = "{config["tenancy_ocid"]}"')
    lines.append(f'parent_compartment_ocid = "{config["parent_compartment_ocid"]}"')
    lines.append(f'region                  = "{config["region"]}"')

    if "ssh_public_key" in var_names and config.get("ssh_public_key"):
        lines.append(f'ssh_public_key          = "{config["ssh_public_key"]}"')

    if "ocir_prefix" in var_names and config.get("ocir_prefix"):
        lines.append(f'ocir_prefix             = "{config["ocir_prefix"]}"')

    if "oci_cli_profile" in var_names and config.get("oci_profile"):
        lines.append(f'oci_cli_profile         = "{config["oci_profile"]}"')

    for key in (
        "shared_vault_id",
        "shared_vault_management_endpoint",
        "shared_vault_crypto_endpoint",
    ):
        if key in var_names and config.get(key):
            lines.append(f'{key:<24}= "{config[key]}"')

    overrides = SHAPE_PROFILES.get(account_tier, {})
    for key, value in overrides.items():
        if key in var_names:
            if isinstance(value, bool):
                lines.append(f"{key:<24}= {'true' if value else 'false'}")
            elif isinstance(value, str):
                lines.append(f'{key:<24}= "{value}"')
            else:
                lines.append(f"{key:<24}= {value}")

    tfvars_path = scenario.tf_dir / "terraform.tfvars"
    tfvars_path.write_text("\n".join(lines) + "\n")
    print(f"  {GREEN}Wrote{RESET} {tfvars_path}")


def _get_tf_var_names(scenario: Scenario) -> set[str]:
    """Quick parse of variables.tf to find declared variable names."""
    names = set()
    vars_file = scenario.tf_dir / "variables.tf"
    if not vars_file.exists():
        return names
    for line in vars_file.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("variable "):
            name = stripped.split('"')[1] if '"' in stripped else ""
            if name:
                names.add(name)
    return names


def _apply_profile_to_all_scenarios(profile_name: str):
    """Update all provider.tf files to use the given profile."""
    for scenario in SCENARIOS:
        _set_provider_profile(scenario, profile_name)


def _set_provider_profile(scenario: Scenario, profile: str):
    """Set config_file_profile in the provider block, replacing any existing value."""
    provider_file = scenario.tf_dir / "provider.tf"
    if not provider_file.exists():
        return

    content = provider_file.read_text()

    if "config_file_profile" in content:
        # Replace existing profile value
        import re

        content = re.sub(
            r'config_file_profile\s*=\s*"[^"]*"',
            f'config_file_profile = "{profile}"',
            content,
        )
    else:
        # Insert config_file_profile into the provider block
        content = content.replace(
            "  region           = var.region\n}",
            f'  region              = var.region\n  config_file_profile = "{profile}"\n}}',
        )
        # Handle the original formatting too
        content = content.replace(
            "  region       = var.region\n}",
            f'  region              = var.region\n  config_file_profile = "{profile}"\n}}',
        )

    provider_file.write_text(content)


def _configure_from_profile(profile_name: str):
    """Quick-configure: pull everything from an OCI config profile, save, and generate tfvars."""
    profiles = _parse_oci_config()

    if profile_name not in profiles:
        _die(
            f"Profile '{profile_name}' not found in {OCI_CONFIG_PATH}.\n"
            f"Available profiles: {', '.join(profiles.keys()) if profiles else 'none'}"
        )

    profile_data = profiles[profile_name]
    config = _load_ociguana_config()

    config["oci_profile"] = profile_name
    config["tenancy_ocid"] = profile_data.get("tenancy", config.get("tenancy_ocid", ""))
    config["region"] = profile_data.get("region", config.get("region", ""))
    config.setdefault("parent_compartment_ocid", config["tenancy_ocid"])

    print(
        f"\n{BOLD}Quick configure with profile '{CYAN}{profile_name}{RESET}{BOLD}'{RESET}\n"
    )
    print(f"  Tenancy:     {config['tenancy_ocid']}")
    print(f"  Region:      {config['region']}")
    print(f"  Compartment: {config['parent_compartment_ocid']}")

    _save_ociguana_config(config)
    print(f"\n  {GREEN}Saved{RESET} {CONFIG_FILE}\n")

    # Update all provider.tf files
    print(f"{BOLD}Setting profile '{profile_name}' on all scenarios:{RESET}\n")
    _apply_profile_to_all_scenarios(profile_name)
    for s in SCENARIOS:
        print(f"  {GREEN}Updated{RESET} {s.tf_dir / 'provider.tf'}")

    # Generate tfvars if we have enough info
    if config.get("tenancy_ocid") and config.get("parent_compartment_ocid"):
        account_tier = config.get("account_tier", "paid")
        print(f"\n{BOLD}Generating terraform.tfvars:{RESET}\n")
        for scenario in SCENARIOS:
            if scenario.has_terraform:
                _write_tfvars(scenario, config, account_tier)

    print(f"\n{GREEN}{BOLD}Done.{RESET} Using profile '{CYAN}{profile_name}{RESET}'.")
    print(
        f"Run {CYAN}python ociguana.py configure{RESET} (without --profile) for full wizard.\n"
    )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_configure(args):
    # Quick mode: --profile flag just picks a profile and exits
    profile_flag = getattr(args, "profile", None) if args else None
    if profile_flag:
        _configure_from_profile(profile_flag)
        return

    print(f"\n{BOLD}OCIguana Configuration{RESET}\n")

    config = _load_ociguana_config()
    profiles = _parse_oci_config()

    # --- OCI CLI profile ---
    if profiles:
        print(f"  Found OCI config at {CYAN}{OCI_CONFIG_PATH}{RESET}")
        profile_names = list(profiles.keys())
        for i, name in enumerate(profile_names, 1):
            marker = (
                f" {GREEN}(current){RESET}" if name == config.get("oci_profile") else ""
            )
            print(f"    {CYAN}{i}{RESET}. {name}{marker}")
        print()

        print(
            f"  {CYAN}q{RESET}. Quick setup - just pick a profile (uses tenancy/region from profile)"
        )
        print(f"  {CYAN}f{RESET}. Full setup  - configure everything interactively\n")

        mode = _prompt("Setup mode", "q")

        if mode.lower() == "q":
            default_profile = config.get("oci_profile", profile_names[0])
            profile_name = _prompt("Profile name or number", default_profile)

            # Allow picking by number
            try:
                idx = int(profile_name) - 1
                if 0 <= idx < len(profile_names):
                    profile_name = profile_names[idx]
            except ValueError:
                pass

            _configure_from_profile(profile_name)
            return

        # Full setup continues below
        default_profile = config.get("oci_profile", profile_names[0])
        profile_name = _prompt("OCI config profile", default_profile)

        try:
            idx = int(profile_name) - 1
            if 0 <= idx < len(profile_names):
                profile_name = profile_names[idx]
        except ValueError:
            pass

        if profile_name not in profiles:
            print(
                f"{YELLOW}  Profile '{profile_name}' not found in {OCI_CONFIG_PATH}{RESET}"
            )
            print(f"  Will proceed with manual entry.\n")
            profile_data = {}
        else:
            profile_data = profiles[profile_name]
            config["oci_profile"] = profile_name
            print(f"  {GREEN}Using profile '{profile_name}'{RESET}\n")
    else:
        print(f"  {YELLOW}No OCI config file found at {OCI_CONFIG_PATH}{RESET}")
        print(f"  You can create one with: oci setup config\n")
        profile_data = {}
        profile_name = ""

    # --- Core OCI values ---
    config["tenancy_ocid"] = _prompt(
        "Tenancy OCID",
        config.get("tenancy_ocid", profile_data.get("tenancy", "")),
    )

    config["region"] = _prompt(
        "Region",
        config.get("region", profile_data.get("region", "")),
    )

    config["parent_compartment_ocid"] = _prompt(
        "Parent compartment OCID (each scenario creates its own child compartment under this)",
        config.get("parent_compartment_ocid", config["tenancy_ocid"]),
    )

    # --- SSH public key ---
    print()
    pubkeys = _find_ssh_pubkeys()
    current_ssh = config.get("ssh_public_key", "")

    if pubkeys:
        print(f"  Found SSH public keys:")
        for i, pk in enumerate(pubkeys, 1):
            print(f"    {CYAN}{i}{RESET}. {pk.name}")
        print(f"    {CYAN}m{RESET}. Enter manually")
        print(f"    {CYAN}s{RESET}. Skip (not all scenarios need SSH)\n")

        ssh_choice = _prompt("SSH key choice", "1")

        if ssh_choice.lower() == "s":
            config["ssh_public_key"] = ""
        elif ssh_choice.lower() == "m":
            config["ssh_public_key"] = _prompt("SSH public key string", current_ssh)
        else:
            try:
                idx = int(ssh_choice) - 1
                if 0 <= idx < len(pubkeys):
                    config["ssh_public_key"] = pubkeys[idx].read_text().strip()
                    print(f"  {GREEN}Using{RESET} {pubkeys[idx].name}")
                else:
                    config["ssh_public_key"] = _prompt(
                        "SSH public key string", current_ssh
                    )
            except ValueError:
                config["ssh_public_key"] = _prompt("SSH public key string", current_ssh)
    else:
        config["ssh_public_key"] = _prompt(
            "SSH public key (paste, or leave blank to skip)", current_ssh
        )

    # --- Scenario-specific values ---
    print(f"\n{BOLD}Scenario-specific settings:{RESET}\n")

    config["ocir_prefix"] = _prompt(
        "OCIR registry prefix for Functions (e.g. phx.ocir.io/mynamespace)",
        config.get("ocir_prefix", ""),
    )

    # --- Account tier ---
    print(f"\n{BOLD}Account tier:{RESET}")
    print(f"  {CYAN}1{RESET}. paid         - Full access, no restrictions")
    print(f"  {CYAN}2{RESET}. free-trial   - 30 days / $300 credits, all shapes")
    print(f"  {CYAN}3{RESET}. always-free  - ARM only (VM.Standard.A1.Flex), 4 OCPU / 24 GB total\n")

    tier_choices = {"1": "paid", "2": "free-trial", "3": "always-free"}
    current_tier = config.get("account_tier", "paid")
    default_num = next((k for k, v in tier_choices.items() if v == current_tier), "1")
    tier_input = _prompt("Account tier (1/2/3)", default_num)
    config["account_tier"] = tier_choices.get(tier_input, tier_input if tier_input in ACCOUNT_TIERS else "paid")

    # --- Save ---
    _save_ociguana_config(config)
    print(f"\n  {GREEN}Saved{RESET} {CONFIG_FILE}\n")

    # --- Generate terraform.tfvars for all scenarios ---
    account_tier = config.get("account_tier", "paid")
    print(f"{BOLD}Generating terraform.tfvars for each scenario:{RESET}\n")
    for scenario in SCENARIOS:
        if scenario.has_terraform:
            _write_tfvars(scenario, config, account_tier)

    # --- Update provider.tf with the chosen profile ---
    if profile_name:
        print(f"\n{BOLD}Setting profile '{profile_name}' on all scenarios:{RESET}\n")
        _apply_profile_to_all_scenarios(profile_name)
        for s in SCENARIOS:
            print(f"  {GREEN}Updated{RESET} {s.tf_dir / 'provider.tf'}")

    print(f"\n{GREEN}{BOLD}Configuration complete.{RESET}")
    print(f"Run {CYAN}python ociguana.py deploy <scenario>{RESET} to deploy.\n")


def cmd_config(args):
    config = _load_ociguana_config()
    action = args.config_action

    if action == "show":
        if not config:
            print(
                f"\n{DIM}No configuration found. Run {CYAN}python ociguana.py configure{RESET}{DIM} first.{RESET}\n"
            )
            return
        print(f"\n{BOLD}Current configuration{RESET} ({CONFIG_FILE}):\n")
        for key, desc in CONFIG_KEYS.items():
            value = config.get(key, "")
            if value:
                display = (
                    value
                    if key != "ssh_public_key"
                    else f"{value[:40]}..."
                    if len(value) > 40
                    else value
                )
                print(f"  {CYAN}{key:<28}{RESET} {display}")
            else:
                print(f"  {DIM}{key:<28} (not set){RESET}")
        # Show any extra keys not in CONFIG_KEYS
        for key, value in config.items():
            if key not in CONFIG_KEYS:
                print(f"  {YELLOW}{key:<28}{RESET} {value}")
        print()

    elif action == "get":
        key = args.key
        if key not in config:
            if key in CONFIG_KEYS:
                print(f"{DIM}(not set){RESET}")
            else:
                _die(
                    f"Unknown config key '{key}'.\nValid keys: {', '.join(CONFIG_KEYS.keys())}"
                )
            return
        print(config[key])

    elif action == "set":
        key = args.key
        value = args.value
        if key not in CONFIG_KEYS:
            _die(
                f"Unknown config key '{key}'.\nValid keys: {', '.join(CONFIG_KEYS.keys())}"
            )
        config[key] = value
        _save_ociguana_config(config)
        print(f"  {GREEN}Set{RESET} {CYAN}{key}{RESET} = {value}")

    elif action == "unset":
        key = args.key
        if key not in config:
            print(f"{DIM}Key '{key}' is not set.{RESET}")
            return
        del config[key]
        _save_ociguana_config(config)
        print(f"  {GREEN}Removed{RESET} {CYAN}{key}{RESET}")

    elif action == "keys":
        print(f"\n{BOLD}Available config keys:{RESET}\n")
        for key, desc in CONFIG_KEYS.items():
            is_set = key in config and config[key]
            marker = f"{GREEN}●{RESET}" if is_set else f"{DIM}○{RESET}"
            print(f"  {marker} {CYAN}{key:<28}{RESET} {DIM}{desc}{RESET}")
        print()


def cmd_list(_args):
    _show_active_profile(_args)
    print(BANNER)
    print(f"{BOLD}Available Scenarios:{RESET}\n")
    for i, s in enumerate(SCENARIOS, 1):
        status = _get_deployment_status(s)
        if _no_hints:
            print(f"  {CYAN}{i}. {_display_title(s)}{RESET} - {status}")
        else:
            print(f"  {CYAN}{i}. {s.name}{RESET}")
            print(f"     {BOLD}{s.title}{RESET}")
            print(
                f"     Difficulty: {s.difficulty} | Deploy: {s.deploy_time} | Status: {status}"
            )
            print(f"     {DIM}{s.description}{RESET}")
        print()


def cmd_status(_args):
    _show_active_profile(_args)
    print(f"\n{BOLD}Deployment Status:{RESET}\n")
    for s in SCENARIOS:
        status = _get_deployment_status(s)
        configured = f"{GREEN}yes{RESET}" if s.is_configured else f"{RED}no{RESET}"
        label = _display_title(s) if _no_hints else s.name
        print(f"  {CYAN}{label:<25}{RESET} configured: {configured}  status: {status}")
    print()


def cmd_info(args):
    scenario = _resolve_scenario(args.scenario)
    if _no_hints:
        print(f"\n{BOLD}{_display_title(scenario)}{RESET}")
        starting_point = _extract_starting_point(scenario)
        if starting_point:
            print(f"\n{BOLD}Starting Point:{RESET}")
            print(f"{textwrap.indent(starting_point, '  ')}")
        else:
            print(f"\n{DIM}Deploy this scenario to see connection details.{RESET}")
        print()
        return
    readme = scenario.path / "README.md"
    if readme.exists():
        print(f"\n{readme.read_text()}")
    else:
        print(f"\n{BOLD}{scenario.title}{RESET}")
        print(f"Difficulty: {scenario.difficulty}")
        print(f"Path: {scenario.path}")
        print(f"\n{scenario.description}")


def cmd_deploy(args):
    scenario = _resolve_scenario(args.scenario)
    _ensure_profile(args, scenario)
    account_tier = _get_account_tier(args)

    if not scenario.has_terraform:
        _die(f"Scenario '{scenario.name}' has no terraform directory.")

    _check_always_free_limits(scenario, account_tier)

    if not scenario.is_configured:
        print(f"\n{YELLOW}No terraform.tfvars found.{RESET}")
        print(
            f"Run {CYAN}python ociguana.py configure{RESET} first, or copy the example:\n"
        )
        print(f"  cp {scenario.tfvars_example} {scenario.tfvars_file}")
        print(f"  $EDITOR {scenario.tfvars_file}\n")

        if scenario.tfvars_example.exists():
            print(f"{DIM}Example contents:{RESET}")
            print(textwrap.indent(scenario.tfvars_example.read_text(), "  "))

        _die("Configure terraform.tfvars first, then re-run deploy.")

    if account_tier != "paid":
        config = _load_ociguana_config()
        _write_tfvars(scenario, config, account_tier)

    print(f"\n{BOLD}Deploying: {scenario.title}{RESET}")
    if account_tier != "paid":
        print(f"  {CYAN}Account tier: {account_tier}{RESET}")
    if scenario.deploy_time:
        print(f"  {DIM}Estimated time: {scenario.deploy_time}{RESET}")
    print()

    # Build and push container images if required
    if scenario.container_images:
        config = _load_ociguana_config()
        # Also try to read ocir_prefix from tfvars if not in config
        if not config.get("ocir_prefix"):
            try:
                for line in scenario.tfvars_file.read_text().splitlines():
                    if line.strip().startswith("ocir_prefix"):
                        config["ocir_prefix"] = line.split("=", 1)[1].strip().strip('"')
            except OSError:
                pass
        _build_and_push_images(scenario, config)

    result = _run_terraform(scenario.tf_dir, "init", "-input=false")
    if result.returncode != 0:
        _die("terraform init failed.")

    manual = getattr(args, "manually_approve_terraform", False)
    auto_approve = [] if manual else ["-auto-approve"]
    result = _run_terraform(scenario.tf_dir, "apply", "-input=false", *auto_approve)
    if result.returncode != 0:
        _die("terraform apply failed.")

    print(f"\n{GREEN}{BOLD}Deployed successfully.{RESET}\n")
    _show_outputs(scenario)
    _show_scenario_briefing(scenario)


def cmd_destroy(args):
    scenario = _resolve_scenario(args.scenario)
    _ensure_profile(args, scenario)

    if not scenario.has_terraform:
        _die(f"Scenario '{scenario.name}' has no terraform directory.")

    if not _tf_state_exists(scenario.tf_dir):
        print(f"{DIM}Nothing to destroy - no state found for '{scenario.name}'.{RESET}")
        return

    print(f"\n{BOLD}Destroying: {scenario.title}{RESET}\n")

    manual = getattr(args, "manually_approve_terraform", False)
    auto_approve = [] if manual else ["-auto-approve"]
    result = _run_terraform(scenario.tf_dir, "destroy", "-input=false", *auto_approve)
    if result.returncode != 0:
        _die("terraform destroy failed.")

    print(f"\n{GREEN}{BOLD}Destroyed successfully.{RESET}")


def cmd_redeploy(args):
    print(f"\n{BOLD}Redeploying (destroy + deploy):{RESET}")
    cmd_destroy(args)
    cmd_deploy(args)


def cmd_outputs(args):
    scenario = _resolve_scenario(args.scenario)
    _show_outputs(scenario)


def cmd_push(args):
    config = _load_ociguana_config()
    image = args.image
    tag = args.tag or "latest"

    # Check credentials early
    username = config.get("ocir_username", "")
    auth_token = config.get("ocir_auth_token", "")

    if not username or not auth_token:
        _die(
            "OCIR credentials not configured.\n"
            f"Run:\n"
            f"  python ociguana.py config set ocir_username <namespace>/<username>\n"
            f"  python ociguana.py config set ocir_auth_token <token>\n\n"
            f"Create an Auth Token at: OCI Console > Identity > Users > Auth Tokens"
        )

    region = config.get("region", "")
    if not region:
        _die(
            "Region not configured. Run: python ociguana.py config set region <region>"
        )

    ocir_prefix = config.get("ocir_prefix", "")
    if not ocir_prefix:
        namespace = _get_ocir_namespace()
        if not namespace:
            _die(
                "ocir_prefix not configured and could not auto-detect namespace.\n"
                f"Run: python ociguana.py config set ocir_prefix <prefix>"
            )
        region_prefix = _get_ocir_region_prefix(region)
        ocir_prefix = f"{region_prefix}.ocir.io/{namespace}"
        print(f"  {DIM}Auto-detected OCIR prefix: {ocir_prefix}{RESET}")

    registry = ocir_prefix.split("/")[0]

    print(f"\n{BOLD}Logging in to {CYAN}{registry}{RESET}...")
    login_result = subprocess.run(
        ["docker", "login", registry, "-u", username, "--password-stdin"],
        input=auth_token,
        capture_output=True,
        text=True,
    )
    if login_result.returncode != 0:
        _die(f"Docker login failed:\n{login_result.stderr}")
    print(f"  {GREEN}Authenticated{RESET}\n")

    full_tag = f"{ocir_prefix}/{image}:{tag}"

    # Determine what local image to push
    local_image = args.local_image or image

    # Check if the full OCIR tag already exists locally
    inspect_result = subprocess.run(
        ["docker", "image", "inspect", full_tag],
        capture_output=True,
        text=True,
    )
    if inspect_result.returncode == 0:
        print(f"  {DIM}Image {full_tag} already tagged locally{RESET}")
    elif local_image == full_tag:
        _die(f"Image not found locally: {full_tag}")
    else:
        print(f"  {CYAN}Tagging{RESET} {local_image} → {full_tag}")
        tag_result = subprocess.run(
            ["docker", "tag", local_image, full_tag],
            capture_output=True,
            text=True,
        )
        if tag_result.returncode != 0:
            _die(f"Docker tag failed:\n{tag_result.stderr}")

    print(f"  {CYAN}Pushing{RESET} {full_tag}")
    push_result = subprocess.run(["docker", "push", full_tag], text=True)
    if push_result.returncode != 0:
        _die("Docker push failed.")

    print(f"\n  {GREEN}{BOLD}Pushed{RESET} {full_tag}\n")


def cmd_interactive(args):
    print(BANNER)
    _show_active_profile(args)

    while True:
        print(f"{BOLD}Scenarios:{RESET}\n")
        for i, s in enumerate(SCENARIOS, 1):
            status = _get_deployment_status(s)
            if _no_hints:
                print(f"  {CYAN}{i}{RESET}. {_display_title(s)} - {status}")
            else:
                print(
                    f"  {CYAN}{i}{RESET}. {s.title} [{s.difficulty}, {s.deploy_time}] - {status}"
                )

        print(f"\n{BOLD}Actions:{RESET}")
        print(
            f"  {CYAN}c{RESET} Configure {CYAN}d{RESET} Deploy    {CYAN}x{RESET} Destroy    {CYAN}r{RESET} Redeploy"
        )
        print(
            f"  {CYAN}i{RESET} Info      {CYAN}o{RESET} Outputs   {CYAN}s{RESET} Status"
        )
        print(f"  {CYAN}q{RESET} Quit\n")

        try:
            choice = input(f"{BOLD}> {RESET}").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if choice == "q":
            break
        elif choice == "c":
            cmd_configure(args)
            continue
        elif choice == "s":
            cmd_status(args)
            continue
        elif choice in ("d", "x", "r", "i", "o"):
            scenario = _pick_scenario()
            if scenario is None:
                continue

            ns = argparse.Namespace(
                scenario=scenario.name,
                yes=True,
                manually_approve_terraform=_manually_approve_terraform,
                debug=_debug_mode,
                profile=getattr(args, "profile", None),
            )

            if choice == "d":
                cmd_deploy(ns)
            elif choice == "x":
                cmd_destroy(ns)
            elif choice == "r":
                cmd_redeploy(ns)
            elif choice == "i":
                cmd_info(ns)
            elif choice == "o":
                cmd_outputs(ns)
        else:
            print(f"{RED}Unknown choice '{choice}'{RESET}\n")


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _show_active_profile(args):
    profile = _get_active_profile(args)
    source = (
        "from --profile" if (args and getattr(args, "profile", None)) else "from config"
    )
    print(f"  {DIM}Active OCI profile: {CYAN}{profile}{RESET} {DIM}({source}){RESET}\n")


def _ensure_profile(args, scenario: Scenario):
    """If --profile was passed at runtime, update this scenario's provider.tf to match."""
    profile = getattr(args, "profile", None) if args else None
    if profile:
        _set_provider_profile(scenario, profile)


def _pick_scenario() -> Scenario | None:
    """Display an interactive menu to select a scenario with detailed information."""
    print(f"\n{BOLD}Select a Scenario:{RESET}\n")

    for i, s in enumerate(SCENARIOS, 1):
        status = _get_deployment_status(s)
        configured = f"{GREEN}✓{RESET}" if s.is_configured else f"{RED}✗{RESET}"

        if _no_hints:
            print(f"  {CYAN}{BOLD}{i}{RESET}. {BOLD}{_display_title(s)}{RESET}")
            print(f"     Configured: {configured} | Status: {status}")
        else:
            print(f"  {CYAN}{BOLD}{i}{RESET}. {BOLD}{s.title}{RESET}")
            print(f"     Name: {CYAN}{s.name}{RESET}")
            print(
                f"     Difficulty: {s.difficulty} | Deploy: {s.deploy_time} | Configured: {configured} | Status: {status}"
            )
            print(f"     {DIM}{s.description}{RESET}")
        print()

    print(f"  {CYAN}b{RESET}. Back to main menu\n")

    try:
        raw = input(
            f"  {BOLD}Choose scenario (1-{len(SCENARIOS)} or name):{RESET} "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None

    if raw.lower() == "b":
        return None

    try:
        idx = int(raw) - 1
        if 0 <= idx < len(SCENARIOS):
            return SCENARIOS[idx]
    except ValueError:
        if raw in SCENARIO_MAP:
            return SCENARIO_MAP[raw]

    print(f"{RED}Invalid selection.{RESET}\n")
    return None


def _resolve_scenario(name: str) -> Scenario:
    if name in SCENARIO_MAP:
        return SCENARIO_MAP[name]

    try:
        idx = int(name) - 1
        if 0 <= idx < len(SCENARIOS):
            return SCENARIOS[idx]
    except ValueError:
        pass

    matches = [s for s in SCENARIOS if name in s.name]
    if len(matches) == 1:
        return matches[0]

    _die(f"Unknown scenario '{name}'. Available: {', '.join(SCENARIO_MAP.keys())}")


def _extract_starting_point(scenario: Scenario) -> str:
    """Extract the 'Starting Point' section from the scenario's README."""
    readme = scenario.path / "README.md"
    if not readme.exists():
        return ""

    content = readme.read_text()
    lines = content.splitlines()

    # Find "## Starting Point" section
    start_idx = None
    for i, line in enumerate(lines):
        if line.strip().lower() == "## starting point":
            start_idx = i + 1
            break

    if start_idx is None:
        return ""

    # Collect lines until next section (starts with ##) or end
    starting_point_lines = []
    for i in range(start_idx, len(lines)):
        line = lines[i]
        if line.strip().startswith("##"):
            break
        # Skip empty lines at the start
        if not starting_point_lines and not line.strip():
            continue
        starting_point_lines.append(line)

    # Clean up trailing empty lines
    while starting_point_lines and not starting_point_lines[-1].strip():
        starting_point_lines.pop()

    return "\n".join(starting_point_lines)


def _show_scenario_briefing(scenario: Scenario):
    """Display scenario context after successful deployment."""
    print(f"\n{BOLD}{'=' * 70}{RESET}")
    print(f"{BOLD}{CYAN}Scenario Briefing{RESET}")
    print(f"{BOLD}{'=' * 70}{RESET}\n")

    if _no_hints:
        print(f"{BOLD}Scenario:{RESET} {_display_title(scenario)}")
    else:
        print(f"{BOLD}Title:{RESET} {scenario.title}")
        print(f"{BOLD}Difficulty:{RESET} {scenario.difficulty}")
        print(f"\n{BOLD}Description:{RESET}")
        print(f"{textwrap.indent(scenario.description, '  ')}\n")

    starting_point = _extract_starting_point(scenario)
    if starting_point:
        print(f"\n{BOLD}Starting Point:{RESET}")
        print(f"{textwrap.indent(starting_point, '  ')}\n")

    print(f"{BOLD}{'=' * 70}{RESET}\n")


def _show_outputs(scenario: Scenario):
    if not scenario.has_terraform or not _tf_state_exists(scenario.tf_dir):
        print(f"{DIM}No deployment state found.{RESET}")
        return

    result = _run_terraform(scenario.tf_dir, "output", "-json", capture=True)
    if result.returncode != 0 or not result.stdout.strip():
        print(f"{DIM}No outputs available.{RESET}")
        return

    try:
        outputs = json.loads(result.stdout)
    except json.JSONDecodeError:
        print(f"{DIM}Could not parse outputs.{RESET}")
        return

    print(f"\n{BOLD}Outputs for {_display_title(scenario)}:{RESET}\n")
    for key, val in outputs.items():
        value = val.get("value", "")
        sensitive = val.get("sensitive", False)
        display = (
            f"{RED}<sensitive - use `terraform output {key}`>{RESET}"
            if sensitive
            else value
        )
        print(f"  {CYAN}{key}{RESET} = {display}")
    print()


def _die(msg: str):
    print(f"\n{RED}{msg}{RESET}\n", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        prog="ociguana",
        description="OCIguana - deploy and manage OCI attack scenarios",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="(deprecated, now the default) Auto-approve terraform operations",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Show full terraform output instead of a spinner",
    )
    parser.add_argument(
        "--manually-approve-terraform",
        action="store_true",
        help="Require manual 'yes' for terraform apply/destroy (disables auto-approve)",
    )
    parser.add_argument(
        "--no-hints",
        action="store_true",
        help="Hide scenario titles, descriptions, and difficulty - show only cover names and connection info",
    )
    parser.add_argument(
        "--profile",
        help="OCI config profile to use (overrides saved config for this run)",
    )
    tier_group = parser.add_mutually_exclusive_group()
    tier_group.add_argument(
        "--free-trial",
        action="store_const",
        const="free-trial",
        dest="account_tier",
        help="Deploy using Free Trial constraints (all shapes, instance limits)",
    )
    tier_group.add_argument(
        "--always-free",
        action="store_const",
        const="always-free",
        dest="account_tier",
        help="Deploy using Always Free constraints (ARM only, 4 OCPU total)",
    )
    subparsers = parser.add_subparsers(dest="command")

    # Shared so --profile also works after the subcommand (e.g. `deploy 1 --profile x`
    # or `workshop status --profile x`), not just before it on the top-level parser.
    profile_parent = argparse.ArgumentParser(add_help=False)
    profile_parent.add_argument(
        "--profile", help="OCI config profile to use (overrides saved config for this run)"
    )

    p_configure = subparsers.add_parser(
        "configure", help="Set up OCI credentials and generate terraform.tfvars"
    )
    p_configure.add_argument(
        "--profile", help="Quick setup: just pick this profile and exit"
    )

    p_config = subparsers.add_parser(
        "config", help="View or modify config values directly"
    )
    config_sub = p_config.add_subparsers(dest="config_action")
    config_sub.add_parser("show", help="Display all config values")
    config_sub.add_parser("keys", help="List available config keys")
    p_config_get = config_sub.add_parser("get", help="Get a config value")
    p_config_get.add_argument("key", help="Config key name")
    p_config_set = config_sub.add_parser("set", help="Set a config value")
    p_config_set.add_argument("key", help="Config key name")
    p_config_set.add_argument("value", help="Value to set")
    p_config_unset = config_sub.add_parser("unset", help="Remove a config value")
    p_config_unset.add_argument("key", help="Config key name")

    subparsers.add_parser("list", help="List all scenarios", parents=[profile_parent])
    subparsers.add_parser(
        "status",
        help="Show deployment status of all scenarios",
        parents=[profile_parent],
    )

    for cmd_name in ("deploy", "destroy", "redeploy", "info", "outputs"):
        p = subparsers.add_parser(
            cmd_name,
            help=f"{cmd_name.capitalize()} a scenario",
            parents=[profile_parent],
        )
        p.add_argument("scenario", help="Scenario name, number, or partial match")
        p.add_argument(
            "-y", "--yes", action="store_true", help="(deprecated, now the default)"
        )
        p.add_argument(
            "--debug", action="store_true", help="Show full terraform output"
        )
        p.add_argument(
            "--manually-approve-terraform",
            action="store_true",
            help="Require manual 'yes' for terraform",
        )

    p_push = subparsers.add_parser(
        "push",
        help="Build and push a container image to OCIR",
        parents=[profile_parent],
    )
    p_push.add_argument("image", help="Image name in OCIR (e.g. ociguana-iam-helper)")
    p_push.add_argument(
        "-t", "--tag", default="latest", help="Image tag (default: latest)"
    )
    p_push.add_argument(
        "--local-image",
        help="Local image to tag and push (default: same as image name)",
    )

    # --- Workshop subcommand ---
    p_workshop = subparsers.add_parser(
        "workshop",
        help="Multi-participant workshop server and management",
        parents=[profile_parent],
    )
    workshop_sub = p_workshop.add_subparsers(dest="workshop_action")

    p_ws_serve = workshop_sub.add_parser(
        "serve", help="Start the workshop web server", parents=[profile_parent]
    )
    p_ws_serve.add_argument(
        "--port", type=int, default=9000, help="Port (default: 9000)"
    )
    p_ws_serve.add_argument("--host", default="0.0.0.0", help="Host (default: 0.0.0.0)")

    p_ws_configure = workshop_sub.add_parser(
        "configure",
        help="Configure workshop settings (Google OAuth, allowed emails)",
        parents=[profile_parent],
    )

    p_ws_status = workshop_sub.add_parser(
        "status",
        help="Show workshop deployment status for all participants",
        parents=[profile_parent],
    )

    p_ws_destroy = workshop_sub.add_parser(
        "destroy-all",
        help="Destroy all workshop deployments",
        parents=[profile_parent],
    )

    args = parser.parse_args()

    global _debug_mode, _manually_approve_terraform, _no_hints
    _debug_mode = getattr(args, "debug", False)
    _manually_approve_terraform = getattr(args, "manually_approve_terraform", False)
    _no_hints = getattr(args, "no_hints", False)

    if _debug_mode:
        print(f"  {DIM}Debug mode: showing full terraform output{RESET}\n")

    if args.command is None:
        cmd_interactive(args)
    elif args.command == "configure":
        cmd_configure(args)
    elif args.command == "config":
        if not args.config_action:
            cmd_config(argparse.Namespace(config_action="show", key=None, value=None))
        else:
            cmd_config(args)
    elif args.command == "list":
        cmd_list(args)
    elif args.command == "status":
        cmd_status(args)
    elif args.command == "deploy":
        cmd_deploy(args)
    elif args.command == "destroy":
        cmd_destroy(args)
    elif args.command == "redeploy":
        cmd_redeploy(args)
    elif args.command == "info":
        cmd_info(args)
    elif args.command == "outputs":
        cmd_outputs(args)
    elif args.command == "push":
        cmd_push(args)
    elif args.command == "workshop":
        cmd_workshop(args)


def cmd_workshop(args):
    action = getattr(args, "workshop_action", None)
    if action is None:
        print(f"\n{BOLD}Workshop commands:{RESET}")
        print(
            f"  {CYAN}python ociguana.py workshop configure{RESET}  - Set up Google OAuth & allowed emails"
        )
        print(
            f"  {CYAN}python ociguana.py workshop serve{RESET}      - Start the workshop web server"
        )
        print(
            f"  {CYAN}python ociguana.py workshop status{RESET}     - Show all participant deployment statuses"
        )
        print(
            f"  {CYAN}python ociguana.py workshop destroy-all{RESET} - Tear down all workshop deployments"
        )
        print()
        return

    if action == "serve":
        _workshop_serve(args)
    elif action == "configure":
        _workshop_configure()
    elif action == "status":
        _workshop_status()
    elif action == "destroy-all":
        _workshop_destroy_all()


def _workshop_serve(args):
    try:
        from workshop.server import run_server
    except ImportError as e:
        _die(
            f"Missing dependencies for workshop server: {e}\n"
            f"Install with: pip install -r workshop/requirements.txt"
        )

    local_mode = os.environ.get("OCIGUANA_LOCAL", "").strip() in ("1", "true", "yes")
    if not local_mode:
        if not os.environ.get("WORKSHOP_ADMIN_PASSPHRASE"):
            _die(
                "WORKSHOP_ADMIN_PASSPHRASE env var not set.\n"
                f"  Set it before starting the server."
            )

    port = getattr(args, "port", 9000)
    host = getattr(args, "host", "0.0.0.0")
    print(f"\n{BOLD}Starting OCIguana Workshop Server{RESET}")
    print(f"  URL: {CYAN}http://localhost:{port}{RESET}")
    print(f"  Press Ctrl+C to stop\n")
    run_server(host=host, port=port, debug=True)


def _workshop_configure():
    print(f"\n{BOLD}Workshop Configuration{RESET}\n")

    from workshop.config import load_workshop_config, save_workshop_config

    config = load_workshop_config()

    print(f"  {BOLD}Enrollment Settings:{RESET}")
    print(f"  Participants join by scanning a QR code shown on the admin page.\n")

    max_str = _prompt(
        "Max participants",
        str(config.get("max_participants", 20)),
    )
    config["max_participants"] = int(max_str) if max_str.isdigit() else 20

    print(f"\n  {BOLD}CTF Flags (leave blank to disable flag submission):{RESET}")
    print(f"  Set the expected flag string for each challenge.\n")
    existing_flags = config.get("flags", {})
    flags = {}
    from workshop.config import CHALLENGES
    for ch in CHALLENGES:
        flag_val = _prompt(f"  Flag for {ch}", existing_flags.get(ch, ""))
        if flag_val:
            flags[ch] = flag_val
    config["flags"] = flags

    save_workshop_config(config)
    print(f"\n  {GREEN}Saved{RESET} workshop/workshop.json")
    print(
        f"\n  Start the server with: {CYAN}python ociguana.py workshop serve{RESET}\n"
    )


def _find_public_ip(outputs: dict) -> str:
    """Pull the bastion/instance public IP out of a deployment's terraform outputs.

    Different challenges name this output differently (or, like vault-hopper,
    don't provision a public instance at all), so check the common names first
    and fall back to any output key that looks like a public IP.
    """
    for key in ("bastion_public_ip", "public_ip", "instance_public_ip"):
        if outputs.get(key):
            return outputs[key]
    for key, value in outputs.items():
        if "public_ip" in key and value:
            return value
    return ""


def _workshop_status():
    from workshop.config import load_manifest, CHALLENGES

    manifest = load_manifest()

    if not manifest:
        print(f"\n{DIM}No workshop deployments found.{RESET}\n")
        return

    col_width = 30
    print(f"\n{BOLD}Workshop Deployment Status:{RESET}\n")
    header = f"  {'Participant':<15}"
    for ch in CHALLENGES:
        header += f" {ch:<{col_width}}"
    print(header)
    print(f"  {'-' * (15 + col_width * len(CHALLENGES))}")

    for participant, data in sorted(manifest.items()):
        row = f"  {CYAN}{participant:<15}{RESET}"
        for ch in CHALLENGES:
            entry = data.get(ch, {})
            status = entry.get("status", "not_deployed")
            color = {
                "deployed": GREEN,
                "deploying": CYAN,
                "error": RED,
                "destroying": YELLOW,
            }.get(status, DIM)
            ip = _find_public_ip(entry.get("outputs", {})) if status == "deployed" else ""
            cell = f"{status} ({ip})" if ip else status
            row += f" {color}{cell:<{col_width}}{RESET}"
        print(row)
    print()


def _workshop_destroy_all():
    from workshop.config import load_manifest, CHALLENGES
    from workshop.deployer import destroy_challenge

    manifest = load_manifest()

    if not manifest:
        print(f"\n{DIM}No workshop deployments to destroy.{RESET}\n")
        return

    deployments = []
    for participant, data in manifest.items():
        for ch in CHALLENGES:
            if data.get(ch, {}).get("status") in ("deployed", "error"):
                deployments.append((participant, ch))

    if not deployments:
        print(f"\n{DIM}No active deployments to destroy.{RESET}\n")
        return

    print(f"\n{BOLD}Destroying {len(deployments)} deployment(s):{RESET}\n")
    for participant, ch in deployments:
        print(f"  {CYAN}Destroying{RESET} {participant}/{ch}...")
        destroy_challenge(participant, ch)
        print(f"  {GREEN}Done{RESET} {participant}/{ch}")

    print(f"\n{GREEN}{BOLD}All workshop deployments destroyed.{RESET}\n")


if __name__ == "__main__":
    main()
