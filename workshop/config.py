"""Workshop configuration."""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path

WORKSHOP_DIR = Path(__file__).resolve().parent
REPO_ROOT = WORKSHOP_DIR.parent
CHALLENGES_DIR = REPO_ROOT / "challenges"
STATE_DIR = WORKSHOP_DIR / "state"
KEYS_DIR = REPO_ROOT / "keys"
MANIFEST_FILE = STATE_DIR / "manifest.json"
LEADERBOARD_FILE = STATE_DIR / "leaderboard.json"
ATTEMPTS_FILE = STATE_DIR / "attempts.json"
ENROLLMENTS_FILE = STATE_DIR / "enrollments.json"
ENROLLMENT_TOKEN_FILE = STATE_DIR / "enrollment_token.txt"
ENROLLMENT_OTP_FILE = STATE_DIR / "enrollment_otp.txt"
FLASK_SECRET_KEY_FILE = STATE_DIR / "flask_secret_key.txt"
CONFIG_FILE = WORKSHOP_DIR / "workshop.json"

# Human-typeable OTP alphabet: uppercase letters + digits, minus the
# ambiguous glyphs (0/O, 1/I/L) so a code read off a screen is easy to type.
OTP_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
OTP_LENGTH = 6

_manifest_lock = threading.Lock()
_leaderboard_lock = threading.Lock()
_enrollments_lock = threading.Lock()
_enrollment_token_lock = threading.Lock()
_enrollment_otp_lock = threading.Lock()
_flask_secret_lock = threading.Lock()


def _get_or_create_secret(path, lock, env_var, generator=lambda: secrets.token_hex(32)) -> str:
    """Return a secret that is stable across gunicorn workers and restarts.

    Prefers the env var override; otherwise reads a persisted value, creating
    it once (atomically) on first access so racing workers agree on one value.
    """
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return env_val

    with lock:
        if path.exists():
            existing = path.read_text().strip()
            if existing:
                return existing
        value = generator()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "x") as fh:
                fh.write(value)
            return value
        except FileExistsError:
            return path.read_text().strip()

CHALLENGES = ["ssrf-petting-zoo", "tag-to-dynamic-group", "vault-hopper"]

CHALLENGE_META = {
    "ssrf-petting-zoo": {
        "title": "Instance Principal Takeover via SSRF",
        "difficulty": "Easy",
        "cover_name": "A(sk)nimal",
    },
    "tag-to-dynamic-group": {
        "title": "Tag Manipulation → Dynamic Group Privesc",
        "difficulty": "Moderate",
        "cover_name": "Zoo Animal Registry",
    },
    "vault-hopper": {
        "title": "Cross-Compartment Policy Union via pOliCI",
        "difficulty": "Moderate-Hard",
        "cover_name": "The Vault Hopper",
    },
}

# Hints: progressive hints with point deductions.
# Each hint costs hint_penalty_percent of total score for that challenge.
# Revealing the full solution costs solution_penalty_percent.
HINT_PENALTY_PERCENT = 15
SOLUTION_PENALTY_PERCENT = 50

CHALLENGE_HINTS = {
    "ssrf-petting-zoo": [
        "One of the animals doesn't use Wikipedia. Look at what it accepts.",
        "OCI instances have identity material at a well-known link-local IP. Check 169.254.169.254.",
        "You need three PEM files from the IMDS identity endpoint. The intermediate cert is required for the federation token exchange.",
    ],
    "tag-to-dynamic-group": [
        "The app has more endpoints than the UI shows. Try common debug paths like /api/debug/.",
        "Check what tags the instance has and what permissions those tags grant via dynamic groups.",
        "The instance can update its own tags. Changing the tag value changes which dynamic group it belongs to.",
    ],
    "vault-hopper": [
        "Don't just inspect policies in the secrets compartment. Check ALL compartments in the hierarchy, including the parent.",
        "OCI policies are purely additive. A broader policy at a parent compartment level overrides conditions in child policies. Look for a policy without a WHERE clause.",
        "Use pOliCI (local mode) to compute effective permissions. The union of all policies shows KEY_DECRYPT is available on ALL keys, not just the ops key.",
    ],
}


def load_workshop_config() -> dict:
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text())
    return {}


def save_workshop_config(config: dict):
    CONFIG_FILE.write_text(json.dumps(config, indent=2) + "\n")


def load_manifest() -> dict:
    with _manifest_lock:
        if MANIFEST_FILE.exists():
            return json.loads(MANIFEST_FILE.read_text())
        return {}


def save_manifest(manifest: dict):
    with _manifest_lock:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        MANIFEST_FILE.write_text(json.dumps(manifest, indent=2) + "\n")


def update_manifest_entry(
    participant: str, challenge: str, status: str, outputs: dict, deployed_at: float | None = None
):
    """Atomically read-modify-write a single manifest entry.

    deployed_at is stamped when status == "deployed" so the expiry sweeper
    (workshop/deployer.py) knows when to auto-destroy; it's omitted for every
    other status so a redeploy starts the clock over.
    """
    with _manifest_lock:
        if MANIFEST_FILE.exists():
            manifest = json.loads(MANIFEST_FILE.read_text())
        else:
            manifest = {}
        if participant not in manifest:
            manifest[participant] = {}
        entry = {
            "status": status,
            "outputs": outputs,
        }
        if deployed_at is not None:
            entry["deployed_at"] = deployed_at
        manifest[participant][challenge] = entry
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        MANIFEST_FILE.write_text(json.dumps(manifest, indent=2) + "\n")


# README sections that are about standing up / running the infrastructure
# rather than playing the challenge (deployment commands, local dev, directory
# listings) — stripped from the copy participants see.
README_SKIP_SECTIONS = {"deployment", "running locally (no oci)", "files"}


def _strip_readme_sections(content: str, skip_titles: set[str]) -> str:
    """Drop H2 (`## `) sections (and everything under them) whose title is in skip_titles."""
    kept = []
    skipping = False
    for line in content.split("\n"):
        if line.startswith("## "):
            skipping = line[3:].strip().lower() in skip_titles
        if not skipping:
            kept.append(line)
    return "\n".join(kept).strip() + "\n"


def get_challenge_readme(challenge: str) -> str:
    readme_path = CHALLENGES_DIR / challenge / "README.md"
    if not readme_path.exists():
        return ""
    return _strip_readme_sections(readme_path.read_text(), README_SKIP_SECTIONS)


# Terraform outputs worth surfacing to a participant right away (how to
# connect, what to invoke). Everything else for a challenge (compartment/key/
# bucket OCIDs, dynamic group names, raw IAM policy statements, server-local
# file paths, ...) is exploration surface the challenge wants them to find
# themselves — kept out of the way behind "Show Full Outputs".
RELEVANT_OUTPUT_KEYS = {
    "ssrf-petting-zoo": {
        "bastion_public_ip", "app_private_ip",
        "ssh_to_bastion", "ssh_tunnel_to_app", "app_url_via_tunnel",
    },
    "tag-to-dynamic-group": {
        "bastion_public_ip", "app_private_ip",
        "ssh_to_bastion", "ssh_tunnel_to_app", "app_url_via_tunnel",
    },
    "vault-hopper": {
        "attacker_username", "attacker_user_ocid", "attacker_oci_cli_usage",
        "function_ocid", "function_invoke_endpoint",
    },
}


def split_outputs(challenge: str, outputs: dict) -> tuple[dict, dict]:
    """Split a challenge's terraform outputs into (relevant, extra).

    Falls back to showing everything as "relevant" for challenges with no
    curated key list, so newly added challenges aren't silently hidden.
    """
    keys = RELEVANT_OUTPUT_KEYS.get(challenge)
    if not keys:
        return outputs, {}
    relevant = {k: v for k, v in outputs.items() if k in keys}
    extra = {k: v for k, v in outputs.items() if k not in keys}
    return relevant, extra


def get_challenge_solution(challenge: str) -> str:
    solution_path = CHALLENGES_DIR / challenge / "SOLUTION.md"
    if solution_path.exists():
        return solution_path.read_text()
    return ""


def _extract_flags_from_solutions() -> dict[str, str]:
    """Extract FLAG{...} strings from SOLUTION.md files."""
    import re
    flags = {}
    for ch in CHALLENGES:
        solution_path = CHALLENGES_DIR / ch / "SOLUTION.md"
        if solution_path.exists():
            content = solution_path.read_text()
            match = re.search(r"(FLAG\{[^}]+\})", content)
            if match:
                flags[ch] = match.group(1)
    return flags


def load_flags() -> dict[str, str]:
    """Load expected flags. Prefers workshop.json overrides, falls back to SOLUTION.md extraction."""
    config = load_workshop_config()
    configured = config.get("flags", {})
    extracted = _extract_flags_from_solutions()
    # Merge: configured flags take precedence over extracted
    merged = {**extracted, **{k: v for k, v in configured.items() if v}}
    return merged


def check_flag(challenge: str, submitted: str) -> bool:
    """Check if a submitted flag is correct for the given challenge."""
    flags = load_flags()
    expected = flags.get(challenge, "")
    if not expected:
        return False
    return submitted.strip() == expected.strip()


# ---------------------------------------------------------------------------
# Leaderboard & attempt tracking
# ---------------------------------------------------------------------------

def _load_json_locked(path: Path) -> dict | list:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_json_locked(path: Path, data):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def load_leaderboard() -> dict:
    """Load leaderboard: {participant: {challenge: solve_timestamp}}"""
    with _leaderboard_lock:
        return _load_json_locked(LEADERBOARD_FILE) or {}


def record_solve(participant: str, name: str, challenge: str) -> bool:
    """Record a correct flag submission. Returns True if this is a new solve."""
    with _leaderboard_lock:
        board = _load_json_locked(LEADERBOARD_FILE) or {}
        if participant not in board:
            board[participant] = {"name": name, "solves": {}}
        if challenge in board[participant].get("solves", {}):
            return False
        board[participant].setdefault("solves", {})[challenge] = time.time()
        board[participant]["name"] = name
        _save_json_locked(LEADERBOARD_FILE, board)
        return True


def reset_leaderboard():
    """Clear all leaderboard data."""
    with _leaderboard_lock:
        _save_json_locked(LEADERBOARD_FILE, {})


def record_attempt(participant: str, name: str, challenge: str, submitted: str, correct: bool):
    """Log a flag submission attempt."""
    with _leaderboard_lock:
        attempts = _load_json_locked(ATTEMPTS_FILE)
        if not isinstance(attempts, list):
            attempts = []
        attempts.append({
            "participant": participant,
            "name": name,
            "challenge": challenge,
            "submitted": submitted,
            "correct": correct,
            "ts": time.time(),
        })
        _save_json_locked(ATTEMPTS_FILE, attempts)


def load_attempts() -> list[dict]:
    """Load all flag submission attempts."""
    with _leaderboard_lock:
        data = _load_json_locked(ATTEMPTS_FILE)
        return data if isinstance(data, list) else []


def reset_attempts():
    """Clear all attempt logs."""
    with _leaderboard_lock:
        _save_json_locked(ATTEMPTS_FILE, [])


# ---------------------------------------------------------------------------
# Hints & solution tracking
# ---------------------------------------------------------------------------

HINTS_FILE = STATE_DIR / "hints.json"
_hints_lock = threading.Lock()


def load_hints_used() -> dict:
    """Load hints state: {participant: {challenge: {"hints_revealed": int, "solution_revealed": bool}}}"""
    with _hints_lock:
        return _load_json_locked(HINTS_FILE) or {}


def reveal_hint(participant: str, challenge: str) -> dict:
    """Reveal the next hint for a participant/challenge. Returns {"hint": text, "index": n, "penalty": pct} or {"error": ...}."""
    hints = CHALLENGE_HINTS.get(challenge, [])
    if not hints:
        return {"error": "No hints available for this challenge"}

    with _hints_lock:
        state = _load_json_locked(HINTS_FILE) or {}
        entry = state.setdefault(participant, {}).setdefault(challenge, {"hints_revealed": 0, "solution_revealed": False})
        current = entry["hints_revealed"]

        if current >= len(hints):
            return {"error": "All hints already revealed", "hints_revealed": current}

        entry["hints_revealed"] = current + 1
        _save_json_locked(HINTS_FILE, state)

    return {
        "hint": hints[current],
        "index": current + 1,
        "total": len(hints),
        "penalty": HINT_PENALTY_PERCENT,
    }


def reveal_solution(participant: str, challenge: str) -> dict:
    """Mark solution as revealed for a participant/challenge."""
    with _hints_lock:
        state = _load_json_locked(HINTS_FILE) or {}
        entry = state.setdefault(participant, {}).setdefault(challenge, {"hints_revealed": 0, "solution_revealed": False})

        if entry["solution_revealed"]:
            return {"already_revealed": True}

        entry["solution_revealed"] = True
        _save_json_locked(HINTS_FILE, state)

    return {"penalty": SOLUTION_PENALTY_PERCENT}


def get_participant_hints(participant: str, challenge: str) -> dict:
    """Get current hint state for a participant/challenge."""
    with _hints_lock:
        state = _load_json_locked(HINTS_FILE) or {}
    entry = state.get(participant, {}).get(challenge, {"hints_revealed": 0, "solution_revealed": False})
    hints = CHALLENGE_HINTS.get(challenge, [])
    return {
        "hints_revealed": entry["hints_revealed"],
        "total_hints": len(hints),
        "solution_revealed": entry["solution_revealed"],
        "revealed_hints": hints[:entry["hints_revealed"]],
    }


def get_score_multiplier(participant: str, challenge: str) -> float:
    """Calculate score multiplier (1.0 = full points, reduced by hints/solution)."""
    with _hints_lock:
        state = _load_json_locked(HINTS_FILE) or {}
    entry = state.get(participant, {}).get(challenge, {"hints_revealed": 0, "solution_revealed": False})

    if entry["solution_revealed"]:
        return 1.0 - (SOLUTION_PENALTY_PERCENT / 100.0)

    penalty = entry["hints_revealed"] * HINT_PENALTY_PERCENT
    return max(0.0, 1.0 - (penalty / 100.0))


def reset_hints():
    """Clear all hint/solution data."""
    with _hints_lock:
        _save_json_locked(HINTS_FILE, {})


# ---------------------------------------------------------------------------
# Enrollment tracking (QR code auth)
# ---------------------------------------------------------------------------


def get_enrollment_token() -> str:
    """Return the shared enrollment token.

    Must be stable across gunicorn workers and process restarts, otherwise the
    token embedded in the QR (served by one worker) won't match the token the
    /enroll request is validated against (possibly a different worker) and every
    enrollment fails with "Invalid enrollment token".
    """
    return _get_or_create_secret(ENROLLMENT_TOKEN_FILE, _enrollment_token_lock, "WORKSHOP_ENROLLMENT_TOKEN")


def _generate_otp() -> str:
    return "".join(secrets.choice(OTP_ALPHABET) for _ in range(OTP_LENGTH))


def get_enrollment_otp() -> str:
    """Return the shared, human-typeable enrollment OTP shown on the /join page.

    A short code participants read off the QR landing page and type into
    /enroll. Like the enrollment token it must be identical across gunicorn
    workers, so it is persisted once and shared. Override with the
    WORKSHOP_ENROLLMENT_OTP env var to pin a specific code.
    """
    return _get_or_create_secret(ENROLLMENT_OTP_FILE, _enrollment_otp_lock, "WORKSHOP_ENROLLMENT_OTP", _generate_otp)


def get_flask_secret_key() -> str:
    """Return the Flask session-signing key.

    Must be identical across gunicorn workers, otherwise a session cookie signed
    by one worker is rejected by another and users get silently logged out
    (bounced back to enroll/login) as requests round-robin between workers.
    """
    return _get_or_create_secret(FLASK_SECRET_KEY_FILE, _flask_secret_lock, "FLASK_SECRET_KEY")


def load_enrollments() -> dict:
    """Load enrollments: {handle: {enrolled_at: timestamp}}"""
    with _enrollments_lock:
        return _load_json_locked(ENROLLMENTS_FILE) or {}


def save_enrollment(handle: str):
    """Register a new participant handle."""
    with _enrollments_lock:
        enrollments = _load_json_locked(ENROLLMENTS_FILE) or {}
        enrollments[handle] = {"enrolled_at": time.time()}
        _save_json_locked(ENROLLMENTS_FILE, enrollments)


def get_enrollment_count() -> int:
    """Return number of enrolled participants."""
    with _enrollments_lock:
        enrollments = _load_json_locked(ENROLLMENTS_FILE) or {}
        return len(enrollments)


def is_handle_taken(handle: str) -> bool:
    """Check if a handle is already registered."""
    with _enrollments_lock:
        enrollments = _load_json_locked(ENROLLMENTS_FILE) or {}
        return handle in enrollments
