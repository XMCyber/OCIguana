#!/usr/bin/env python3
"""Workshop web server with OTP enrollment and on-demand provisioning."""

import fcntl
import functools
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import termios
import threading
import time
from datetime import datetime

from flask import Flask, redirect, request, session, url_for, jsonify, render_template_string
from flask_sock import Sock

LOCAL_MODE = os.environ.get("OCIGUANA_LOCAL", "").strip() in ("1", "true", "yes")

from .config import (
    load_workshop_config, CHALLENGES, CHALLENGE_META, STATE_DIR, KEYS_DIR,
    load_manifest, get_challenge_readme, get_challenge_solution, check_flag, load_flags,
    split_outputs,
    record_solve, record_attempt, load_leaderboard, load_attempts,
    reset_leaderboard, reset_attempts,
    CHALLENGE_HINTS, HINT_PENALTY_PERCENT, SOLUTION_PENALTY_PERCENT,
    reveal_hint, reveal_solution, get_participant_hints, get_score_multiplier,
    reset_hints,
    load_enrollments, save_enrollment, get_enrollment_count, is_handle_taken,
    get_enrollment_token, get_enrollment_otp, get_flask_secret_key,
)
from .deployer import (
    deploy_async, destroy_async, get_deploy_status, get_deploy_outputs, get_deploy_logs,
    _get_ociguana_config, start_expiry_sweeper, _CHALLENGE_TIMEOUT_SECONDS,
)

app = Flask(__name__)
app.secret_key = get_flask_secret_key()
sock = Sock(app)

ENROLLMENT_TOKEN = get_enrollment_token()
ENROLLMENT_OTP = get_enrollment_otp()
ADMIN_PASSPHRASE = os.environ.get("WORKSHOP_ADMIN_PASSPHRASE", "")
MAX_PARTICIPANTS = int(os.environ.get("WORKSHOP_MAX_PARTICIPANTS", "20"))

start_expiry_sweeper()


@app.before_request
def _inject_local_user():
    """In local mode, inject a default participant into the session on every request."""
    if LOCAL_MODE and "participant_id" not in session:
        session["participant_id"] = "local"
        session["handle"] = "Local Dev"
        session["is_admin"] = True


@app.template_filter("format_time")
def _format_time(ts):
    """Convert a unix timestamp to a human-readable string."""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S")
    except (TypeError, ValueError, OSError):
        return "—"


def login_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if not LOCAL_MODE and "participant_id" not in session:
            return redirect(url_for("index"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if not LOCAL_MODE and not session.get("is_admin"):
            return "Access denied", 403
        return f(*args, **kwargs)
    return decorated


def _get_participant() -> str:
    if LOCAL_MODE:
        return "local"
    return session.get("participant_id", "")


@app.route("/health")
def health():
    return "ok", 200


# --- Browser-based attacker shell ------------------------------------------
#
# The dashboard embeds an xterm.js terminal that opens a WebSocket to
# /api/shell/<challenge>. The server forks a PTY running `ssh` into the
# participant's per-challenge bastion and execs `attacker-shell`, which drops
# the user into the attacker container (podman) running on the bastion. Bytes
# are bridged raw between the PTY and the WebSocket; the client sends JSON
# control frames for keystrokes ({"t":"i","d":...}) and resize
# ({"t":"r","c":cols,"r":rows}).

SHELL_SSH_OPTS = [
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=30",
    "-o", "ServerAliveCountMax=3",
    "-o", "LogLevel=ERROR",
]


def _shell_key_path(challenge: str):
    """Return the published SSH private key for a challenge, or None."""
    keys_dir = KEYS_DIR / challenge
    if not keys_dir.is_dir():
        return None
    preferred = keys_dir / "ociguana-bastion.pem"
    if preferred.is_file():
        return str(preferred)
    # Some challenges publish multiple keys (e.g. ai-agent-privesc also publishes
    # an attacker IAM key). Prefer the bastion key by name so we don't SSH with
    # the wrong one; only then fall back to whatever *.pem is present.
    bastion_pems = sorted(keys_dir.glob("*bastion*.pem"))
    if bastion_pems:
        return str(bastion_pems[0])
    pems = sorted(keys_dir.glob("*.pem"))
    return str(pems[0]) if pems else None


def _set_winsize(fd: int, rows: int, cols: int):
    winsize = struct.pack("HHHH", max(rows, 1), max(cols, 1), 0, 0)
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)
    except OSError:
        pass


def _run_pty_bridge(ws, ssh_cmd):
    """Bridge a WebSocket to a PTY running ssh into the bastion."""
    pid, fd = pty.fork()
    if pid == 0:
        # Child: become the ssh client attached to the PTY.
        try:
            os.execvp(ssh_cmd[0], ssh_cmd)
        finally:
            os._exit(1)

    stop = threading.Event()

    def pty_to_ws():
        try:
            while not stop.is_set():
                r, _, _ = select.select([fd], [], [], 0.2)
                if fd not in r:
                    continue
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                ws.send(data)
        except Exception:
            pass
        finally:
            stop.set()
            try:
                ws.close()
            except Exception:
                pass

    reader = threading.Thread(target=pty_to_ws, daemon=True)
    reader.start()

    try:
        while not stop.is_set():
            msg = ws.receive()
            if msg is None:
                break
            if isinstance(msg, (bytes, bytearray)):
                os.write(fd, msg)
                continue
            try:
                obj = json.loads(msg)
            except (ValueError, TypeError):
                os.write(fd, msg.encode("utf-8", "replace"))
                continue
            if obj.get("t") == "i":
                os.write(fd, obj.get("d", "").encode("utf-8", "replace"))
            elif obj.get("t") == "r":
                _set_winsize(fd, int(obj.get("r", 24)), int(obj.get("c", 80)))
    except Exception:
        pass
    finally:
        stop.set()
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except OSError:
            pass


@sock.route("/api/shell/<challenge>")
def shell_socket(ws, challenge):
    if not LOCAL_MODE and "participant_id" not in session:
        ws.close()
        return
    if challenge not in CHALLENGES:
        ws.close()
        return
    participant = _get_participant()
    if get_deploy_status(participant, challenge) != "deployed":
        ws.send(b"\r\n\x1b[31mChallenge is not deployed. Deploy it first.\x1b[0m\r\n")
        ws.close()
        return
    outputs = get_deploy_outputs(participant, challenge)
    bastion_ip = outputs.get("bastion_public_ip")
    if not bastion_ip:
        ws.send(b"\r\n\x1b[31mNo bastion address for this challenge.\x1b[0m\r\n")
        ws.close()
        return
    key_path = _shell_key_path(challenge)
    if not key_path:
        ws.send(b"\r\n\x1b[31mSSH key not available for this challenge.\x1b[0m\r\n")
        ws.close()
        return

    if not shutil.which("ssh"):
        # Without this the PTY child execvp("ssh") fails silently and the socket
        # just closes ("disconnected") with no hint why.
        ws.send(b"\r\n\x1b[31mssh client not installed on the server (install openssh-clients).\x1b[0m\r\n")
        ws.close()
        return

    ws.send(b"\x1b[36mConnecting to attacker machine...\x1b[0m\r\n")
    ssh_cmd = ["ssh", "-tt", "-i", key_path, *SHELL_SSH_OPTS,
               f"opc@{bastion_ip}", "attacker-shell"]
    _run_pty_bridge(ws, ssh_cmd)


@app.route("/")
def index():
    if session.get("participant_id"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("enroll"))


@app.route("/join")
def join():
    """Optional token-gated landing page that reveals the enrollment code.

    Reachable via /join?token=<ENROLLMENT_TOKEN>. The facilitator normally just
    shares the enrollment code shown on /admin/qr, but this page still works for
    anyone handed the token link and displays the code they then type at /enroll.
    """
    if session.get("participant_id"):
        return redirect(url_for("dashboard"))

    token = request.args.get("token", "")
    if token != ENROLLMENT_TOKEN:
        return render_template_string(JOIN_HTML, error="Invalid or missing enrollment link. Ask the facilitator for the enrollment code.", otp=None, slots_remaining=0)

    slots_remaining = MAX_PARTICIPANTS - get_enrollment_count()
    return render_template_string(JOIN_HTML, error=None, otp=ENROLLMENT_OTP, slots_remaining=slots_remaining)


@app.route("/enroll", methods=["GET"])
def enroll():
    if session.get("participant_id"):
        return redirect(url_for("dashboard"))

    slots_remaining = MAX_PARTICIPANTS - get_enrollment_count()
    if slots_remaining <= 0:
        return render_template_string(ENROLL_HTML, error="Workshop is full. All slots have been claimed.", otp="", slots_remaining=0, show_form=False)

    # OTP may be prefilled via ?otp= (e.g. a link), but is normally typed in.
    return render_template_string(ENROLL_HTML, error=None, otp=request.args.get("otp", ""), slots_remaining=slots_remaining, show_form=True)


@app.route("/enroll", methods=["POST"])
def enroll_submit():
    otp = request.form.get("otp", "").strip().upper()
    handle = request.form.get("handle", "").strip().lower()

    if otp != ENROLLMENT_OTP.upper():
        slots_remaining = MAX_PARTICIPANTS - get_enrollment_count()
        return render_template_string(ENROLL_HTML, error="Incorrect enrollment code. Check the code shown on the join page.", otp="", slots_remaining=slots_remaining, show_form=True)

    if not re.match(r'^[a-z0-9][a-z0-9-]{1,18}[a-z0-9]$', handle):
        slots_remaining = MAX_PARTICIPANTS - get_enrollment_count()
        return render_template_string(ENROLL_HTML, error="Handle must be 3-20 characters, alphanumeric and hyphens only, cannot start/end with a hyphen.", otp=otp, slots_remaining=slots_remaining, show_form=True)

    if is_handle_taken(handle):
        slots_remaining = MAX_PARTICIPANTS - get_enrollment_count()
        return render_template_string(ENROLL_HTML, error=f"Handle '{handle}' is already taken. Choose another.", otp=otp, slots_remaining=slots_remaining, show_form=True)

    if get_enrollment_count() >= MAX_PARTICIPANTS:
        return render_template_string(ENROLL_HTML, error="Workshop is full. All slots have been claimed.", otp="", slots_remaining=0, show_form=False)

    save_enrollment(handle)
    session["participant_id"] = handle
    session["handle"] = handle
    return redirect(url_for("dashboard"))


@app.route("/logout")
def logout():
    if LOCAL_MODE:
        return redirect(url_for("dashboard"))
    session.clear()
    return redirect(url_for("index"))


@app.route("/admin/login", methods=["GET"])
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin"))
    return render_template_string(ADMIN_LOGIN_HTML, error=None)


@app.route("/admin/login", methods=["POST"])
def admin_login_submit():
    passphrase = request.form.get("passphrase", "")
    if passphrase == ADMIN_PASSPHRASE and ADMIN_PASSPHRASE:
        session["is_admin"] = True
        if "participant_id" not in session:
            session["participant_id"] = "admin"
            session["handle"] = "Admin"
        return redirect(url_for("admin"))
    return render_template_string(ADMIN_LOGIN_HTML, error="Incorrect passphrase.")


@app.route("/admin/qr")
@login_required
@admin_required
def admin_qr():
    enroll_url = f"{request.scheme}://{request.host}/enroll"
    enrolled = get_enrollment_count()
    return render_template_string(
        ADMIN_QR_HTML,
        enrollment_url=enroll_url,
        otp=ENROLLMENT_OTP,
        enrolled=enrolled,
        max_participants=MAX_PARTICIPANTS,
    )


@app.route("/dashboard")
@login_required
def dashboard():
    participant = _get_participant()
    manifest = load_manifest()
    participant_data = manifest.get(participant, {})

    ociguana_config = _get_ociguana_config()
    account_tier = ociguana_config.get("account_tier", "paid")
    config = load_workshop_config()

    challenge_info = []
    for ch in CHALLENGES:
        entry = participant_data.get(ch, {})
        status = entry.get("status", "not_deployed")
        outputs = entry.get("outputs", {})
        meta = CHALLENGE_META.get(ch, {})
        requires_trial = meta.get("requires_trial", False)
        deployed_at = entry.get("deployed_at")
        expires_at = (
            deployed_at + _CHALLENGE_TIMEOUT_SECONDS
            if status == "deployed" and deployed_at and _CHALLENGE_TIMEOUT_SECONDS > 0
            else None
        )
        outputs_relevant, outputs_extra = split_outputs(ch, outputs)
        challenge_info.append({
            "name": ch,
            "title": meta.get("title", ch),
            "difficulty": meta.get("difficulty", ""),
            "cover_name": meta.get("cover_name", ch),
            "status": status,
            "outputs": outputs,
            "outputs_relevant": outputs_relevant,
            "outputs_extra": outputs_extra,
            "locked": requires_trial and account_tier == "always-free",
            "expires_at": expires_at,
        })

    flags_config = load_flags()
    submissions = session.get("flag_submissions", {})
    is_admin = session.get("is_admin", False)

    return render_template_string(
        DASHBOARD_HTML,
        handle=session.get("handle", participant),
        participant=participant,
        challenges=challenge_info,
        has_flags=bool(flags_config),
        submissions=submissions,
        is_admin=is_admin,
        local_mode=LOCAL_MODE,
        hint_penalty=HINT_PENALTY_PERCENT,
        solution_penalty=SOLUTION_PENALTY_PERCENT,
    )


@app.route("/api/deploy/<challenge>", methods=["POST"])
@login_required
def api_deploy(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    current_status = get_deploy_status(participant, challenge)

    if current_status in ("queued", "deploying", "deployed"):
        return jsonify({"error": f"Challenge is already {current_status}"}), 409

    deploy_async(participant, challenge)
    return jsonify({"status": "deploying", "message": "Deployment started"})


@app.route("/api/destroy/<challenge>", methods=["POST"])
@login_required
def api_destroy(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    destroy_async(participant, challenge)
    return jsonify({"status": "destroying", "message": "Destroy started"})


@app.route("/api/status")
@login_required
def api_status():
    participant = _get_participant()
    manifest = load_manifest()
    participant_data = manifest.get(participant, {})

    result = {}
    for ch in CHALLENGES:
        entry = participant_data.get(ch, {})
        status = entry.get("status", "not_deployed")
        item = {
            "status": status,
            "outputs": entry.get("outputs", {}),
        }
        deployed_at = entry.get("deployed_at")
        if status == "deployed" and deployed_at and _CHALLENGE_TIMEOUT_SECONDS > 0:
            item["expires_at"] = deployed_at + _CHALLENGE_TIMEOUT_SECONDS
        result[ch] = item
    return jsonify(result)


@app.route("/api/logs/<challenge>")
@login_required
def api_logs(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    since = request.args.get("since", 0, type=int)
    logs = get_deploy_logs(participant, challenge, since=since)
    return jsonify({"logs": logs, "next_offset": since + len(logs)})


@app.route("/api/readme/<challenge>")
@login_required
def api_readme(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400
    content = get_challenge_readme(challenge)
    return jsonify({"content": content})


@app.route("/api/flag/<challenge>", methods=["POST"])
@login_required
def api_flag(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    data = request.get_json()
    flag = data.get("flag", "") if data else ""

    if not flag:
        return jsonify({"error": "No flag provided"}), 400

    participant = _get_participant()
    handle = session.get("handle", participant)
    correct = check_flag(challenge, flag)

    record_attempt(participant, handle, challenge, flag, correct)

    if correct:
        submissions = session.get("flag_submissions", {})
        submissions[challenge] = True
        session["flag_submissions"] = submissions
        record_solve(participant, handle, challenge)

    return jsonify({"correct": correct})


@app.route("/api/ssh-key/<challenge>")
@login_required
def api_ssh_key(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    outputs = get_deploy_outputs(participant, challenge)

    key_file = outputs.get("ssh_private_key_file", "")
    if not key_file or not os.path.exists(key_file):
        return jsonify({"error": "SSH key not available"}), 404

    from flask import send_file
    return send_file(
        key_file,
        as_attachment=True,
        download_name=f"ociguana-{challenge}-{participant}.pem",
        mimetype="application/x-pem-file",
    )


@app.route("/api/attacker-key/<challenge>")
@login_required
def api_attacker_key(challenge):
    """Serverless (bastion-less) challenges, e.g. vault-hopper, hand the
    participant an OCI CLI API key + config instead of an SSH key."""
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    outputs = get_deploy_outputs(participant, challenge)

    key_file = outputs.get("attacker_private_key_file", "")
    if not key_file or not os.path.exists(key_file):
        return jsonify({"error": "Attacker key not available"}), 404

    from flask import send_file
    return send_file(
        key_file,
        as_attachment=True,
        download_name=f"ociguana-{challenge}-{participant}-key.pem",
        mimetype="application/x-pem-file",
    )


@app.route("/api/attacker-config/<challenge>")
@login_required
def api_attacker_config(challenge):
    """Serves the attacker's OCI CLI config file, rewriting its key_file
    line (an absolute path on the server) to point at wherever the
    participant is keeping the downloaded key locally."""
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    outputs = get_deploy_outputs(participant, challenge)

    config_file = outputs.get("attacker_oci_config_file", "")
    if not config_file or not os.path.exists(config_file):
        return jsonify({"error": "Attacker config not available"}), 404

    key_name = f"ociguana-{challenge}-{participant}-key.pem"
    key_dir = request.args.get("dir", "").strip()
    if key_dir:
        sep = "" if key_dir.endswith("/") else "/"
        key_path = f"{key_dir}{sep}{key_name}"
    else:
        key_path = key_name

    content = open(config_file).read()
    content = re.sub(r"(?m)^key_file=.*$", f"key_file={key_path}", content)

    from flask import Response
    return Response(
        content,
        mimetype="text/plain",
        headers={
            "Content-Disposition": f'attachment; filename="ociguana-{challenge}-{participant}-config"'
        },
    )


@app.route("/api/hints/<challenge>")
@login_required
def api_hints(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    state = get_participant_hints(participant, challenge)
    state["hint_penalty"] = HINT_PENALTY_PERCENT
    state["solution_penalty"] = SOLUTION_PENALTY_PERCENT
    state["score_multiplier"] = get_score_multiplier(participant, challenge)
    return jsonify(state)


@app.route("/api/hints/<challenge>/reveal", methods=["POST"])
@login_required
def api_reveal_hint(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    result = reveal_hint(participant, challenge)
    if "error" in result:
        return jsonify(result), 400
    result["score_multiplier"] = get_score_multiplier(participant, challenge)
    return jsonify(result)


@app.route("/api/solution/<challenge>/reveal", methods=["POST"])
@login_required
def api_reveal_solution(challenge):
    if challenge not in CHALLENGES:
        return jsonify({"error": "Unknown challenge"}), 400

    participant = _get_participant()
    result = reveal_solution(participant, challenge)
    content = get_challenge_solution(challenge)
    result["content"] = content
    result["score_multiplier"] = get_score_multiplier(participant, challenge)
    return jsonify(result)


@app.route("/leaderboard")
@login_required
def leaderboard():
    board = load_leaderboard()

    participant_scores = {}
    for participant, data in board.items():
        solves = data.get("solves", {})
        total_score = 0.0
        for ch in solves:
            multiplier = get_score_multiplier(participant, ch)
            total_score += multiplier
        participant_scores[participant] = total_score

    rankings = sorted(
        board.items(),
        key=lambda item: (
            -participant_scores.get(item[0], 0),
            max(item[1].get("solves", {}).values()) if item[1].get("solves") else float("inf"),
        ),
    )
    chart_data = {}
    for participant, data in board.items():
        solves = data.get("solves", {})
        if solves:
            events = sorted(solves.values())
            chart_data[data.get("name", participant)] = [
                {"t": ts * 1000, "y": i + 1} for i, ts in enumerate(events)
            ]
        else:
            chart_data[data.get("name", participant)] = []

    return render_template_string(
        LEADERBOARD_HTML,
        board=board,
        rankings=rankings,
        challenges=CHALLENGES,
        meta=CHALLENGE_META,
        chart_data_json=json.dumps(chart_data),
        total_challenges=len(CHALLENGES),
        participant_scores=participant_scores,
    )


@app.route("/admin")
@login_required
@admin_required
def admin():
    manifest = load_manifest()
    return render_template_string(ADMIN_HTML, manifest=manifest, challenges=CHALLENGES)


@app.route("/admin/attempts")
@login_required
@admin_required
def admin_attempts():
    attempts = load_attempts()
    board = load_leaderboard()
    return render_template_string(ADMIN_ATTEMPTS_HTML, attempts=attempts, board=board, challenges=CHALLENGES, meta=CHALLENGE_META)


@app.route("/admin/reset-leaderboard", methods=["POST"])
@login_required
@admin_required
def admin_reset_leaderboard():
    reset_leaderboard()
    reset_attempts()
    reset_hints()
    return jsonify({"status": "ok", "message": "Leaderboard, attempts, and hints cleared"})


# ---------------------------------------------------------------------------
# HTML Templates
# ---------------------------------------------------------------------------

JOIN_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop - Join</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #c9d1d9; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 24px; }
.join-container { text-align: center; max-width: 420px; width: 100%; padding: 48px 32px; background: #161b22; border: 1px solid #30363d; border-radius: 12px; }
.logo { font-size: 64px; margin-bottom: 16px; }
.title { color: #58a6ff; font-size: 26px; font-weight: 700; margin-bottom: 8px; }
.subtitle { color: #8b949e; font-size: 14px; margin-bottom: 28px; line-height: 1.5; }
.error { background: #67060c; color: #f85149; padding: 12px 16px; border-radius: 6px; font-size: 13px; }
.otp-label { color: #8b949e; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 10px; }
.otp-code { font-family: monospace; font-size: 44px; font-weight: 700; color: #56d364; letter-spacing: 8px; background: #0d1117; border: 1px solid #30363d; border-radius: 8px; padding: 20px 12px; margin-bottom: 24px; user-select: all; }
.btn { display: block; width: 100%; padding: 12px; background: #238636; color: #fff; border: none; border-radius: 6px; font-size: 15px; font-weight: 600; cursor: pointer; text-decoration: none; }
.btn:hover { background: #2ea043; }
.slots { color: #8b949e; font-size: 13px; margin-top: 16px; }
.slots strong { color: #56d364; }
.footer { margin-top: 28px; color: #484f58; font-size: 12px; }
</style>
</head>
<body>
<div class="join-container">
    <div class="logo">&#x1f98e;</div>
    <h1 class="title">OCIguana Workshop</h1>
    {% if otp %}
    <p class="subtitle">Enter this code on the enrollment page to join.</p>
    <div class="otp-label">Your enrollment code</div>
    <div class="otp-code">{{ otp }}</div>
    <a href="/enroll" class="btn">Continue to Enroll &rarr;</a>
    <div class="slots"><strong>{{ slots_remaining }}</strong> slots remaining</div>
    {% else %}
    <div class="error">{{ error }}</div>
    {% endif %}
    <div class="footer">DEF CON Workshop &mdash; Authorized participants only</div>
</div>
</body>
</html>"""


ENROLL_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop - Enroll</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #c9d1d9; min-height: 100vh; display: flex; align-items: center; justify-content: center; }
.enroll-container { text-align: center; max-width: 420px; width: 100%; padding: 48px 32px; background: #161b22; border: 1px solid #30363d; border-radius: 12px; }
.logo { font-size: 64px; margin-bottom: 16px; }
.title { color: #58a6ff; font-size: 28px; font-weight: 700; margin-bottom: 8px; }
.subtitle { color: #8b949e; font-size: 14px; margin-bottom: 32px; line-height: 1.5; }
.error { background: #67060c; color: #f85149; padding: 12px 16px; border-radius: 6px; margin-bottom: 24px; font-size: 13px; }
.form-group { margin-bottom: 16px; text-align: left; }
.form-group label { display: block; color: #c9d1d9; font-size: 13px; font-weight: 500; margin-bottom: 6px; }
.form-group input { width: 100%; padding: 10px 14px; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #f0f6fc; font-size: 15px; font-family: monospace; }
.form-group input:focus { outline: none; border-color: #58a6ff; }
.form-group .hint { color: #8b949e; font-size: 11px; margin-top: 4px; }
.btn-enroll { width: 100%; padding: 12px; background: #238636; color: #fff; border: none; border-radius: 6px; font-size: 15px; font-weight: 600; cursor: pointer; }
.btn-enroll:hover { background: #2ea043; }
.slots { color: #8b949e; font-size: 13px; margin-top: 16px; }
.slots strong { color: #56d364; }
.footer { margin-top: 32px; color: #484f58; font-size: 12px; }
</style>
</head>
<body>
<div class="enroll-container">
    <div class="logo">&#x1f98e;</div>
    <h1 class="title">OCIguana Workshop</h1>
    <p class="subtitle">OCI attack scenarios &mdash; vulnerable by design.<br>Enter the code from the join page and choose a handle.</p>
    {% if error %}
    <div class="error">{{ error }}</div>
    {% endif %}
    {% if show_form %}
    <form method="POST" action="/enroll">
        <div class="form-group">
            <label for="otp">Enrollment Code</label>
            <input type="text" id="otp" name="otp" placeholder="e.g. 7F3K9Q" value="{{ otp }}" autocomplete="off" autocapitalize="characters" autofocus required maxlength="6" style="text-transform: uppercase; letter-spacing: 3px;">
            <div class="hint">The 6-character code shown on the join page</div>
        </div>
        <div class="form-group">
            <label for="handle">Your Handle</label>
            <input type="text" id="handle" name="handle" placeholder="e.g. h4x0r-42" autocomplete="off" required minlength="3" maxlength="20" pattern="[a-zA-Z0-9][a-zA-Z0-9-]{1,18}[a-zA-Z0-9]">
            <div class="hint">3-20 characters, letters, numbers, and hyphens only</div>
        </div>
        <button type="submit" class="btn-enroll">Join Workshop</button>
        <div class="slots"><strong>{{ slots_remaining }}</strong> slots remaining</div>
    </form>
    {% endif %}
    <div class="footer">DEF CON Workshop &mdash; Authorized participants only</div>
</div>
</body>
</html>"""


ADMIN_LOGIN_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop - Admin Login</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #c9d1d9; min-height: 100vh; display: flex; align-items: center; justify-content: center; }
.login-container { text-align: center; max-width: 380px; width: 100%; padding: 48px 32px; background: #161b22; border: 1px solid #30363d; border-radius: 12px; }
.title { color: #f85149; font-size: 22px; font-weight: 700; margin-bottom: 24px; }
.error { background: #67060c; color: #f85149; padding: 12px 16px; border-radius: 6px; margin-bottom: 24px; font-size: 13px; }
.form-group { margin-bottom: 16px; }
.form-group input { width: 100%; padding: 10px 14px; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #f0f6fc; font-size: 15px; }
.form-group input:focus { outline: none; border-color: #f85149; }
.btn { width: 100%; padding: 12px; background: #da3633; color: #fff; border: none; border-radius: 6px; font-size: 15px; font-weight: 600; cursor: pointer; }
.btn:hover { background: #f85149; }
</style>
</head>
<body>
<div class="login-container">
    <h1 class="title">Admin Access</h1>
    {% if error %}
    <div class="error">{{ error }}</div>
    {% endif %}
    <form method="POST" action="/admin/login">
        <div class="form-group">
            <input type="password" name="passphrase" placeholder="Admin passphrase" autofocus required>
        </div>
        <button type="submit" class="btn">Authenticate</button>
    </form>
</div>
</body>
</html>"""


ADMIN_QR_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop - Enrollment</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #c9d1d9; min-height: 100vh; display: flex; align-items: center; justify-content: center; flex-direction: column; padding: 40px; }
.qr-container { text-align: center; max-width: 600px; width: 100%; }
.title { color: #58a6ff; font-size: 32px; font-weight: 700; margin-bottom: 8px; }
.subtitle { color: #8b949e; font-size: 16px; margin-bottom: 32px; }
.step-label { color: #8b949e; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 8px; }
.url-display { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 16px 20px; font-family: monospace; font-size: 16px; color: #79c0ff; word-break: break-all; margin-bottom: 28px; cursor: pointer; }
.url-display:hover { border-color: #58a6ff; }
.stats { color: #8b949e; font-size: 16px; }
.stats strong { color: #56d364; font-size: 24px; }
.otp-box { background: #0d1117; border: 1px solid #30363d; border-radius: 8px; padding: 20px; margin-bottom: 28px; }
.otp-box .code { display: block; color: #56d364; font-family: monospace; font-size: 44px; font-weight: 700; letter-spacing: 8px; margin-top: 4px; user-select: all; }
nav { margin-top: 32px; }
nav a { color: #58a6ff; margin: 0 12px; text-decoration: none; }
</style>
</head>
<body>
<div class="qr-container">
    <h1 class="title">&#x1f98e; Join the Workshop</h1>
    <p class="subtitle">Share the link and code below with participants</p>
    <div class="step-label">1. Go to</div>
    <div class="url-display" onclick="navigator.clipboard.writeText('{{ enrollment_url }}')">{{ enrollment_url }}</div>
    <div class="step-label">2. Enter enrollment code</div>
    <div class="otp-box"><span class="code">{{ otp }}</span></div>
    <div class="stats">
        <strong>{{ enrolled }}</strong> / {{ max_participants }} enrolled
    </div>
    <nav>
        <a href="/admin">Admin Panel</a>
        <a href="/dashboard">Dashboard</a>
    </nav>
</div>
</body>
</html>"""


DASHBOARD_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/css/xterm.min.css">
<script src="https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/lib/xterm.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/@xterm/addon-fit@0.10.0/lib/addon-fit.min.js"></script>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #c9d1d9; min-height: 100vh; }
.header { background: #161b22; border-bottom: 1px solid #30363d; padding: 16px 24px; display: flex; align-items: center; justify-content: space-between; }
.header h1 { color: #58a6ff; font-size: 20px; }
.user-info { display: flex; align-items: center; gap: 12px; }
.user-info a { color: #8b949e; text-decoration: none; }
.container { max-width: 960px; margin: 40px auto; padding: 0 24px; }
.welcome { margin-bottom: 32px; }
.welcome h2 { color: #f0f6fc; margin-bottom: 8px; }
.welcome p { color: #8b949e; }
.challenges { display: grid; gap: 16px; }
.challenge-card { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 24px; }
.challenge-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 4px; }
.challenge-card h3 { color: #f0f6fc; }
.challenge-meta { color: #8b949e; font-size: 13px; margin-bottom: 12px; }
.status { display: inline-block; padding: 4px 12px; border-radius: 12px; font-size: 12px; font-weight: 600; margin-bottom: 12px; }
.status-not_deployed { background: #21262d; color: #8b949e; }
.status-queued { background: #33291a; color: #d29922; }
.status-deploying { background: #0d419d; color: #79c0ff; }
.status-deployed { background: #0f5323; color: #56d364; }
.status-destroying { background: #6e3600; color: #ffa657; }
.status-error { background: #67060c; color: #f85149; }
.outputs { background: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 16px; margin-top: 12px; font-family: monospace; font-size: 13px; white-space: pre-wrap; word-break: break-all; }
.outputs .key { color: #79c0ff; }
.outputs .val { color: #a5d6ff; }
.btn { padding: 8px 16px; border-radius: 6px; border: none; cursor: pointer; font-size: 14px; font-weight: 500; }
.btn-deploy { background: #238636; color: #fff; }
.btn-deploy:hover { background: #2ea043; }
.btn-destroy { background: #da3633; color: #fff; }
.btn-destroy:hover { background: #f85149; }
.btn-download { background: #1f6feb; color: #fff; text-decoration: none; display: inline-block; }
.btn-readme { background: #30363d; color: #c9d1d9; }
.btn-readme:hover { background: #484f58; }
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.actions { display: flex; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
.log-panel { background: #010409; border: 1px solid #30363d; border-radius: 6px; margin-top: 12px; max-height: 300px; overflow-y: auto; padding: 12px; font-family: 'JetBrains Mono', 'Fira Code', monospace; font-size: 12px; line-height: 1.6; color: #7ee787; display: none; }
.log-panel.active { display: block; }
.log-panel .log-line { white-space: pre-wrap; word-break: break-all; }
.log-panel .log-error { color: #f85149; }
.log-panel .log-cmd { color: #79c0ff; }
.readme-panel { background: #0d1117; border: 1px solid #30363d; border-radius: 6px; margin-top: 12px; padding: 20px; display: none; max-height: 500px; overflow-y: auto; line-height: 1.6; font-size: 14px; }
.readme-panel.active { display: block; }
.readme-panel h1, .readme-panel h2, .readme-panel h3 { color: #f0f6fc; margin: 16px 0 8px; }
.readme-panel h1 { font-size: 20px; }
.readme-panel h2 { font-size: 17px; border-bottom: 1px solid #30363d; padding-bottom: 4px; }
.readme-panel h3 { font-size: 15px; }
.readme-panel p { margin-bottom: 12px; }
.readme-panel code { background: #161b22; padding: 2px 6px; border-radius: 4px; font-size: 13px; }
.readme-panel pre { background: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 12px; overflow-x: auto; margin-bottom: 12px; }
.readme-panel pre code { background: none; padding: 0; }
.readme-panel table { border-collapse: collapse; width: 100%; margin-bottom: 12px; }
.readme-panel th, .readme-panel td { border: 1px solid #30363d; padding: 6px 10px; text-align: left; font-size: 13px; }
.readme-panel th { background: #161b22; }
.readme-panel blockquote { border-left: 3px solid #30363d; padding-left: 12px; color: #8b949e; margin-bottom: 12px; }
.readme-panel ul, .readme-panel ol { padding-left: 24px; margin-bottom: 12px; }
.readme-panel strong { color: #f0f6fc; }
.flag-section { margin-top: 16px; padding-top: 16px; border-top: 1px solid #30363d; }
.flag-form { display: flex; gap: 8px; align-items: center; }
.flag-input { flex: 1; padding: 8px 12px; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; font-family: monospace; font-size: 14px; }
.flag-input:focus { outline: none; border-color: #58a6ff; }
.flag-input::placeholder { color: #484f58; }
.btn-flag { background: #8957e5; color: #fff; }
.btn-flag:hover { background: #a371f7; }
.flag-result { margin-top: 8px; font-size: 13px; font-weight: 500; }
.flag-correct { color: #56d364; }
.flag-wrong { color: #f85149; }
.flag-solved { display: flex; align-items: center; gap: 8px; color: #56d364; font-weight: 600; font-size: 14px; }
.pem-path-config { margin-top: 12px; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.pem-path-config label { color: #8b949e; font-size: 13px; white-space: nowrap; }
.pem-dir-input { padding: 6px 10px; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; font-family: monospace; font-size: 13px; width: 240px; }
.pem-dir-input:focus { outline: none; border-color: #58a6ff; }
.pem-hint { color: #484f58; font-size: 12px; }
.prereqs-box { margin-bottom: 20px; }
.prereqs-box details { background: #0d1117; border: 1px solid #30363d; border-radius: 8px; }
.prereqs-box summary { padding: 14px 20px; cursor: pointer; color: #f0f6fc; font-weight: 600; font-size: 15px; list-style: none; }
.prereqs-box summary::-webkit-details-marker { display: none; }
.prereqs-box summary::before { content: '\25b6'; margin-right: 10px; font-size: 11px; color: #8b949e; display: inline-block; transition: transform 0.2s; }
.prereqs-box details[open] summary::before { transform: rotate(90deg); }
.prereqs-box details[open] { border-color: #1f6feb; }
.prereqs-content { padding: 0 20px 16px; }
.prereqs-content p { color: #c9d1d9; font-size: 13px; margin: 8px 0; }
.prereqs-content .prereqs-alt { color: #8b949e; font-size: 12px; margin: 4px 0; }
.prereqs-content h5 { color: #58a6ff; font-size: 13px; margin: 14px 0 4px; font-weight: 600; }
.prereqs-content h5:first-of-type { margin-top: 6px; }
.prereqs-content .cmd-block { display: block; background: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 10px 14px; margin: 6px 0; font-family: 'JetBrains Mono', 'Fira Code', monospace; font-size: 12px; color: #7ee787; white-space: pre-wrap; word-break: break-all; position: relative; cursor: pointer; }
.prereqs-content .cmd-block:hover { border-color: #58a6ff; }
.prereqs-content .cmd-block::after { content: 'click to copy'; position: absolute; right: 8px; top: 8px; color: #484f58; font-size: 10px; }
.prereqs-content .cmd-block.copied::after { content: 'copied!'; color: #56d364; }
.connect-guide { background: #0d1117; border: 1px solid #1f6feb; border-radius: 8px; padding: 16px 20px; margin-top: 12px; }
.connect-guide h4 { color: #58a6ff; font-size: 14px; margin-bottom: 10px; font-weight: 600; }
.connect-guide ol { padding-left: 20px; margin: 0; }
.connect-guide li { margin-bottom: 8px; font-size: 13px; color: #c9d1d9; }
.connect-guide li:last-child { margin-bottom: 0; }
.connect-guide code { background: #161b22; padding: 2px 6px; border-radius: 4px; font-size: 12px; color: #a5d6ff; }
.connect-guide .cmd-block { display: block; background: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 10px 14px; margin: 6px 0; font-family: 'JetBrains Mono', 'Fira Code', monospace; font-size: 12px; color: #7ee787; white-space: pre-wrap; word-break: break-all; position: relative; cursor: pointer; }
.connect-guide .cmd-block:hover { border-color: #58a6ff; }
.connect-guide .cmd-block::after { content: 'click to copy'; position: absolute; right: 8px; top: 8px; color: #484f58; font-size: 10px; }
.connect-guide .cmd-block.copied::after { content: 'copied!'; color: #56d364; }
.hints-section { margin-top: 16px; padding-top: 16px; border-top: 1px solid #30363d; }
.hints-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.hints-header h4 { color: #d2a8ff; font-size: 14px; font-weight: 600; }
.score-badge { font-size: 12px; padding: 3px 10px; border-radius: 12px; font-weight: 600; }
.score-full { background: #0f5323; color: #56d364; }
.score-reduced { background: #6e3600; color: #ffa657; }
.hint-list { list-style: none; padding: 0; margin: 0 0 12px 0; }
.hint-item { background: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 10px 14px; margin-bottom: 6px; font-size: 13px; color: #c9d1d9; display: flex; align-items: flex-start; gap: 8px; }
.hint-item .hint-num { color: #d2a8ff; font-weight: 700; flex-shrink: 0; }
.hint-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.btn-hint { background: #6e40c9; color: #fff; }
.btn-hint:hover { background: #8957e5; }
.btn-solution { background: #9e6a03; color: #fff; }
.btn-solution:hover { background: #bb8009; }
.hint-cost { color: #8b949e; font-size: 12px; }
.solution-panel { background: #0d1117; border: 1px solid #9e6a03; border-radius: 6px; margin-top: 12px; padding: 20px; display: none; max-height: 500px; overflow-y: auto; line-height: 1.6; font-size: 14px; }
.solution-panel.active { display: block; }
.solution-panel h1, .solution-panel h2, .solution-panel h3 { color: #f0f6fc; margin: 16px 0 8px; }
.solution-panel h1 { font-size: 20px; }
.solution-panel h2 { font-size: 17px; border-bottom: 1px solid #30363d; padding-bottom: 4px; }
.solution-panel h3 { font-size: 15px; }
.solution-panel p { margin-bottom: 12px; }
.solution-panel code { background: #161b22; padding: 2px 6px; border-radius: 4px; font-size: 13px; }
.solution-panel pre { background: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 12px; overflow-x: auto; margin-bottom: 12px; }
.solution-panel pre code { background: none; padding: 0; }
.solution-panel table { border-collapse: collapse; width: 100%; margin-bottom: 12px; }
.solution-panel th, .solution-panel td { border: 1px solid #30363d; padding: 6px 10px; text-align: left; font-size: 13px; }
.solution-panel th { background: #161b22; }
.solution-panel blockquote { border-left: 3px solid #30363d; padding-left: 12px; color: #8b949e; margin-bottom: 12px; }
.solution-panel ul, .solution-panel ol { padding-left: 24px; margin-bottom: 12px; }
.solution-panel strong { color: #f0f6fc; }
.attacker-shell { margin-top: 8px; border: 1px solid #30363d; border-radius: 6px; padding: 12px; background: #0d1117; }
.attacker-shell h4 { color: #7ee787; margin-bottom: 6px; }
.attacker-shell p { font-size: 13px; color: #8b949e; margin-bottom: 8px; }
.term-panel { display: none; margin-top: 10px; height: 360px; border-radius: 6px; overflow: hidden; background: #000; padding: 6px; }
.term-panel.active { display: block; }
.term-panel .xterm { height: 100%; }
</style>
</head>
<body>
<div class="header">
    <h1>&#x1f98e; OCIguana Workshop</h1>
    <div class="user-info">
        <a href="/leaderboard" style="color: #f0883e; text-decoration: none; font-weight: 500;">Leaderboard</a>
        {% if is_admin %}<a href="/admin" style="color: #f85149; text-decoration: none; font-weight: 500;">Admin</a>{% endif %}
        <span style="color: #f0f6fc; font-weight: 500;">{{ handle }}</span>
        {% if not local_mode %}<a href="/logout">Logout</a>{% endif %}
    </div>
</div>
<div class="container">
    <div class="welcome">
        <h2>Welcome, {{ handle }}!</h2>
        <p>Your participant ID: <strong>{{ participant }}</strong>. Deploy challenges below &mdash; each gets its own isolated OCI compartment.</p>
        <div class="pem-path-config">
            <label for="pem-dir-input">SSH key download path:</label>
            <input type="text" id="pem-dir-input" class="pem-dir-input" placeholder="~/Downloads" oninput="updatePemPaths()">
            <span class="pem-hint">The PEM filename will be appended automatically in outputs</span>
        </div>
    </div>
    <div class="prereqs-box">
        <details>
            <summary>Prerequisites &mdash; OCI CLI Setup</summary>
            <div class="prereqs-content">
                <p>These challenges require a <strong>custom fork</strong> of the OCI CLI that supports instance principal authentication from local PEM files.</p>
                <h5>Install (pip)</h5>
                <div class="cmd-block" onclick="copyCmd(this)">pip install git+https://github.com/ElDull/oci-cli.git@instance-principal-from-files</div>
                <p class="prereqs-alt">If you prefer a virtual environment:</p>
                <div class="cmd-block" onclick="copyCmd(this)">python3 -m venv ~/.oci-env && source ~/.oci-env/bin/activate && pip install git+https://github.com/ElDull/oci-cli.git@instance-principal-from-files</div>
                <h5>Verify</h5>
                <div class="cmd-block" onclick="copyCmd(this)">oci --version</div>
                <p class="prereqs-alt">You should see the version output from the forked CLI. If you have a system-level <code>oci</code> installed, make sure the forked version takes precedence in your PATH.</p>
            </div>
        </details>
    </div>
    <div class="challenges">
    {% for ch in challenges %}
        <div class="challenge-card" id="card-{{ ch.name }}"{% if ch.locked %} style="opacity: 0.5"{% endif %}>
            <div class="challenge-header">
                <h3>{{ ch.cover_name }}</h3>
                {% if ch.locked %}<span class="status" style="background:#21262d;color:#8b949e;">Requires Free Trial</span>
                {% else %}<span class="status status-{{ ch.status }}" id="status-{{ ch.name }}">{{ ch.status }}</span>{% endif %}
            </div>
            <div class="challenge-meta">Difficulty: {{ ch.difficulty }}</div>
            {% if ch.expires_at %}
            <div class="challenge-meta expiry" id="expiry-{{ ch.name }}" data-expires-at="{{ ch.expires_at }}">Auto-destroys in &hellip;</div>
            {% endif %}
            <div class="actions">
                {% if ch.locked %}
                <button class="btn btn-deploy" disabled title="This challenge requires a Free Trial account">Deploy</button>
                {% elif ch.status == 'not_deployed' or ch.status == 'error' %}
                <button class="btn btn-deploy" onclick="deploy('{{ ch.name }}')">Deploy</button>
                {% elif ch.status == 'deployed' %}
                <button class="btn btn-destroy" onclick="destroy('{{ ch.name }}')">Destroy</button>
                <a class="btn btn-download" href="/api/ssh-key/{{ ch.name }}">SSH Key</a>
                {% elif ch.status == 'queued' %}
                <button class="btn" disabled>Queued&hellip;</button>
                {% elif ch.status == 'deploying' or ch.status == 'destroying' %}
                <button class="btn" disabled>In progress...</button>
                {% endif %}
                <button class="btn btn-readme" onclick="toggleReadme('{{ ch.name }}')">Challenge Brief</button>
            </div>
            {% if ch.outputs %}
            <div class="outputs" id="outputs-{{ ch.name }}">{% for k, v in ch.outputs_relevant.items() %}<span class="key">{{ k }}</span> = <span class="val">{{ v }}</span>
{% endfor %}<span class="key">ssh_private_key_path</span> = <span class="val pem-path" data-challenge="{{ ch.name }}"></span>
</div>
            {% if ch.outputs.get('bastion_public_ip') and ch.outputs.get('app_private_ip') %}
            <div class="connect-guide" id="guide-{{ ch.name }}">
                <h4>How to Connect</h4>
                <ol>
                    <li>Download the SSH key using the button above and set permissions:<div class="cmd-block" onclick="copyCmd(this)">chmod 600 <span class="pem-path" data-challenge="{{ ch.name }}"></span></div></li>
                    <li>Start the SSH tunnel:<div class="cmd-block" onclick="copyCmd(this)">ssh -i <span class="pem-path" data-challenge="{{ ch.name }}"></span> -fN -L 8080:{{ ch.outputs.app_private_ip }}:8080 opc@{{ ch.outputs.bastion_public_ip }}</div></li>
                    <li>Access the app at <code>http://localhost:8080</code> &mdash; verify with:<div class="cmd-block" onclick="copyCmd(this)">curl http://localhost:8080/health</div></li>
                </ol>
            </div>
            <div class="attacker-shell">
                <h4>&#x1f4bb; Attacker Shell</h4>
                <p>Open a browser terminal into the attacker machine &mdash; a container preloaded with the OCI CLI, pOliCI, curl and jq, already on the challenge network.</p>
                <button class="btn btn-deploy" id="shell-btn-{{ ch.name }}" onclick="openShell('{{ ch.name }}')">Launch Attacker Shell</button>
                <div class="term-panel" id="term-{{ ch.name }}"></div>
            </div>
            {% elif ch.outputs.get('attacker_oci_config_file') %}
            <div class="connect-guide" id="guide-{{ ch.name }}">
                <h4>How to Connect</h4>
                <p style="font-size: 13px; margin-bottom: 8px;">This challenge has no bastion &mdash; you use the OCI CLI directly from your own machine as the attacker IAM user.</p>
                <ol>
                    <li>Download both files below into the same local folder, then set permissions:
                        <div class="actions" style="margin: 6px 0;">
                            <a class="btn btn-download" href="/api/attacker-key/{{ ch.name }}">Attacker Key</a>
                            <a class="btn btn-download" id="atk-config-link-{{ ch.name }}" href="/api/attacker-config/{{ ch.name }}">Attacker Config</a>
                        </div>
                        <div class="cmd-block" onclick="copyCmd(this)">chmod 600 ociguana-{{ ch.name }}-{{ participant }}-key.pem</div>
                    </li>
                    <li>Verify with the forked OCI CLI (see Prerequisites above):<div class="cmd-block" onclick="copyCmd(this)">oci --config-file ociguana-{{ ch.name }}-{{ participant }}-config iam user get --user-id {{ ch.outputs.get('attacker_user_ocid', '<attacker_user_ocid>') }}</div></li>
                </ol>
            </div>
            {% endif %}
            {% if ch.outputs_extra %}
            <button class="btn btn-readme" style="margin-top: 8px;" id="full-outputs-btn-{{ ch.name }}" onclick="toggleFullOutputs('{{ ch.name }}')">Show Full Outputs</button>
            <div class="outputs" id="full-outputs-{{ ch.name }}" style="display: none; margin-top: 8px;">{% for k, v in ch.outputs_extra.items() if k != 'iam_context' %}<span class="key">{{ k }}</span> = <span class="val">{{ v }}</span>
{% endfor %}</div>
            {% if ch.outputs.get('iam_context') %}
            <div class="connect-guide" id="full-outputs-iam-{{ ch.name }}" style="display: none; border-color: #8957e5; margin-top: 8px;">
                <h4 style="color: #d2a8ff;">IAM Context (pOliCI)</h4>
                <p style="font-size: 13px; margin-bottom: 8px;">Copy and paste into <code>data/statements.txt</code> then run <code>uv run main.py local</code> with <a href="https://github.com/ElDull/pOliCI" target="_blank" style="color: #58a6ff;">pOliCI</a>.</p>
                <div class="cmd-block" onclick="copyCmd(this)" style="max-height: 200px; overflow-y: auto; white-space: pre;">{{ ch.outputs.iam_context }}</div>
            </div>
            {% endif %}
            {% endif %}
            {% endif %}
            <div class="log-panel {% if ch.status in ['queued', 'deploying', 'destroying'] %}active{% endif %}" id="logs-{{ ch.name }}"></div>
            <div class="readme-panel" id="readme-{{ ch.name }}"></div>
            <div class="hints-section" id="hints-{{ ch.name }}">
                <div class="hints-header">
                    <h4>Hints &amp; Solution</h4>
                    <span class="score-badge score-full" id="score-badge-{{ ch.name }}">100% score</span>
                </div>
                <ul class="hint-list" id="hint-list-{{ ch.name }}"></ul>
                <div class="hint-actions">
                    <button class="btn btn-hint" id="btn-hint-{{ ch.name }}" onclick="revealHint('{{ ch.name }}')">Reveal Hint (-{{ hint_penalty }}%)</button>
                    <button class="btn btn-solution" id="btn-solution-{{ ch.name }}" onclick="revealSolution('{{ ch.name }}')">Show Solution (-{{ solution_penalty }}%)</button>
                </div>
                <div class="solution-panel" id="solution-{{ ch.name }}"></div>
            </div>
            {% if has_flags %}
            <div class="flag-section">
                {% if submissions.get(ch.name) %}
                <div class="flag-solved">&#x2713; Flag captured!</div>
                {% else %}
                <div class="flag-form">
                    <input type="text" class="flag-input" id="flag-input-{{ ch.name }}" placeholder="Enter flag (e.g. FLAG{...})" onkeydown="if(event.key==='Enter')submitFlag('{{ ch.name }}')">
                    <button class="btn btn-flag" onclick="submitFlag('{{ ch.name }}')">Submit Flag</button>
                </div>
                <div class="flag-result" id="flag-result-{{ ch.name }}"></div>
                {% endif %}
            </div>
            {% endif %}
        </div>
    {% endfor %}
    </div>
</div>
<script>
async function deploy(challenge) {
    const resp = await fetch('/api/deploy/' + challenge, {method: 'POST'});
    if (resp.ok) {
        document.getElementById('logs-' + challenge).classList.add('active');
        startLogPolling(challenge);
        location.reload();
    } else {
        const d = await resp.json();
        alert(d.error || 'Deploy failed');
    }
}

async function destroy(challenge) {
    if (!confirm('Destroy ' + challenge + '?')) return;
    const resp = await fetch('/api/destroy/' + challenge, {method: 'POST'});
    if (resp.ok) {
        document.getElementById('logs-' + challenge).classList.add('active');
        startLogPolling(challenge);
        location.reload();
    } else {
        const d = await resp.json();
        alert(d.error || 'Destroy failed');
    }
}

const logOffsets = {};
const logIntervals = {};

function startLogPolling(challenge) {
    if (logIntervals[challenge]) return;
    logOffsets[challenge] = 0;
    pollLogs(challenge);
    logIntervals[challenge] = setInterval(() => pollLogs(challenge), 2000);
}

async function pollLogs(challenge) {
    const since = logOffsets[challenge] || 0;
    try {
        const resp = await fetch(`/api/logs/${challenge}?since=${since}`);
        if (!resp.ok) return;
        const data = await resp.json();
        if (data.logs.length > 0) {
            const panel = document.getElementById('logs-' + challenge);
            for (const entry of data.logs) {
                const div = document.createElement('div');
                div.className = 'log-line';
                if (entry.line.startsWith('[ERROR]')) div.className += ' log-error';
                else if (entry.line.startsWith('$')) div.className += ' log-cmd';
                div.textContent = entry.line;
                panel.appendChild(div);
            }
            panel.scrollTop = panel.scrollHeight;
            logOffsets[challenge] = data.next_offset;
        }
    } catch (e) {}
}

async function pollStatus() {
    try {
        const resp = await fetch('/api/status');
        if (!resp.ok) return;
        const data = await resp.json();
        let anyInProgress = false;
        for (const [ch, info] of Object.entries(data)) {
            const statusEl = document.getElementById('status-' + ch);
            if (statusEl && statusEl.textContent !== info.status) {
                location.reload();
                return;
            }
            if (info.status === 'queued' || info.status === 'deploying' || info.status === 'destroying') {
                anyInProgress = true;
            }
        }
        if (!anyInProgress) {
            clearInterval(statusInterval);
        }
    } catch (e) {}
}

{% for ch in challenges %}
{% if ch.status in ['deploying', 'destroying'] %}
startLogPolling('{{ ch.name }}');
{% endif %}
{% endfor %}

const statusInterval = setInterval(pollStatus, 5000);

function updateExpiryCountdowns() {
    const now = Date.now() / 1000;
    document.querySelectorAll('.expiry[data-expires-at]').forEach(el => {
        const remaining = Math.round(parseFloat(el.dataset.expiresAt) - now);
        if (remaining <= 0) {
            el.textContent = 'Auto-destroying...';
            return;
        }
        const hours = Math.floor(remaining / 3600);
        const minutes = Math.floor((remaining % 3600) / 60);
        el.textContent = `Auto-destroys in ${hours}h ${minutes}m`;
    });
}
updateExpiryCountdowns();
setInterval(updateExpiryCountdowns, 30000);

const readmeCache = {};
async function toggleReadme(challenge) {
    const panel = document.getElementById('readme-' + challenge);
    if (panel.classList.contains('active')) {
        panel.classList.remove('active');
        return;
    }
    if (!readmeCache[challenge]) {
        const resp = await fetch('/api/readme/' + challenge);
        if (!resp.ok) return;
        const data = await resp.json();
        readmeCache[challenge] = data.content;
    }
    panel.innerHTML = renderMarkdown(readmeCache[challenge]);
    panel.classList.add('active');
}

function toggleFullOutputs(challenge) {
    const btn = document.getElementById('full-outputs-btn-' + challenge);
    const panel = document.getElementById('full-outputs-' + challenge);
    const iamPanel = document.getElementById('full-outputs-iam-' + challenge);
    const showing = panel.style.display !== 'none';
    panel.style.display = showing ? 'none' : 'block';
    if (iamPanel) iamPanel.style.display = showing ? 'none' : 'block';
    btn.textContent = showing ? 'Show Full Outputs' : 'Hide Full Outputs';
}

function renderMarkdown(md) {
    let html = md;
    html = html.replace(/```(\\w*)\\n([\\s\\S]*?)```/g, (_, lang, code) => {
        return `<pre><code>${escHtml(code.trim())}</code></pre>`;
    });
    html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
    html = html.replace(/^### (.+)$/gm, '<h3>$1</h3>');
    html = html.replace(/^## (.+)$/gm, '<h2>$1</h2>');
    html = html.replace(/^# (.+)$/gm, '<h1>$1</h1>');
    html = html.replace(/\\*\\*([^*]+)\\*\\*/g, '<strong>$1</strong>');
    html = html.replace(/^> (.+)$/gm, '<blockquote>$1</blockquote>');
    html = html.replace(/^- (.+)$/gm, '<li>$1</li>');
    html = html.replace(/(<li>.*<\\/li>\\n?)+/g, (match) => `<ul>${match}</ul>`);
    html = html.replace(/^\\|(.+)\\|$/gm, (match, content) => {
        if (content.match(/^[\\s\\-|]+$/)) return '';
        const cells = content.split('|').map(c => c.trim());
        const row = cells.map(c => `<td>${c}</td>`).join('');
        return `<tr>${row}</tr>`;
    });
    html = html.replace(/(<tr>.*<\\/tr>\\n?)+/g, (match) => `<table>${match}</table>`);
    html = html.replace(/\\n\\n/g, '</p><p>');
    html = '<p>' + html + '</p>';
    html = html.replace(/<p><(h[123]|pre|ul|ol|table|blockquote)/g, '<$1');
    html = html.replace(/<\\/(h[123]|pre|ul|ol|table|blockquote)><\\/p>/g, '</$1>');
    return html;
}

function escHtml(s) {
    return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

async function submitFlag(challenge) {
    const input = document.getElementById('flag-input-' + challenge);
    const result = document.getElementById('flag-result-' + challenge);
    const flag = input.value.trim();
    if (!flag) return;

    const resp = await fetch('/api/flag/' + challenge, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({flag: flag}),
    });
    const data = await resp.json();
    if (data.correct) {
        result.className = 'flag-result flag-correct';
        result.textContent = '\\u2713 Correct! Flag captured!';
        setTimeout(() => location.reload(), 1500);
    } else {
        result.className = 'flag-result flag-wrong';
        result.textContent = '\\u2717 Incorrect flag. Try again.';
        input.value = '';
    }
}

function copyCmd(el) {
    const text = el.textContent.replace('click to copy', '').replace('copied!', '').trim();
    navigator.clipboard.writeText(text).then(() => {
        el.classList.add('copied');
        setTimeout(() => el.classList.remove('copied'), 2000);
    });
}

async function loadHints(challenge) {
    const resp = await fetch('/api/hints/' + challenge);
    if (!resp.ok) return;
    const data = await resp.json();
    const list = document.getElementById('hint-list-' + challenge);
    list.innerHTML = '';
    for (let i = 0; i < data.revealed_hints.length; i++) {
        const li = document.createElement('li');
        li.className = 'hint-item';
        li.innerHTML = `<span class="hint-num">#${i+1}</span> ${escHtml(data.revealed_hints[i])}`;
        list.appendChild(li);
    }
    updateScoreBadge(challenge, data.score_multiplier);
    const hintBtn = document.getElementById('btn-hint-' + challenge);
    if (data.hints_revealed >= data.total_hints) {
        hintBtn.disabled = true;
        hintBtn.textContent = 'All hints revealed';
    }
    if (data.solution_revealed) {
        const solBtn = document.getElementById('btn-solution-' + challenge);
        solBtn.disabled = true;
        solBtn.textContent = 'Solution revealed';
    }
}

async function revealHint(challenge) {
    if (!confirm('Reveal a hint? This will cost {{ hint_penalty }}% of your score for this challenge.')) return;
    const resp = await fetch('/api/hints/' + challenge + '/reveal', {method: 'POST'});
    const data = await resp.json();
    if (data.error) { alert(data.error); return; }
    const list = document.getElementById('hint-list-' + challenge);
    const li = document.createElement('li');
    li.className = 'hint-item';
    li.innerHTML = `<span class="hint-num">#${data.index}</span> ${escHtml(data.hint)}`;
    list.appendChild(li);
    updateScoreBadge(challenge, data.score_multiplier);
    if (data.index >= data.total) {
        const btn = document.getElementById('btn-hint-' + challenge);
        btn.disabled = true;
        btn.textContent = 'All hints revealed';
    }
}

async function revealSolution(challenge) {
    if (!confirm('Reveal the full solution? This will cost {{ solution_penalty }}% of your score for this challenge. This cannot be undone.')) return;
    const resp = await fetch('/api/solution/' + challenge + '/reveal', {method: 'POST'});
    const data = await resp.json();
    const panel = document.getElementById('solution-' + challenge);
    panel.innerHTML = renderMarkdown(data.content);
    panel.classList.add('active');
    updateScoreBadge(challenge, data.score_multiplier);
    const btn = document.getElementById('btn-solution-' + challenge);
    btn.disabled = true;
    btn.textContent = 'Solution revealed';
}

function updateScoreBadge(challenge, multiplier) {
    const badge = document.getElementById('score-badge-' + challenge);
    const pct = Math.round(multiplier * 100);
    badge.textContent = pct + '% score';
    badge.className = 'score-badge ' + (pct >= 100 ? 'score-full' : 'score-reduced');
}

{% for ch in challenges %}
loadHints('{{ ch.name }}');
{% endfor %}

const participant = '{{ participant }}';
const pemDirInput = document.getElementById('pem-dir-input');
const savedPemDir = localStorage.getItem('ociguana_pem_dir') || '';
pemDirInput.value = savedPemDir;
updatePemPaths();

function updatePemPaths() {
    const dir = pemDirInput.value.trim();
    localStorage.setItem('ociguana_pem_dir', dir);
    document.querySelectorAll('.pem-path').forEach(el => {
        const challenge = el.dataset.challenge;
        const filename = `ociguana-${challenge}-${participant}.pem`;
        if (dir) {
            const sep = dir.endsWith('/') ? '' : '/';
            el.textContent = dir + sep + filename;
        } else {
            el.textContent = filename;
        }
    });
    document.querySelectorAll('[id^="atk-config-link-"]').forEach(el => {
        const challenge = el.id.replace('atk-config-link-', '');
        el.href = dir ? `/api/attacker-config/${challenge}?dir=${encodeURIComponent(dir)}` : `/api/attacker-config/${challenge}`;
    });
}

const shells = {};
function openShell(ch) {
    const panel = document.getElementById('term-' + ch);
    const btn = document.getElementById('shell-btn-' + ch);
    // Reconnect: tear down any existing session first.
    if (shells[ch]) {
        try { shells[ch].ws.close(); } catch (e) {}
        try { shells[ch].term.dispose(); } catch (e) {}
        if (shells[ch].ping) clearInterval(shells[ch].ping);
        delete shells[ch];
        panel.innerHTML = '';
    }
    panel.classList.add('active');

    const term = new Terminal({
        fontSize: 13,
        fontFamily: 'SFMono-Regular, Consolas, monospace',
        cursorBlink: true,
        theme: { background: '#000000', foreground: '#c9d1d9' },
    });
    const fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(panel);
    try { fit.fit(); } catch (e) {}

    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(proto + '://' + location.host + '/api/shell/' + ch);
    ws.binaryType = 'arraybuffer';
    shells[ch] = { ws: ws, term: term, fit: fit, ping: null };

    const sendResize = () => {
        if (ws.readyState === 1) ws.send(JSON.stringify({ t: 'r', c: term.cols, r: term.rows }));
    };
    ws.onopen = () => { sendResize(); term.focus(); };
    ws.onmessage = (e) => {
        term.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
    };
    ws.onclose = () => {
        term.write('\\r\\n\\x1b[33m[ disconnected \\u2014 click Reconnect ]\\x1b[0m\\r\\n');
        btn.textContent = 'Reconnect Shell';
        if (shells[ch] && shells[ch].ping) clearInterval(shells[ch].ping);
    };
    term.onData((d) => { if (ws.readyState === 1) ws.send(JSON.stringify({ t: 'i', d: d })); });
    term.onResize(() => sendResize());

    // Keep the connection warm so the load balancer does not drop it while idle.
    shells[ch].ping = setInterval(sendResize, 25000);

    window.addEventListener('resize', () => { try { fit.fit(); } catch (e) {} });

    btn.textContent = 'Reconnect Shell';
}
</script>
</body>
</html>"""


ADMIN_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop - Admin</title>
<style>
body { font-family: monospace; background: #0d1117; color: #c9d1d9; padding: 24px; }
h1 { color: #58a6ff; margin-bottom: 16px; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #30363d; padding: 8px 12px; text-align: left; }
th { background: #161b22; color: #f0f6fc; }
.deployed { color: #56d364; }
.deploying { color: #79c0ff; }
.error { color: #f85149; }
.not_deployed { color: #8b949e; }
nav { margin-bottom: 16px; }
nav a { color: #58a6ff; margin-right: 16px; }
</style>
</head>
<body>
<h1>Workshop Admin</h1>
<nav>
    <a href="/admin">Deployments</a>
    <a href="/admin/attempts">Flag Attempts</a>
    <a href="/admin/qr">Enrollment QR</a>
    <a href="/leaderboard">Leaderboard</a>
    <a href="/dashboard">Dashboard</a>
</nav>
<table>
<tr><th>Participant</th>{% for ch in challenges %}<th>{{ ch }}</th>{% endfor %}</tr>
{% for participant, data in manifest.items() %}
<tr>
    <td>{{ participant }}</td>
    {% for ch in challenges %}
    <td class="{{ data.get(ch, {}).get('status', 'not_deployed') }}">{{ data.get(ch, {}).get('status', 'not_deployed') }}</td>
    {% endfor %}
</tr>
{% endfor %}
</table>
</body>
</html>"""


LEADERBOARD_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop - Leaderboard</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<script src="https://cdn.jsdelivr.net/npm/chartjs-adapter-date-fns@3"></script>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #c9d1d9; min-height: 100vh; }
.header { background: #161b22; border-bottom: 1px solid #30363d; padding: 16px 24px; display: flex; align-items: center; justify-content: space-between; }
.header h1 { color: #f0883e; font-size: 20px; }
.header a { color: #58a6ff; text-decoration: none; }
.container { max-width: 960px; margin: 40px auto; padding: 0 24px; }
h2 { color: #f0f6fc; margin-bottom: 20px; }
.chart-container { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 24px; margin-bottom: 32px; }
.chart-container canvas { max-height: 350px; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #30363d; padding: 10px 14px; text-align: center; }
th { background: #161b22; color: #f0f6fc; font-size: 13px; }
td { font-size: 14px; }
.rank { font-weight: 700; color: #f0883e; font-size: 18px; }
.rank-1 { color: #ffd700; }
.rank-2 { color: #c0c0c0; }
.rank-3 { color: #cd7f32; }
.player-name { text-align: left; font-weight: 500; color: #f0f6fc; }
.solved { color: #56d364; font-weight: 600; }
.unsolved { color: #484f58; }
.score { font-weight: 700; color: #58a6ff; font-size: 16px; }
.solve-time { color: #8b949e; font-size: 11px; display: block; }
.empty { text-align: center; color: #8b949e; padding: 40px; }
</style>
</head>
<body>
<div class="header">
    <h1>&#x1f3c6; Leaderboard</h1>
    <a href="/dashboard">Back to Dashboard</a>
</div>
<div class="container">
    <div class="chart-container">
        <canvas id="progress-chart"></canvas>
    </div>
    <h2>Challenge Scoreboard</h2>
    {% if not board %}
    <div class="empty">No flags captured yet. Be the first!</div>
    {% else %}
    <table>
        <tr>
            <th>#</th>
            <th style="text-align:left;">Player</th>
            {% for ch in challenges %}<th>{{ meta[ch].cover_name }}</th>{% endfor %}
            <th>Score</th>
        </tr>
        {% for participant, data in rankings %}
        <tr>
            <td class="rank rank-{{ loop.index if loop.index <= 3 else 'other' }}">{{ loop.index }}</td>
            <td class="player-name">{{ data.name }}</td>
            {% for ch in challenges %}
            <td>
                {% if ch in data.solves %}
                <span class="solved">&#x2713;</span>
                <span class="solve-time">{{ data.solves[ch] | format_time }}</span>
                {% else %}
                <span class="unsolved">&mdash;</span>
                {% endif %}
            </td>
            {% endfor %}
            <td class="score">{{ "%.1f"|format(participant_scores.get(participant, 0)) }} / {{ challenges | length }}</td>
        </tr>
        {% endfor %}
    </table>
    {% endif %}
</div>
<script>
const chartData = {{ chart_data_json | safe }};
const totalChallenges = {{ total_challenges }};
const COLORS = [
    '#58a6ff', '#f0883e', '#56d364', '#bc8cff', '#f778ba',
    '#ffd700', '#79c0ff', '#ff7b72', '#7ee787', '#d2a8ff',
];

const datasets = [];
let colorIdx = 0;
const now = Date.now();

for (const [name, events] of Object.entries(chartData)) {
    const color = COLORS[colorIdx % COLORS.length];
    colorIdx++;

    const points = [{x: null, y: 0}];
    for (const ev of events) {
        points.push({x: ev.t, y: ev.y});
    }
    const lastScore = events.length > 0 ? events[events.length - 1].y : 0;
    points.push({x: now, y: lastScore});

    datasets.push({
        label: name,
        data: points,
        borderColor: color,
        backgroundColor: color + '20',
        borderWidth: 2,
        pointRadius: events.length > 0 ? 4 : 0,
        pointBackgroundColor: color,
        stepped: 'after',
        tension: 0,
    });
}

let minTime = now;
for (const ds of datasets) {
    for (const p of ds.data) {
        if (p.x && p.x < minTime) minTime = p.x;
    }
}
for (const ds of datasets) {
    ds.data[0].x = minTime - (now - minTime) * 0.02;
}

if (datasets.length === 0 || minTime === now) {
    const oneHourAgo = now - 3600000;
    for (const ds of datasets) {
        ds.data[0].x = oneHourAgo;
    }
    if (datasets.length === 0) {
        datasets.push({
            label: 'No solves yet',
            data: [{x: now - 3600000, y: 0}, {x: now, y: 0}],
            borderColor: '#484f58',
            borderWidth: 1,
            borderDash: [5, 5],
            pointRadius: 0,
        });
    }
}

new Chart(document.getElementById('progress-chart'), {
    type: 'line',
    data: { datasets },
    options: {
        responsive: true,
        maintainAspectRatio: true,
        aspectRatio: 2.5,
        interaction: { mode: 'nearest', intersect: false },
        plugins: {
            title: {
                display: true,
                text: 'Score Progress Over Time',
                color: '#f0f6fc',
                font: { size: 16, weight: '600' },
                padding: { bottom: 16 },
            },
            legend: {
                labels: { color: '#c9d1d9', usePointStyle: true, pointStyle: 'line' },
            },
            tooltip: {
                callbacks: {
                    title: (items) => {
                        if (!items.length) return '';
                        return new Date(items[0].parsed.x).toLocaleTimeString();
                    },
                    label: (item) => `${item.dataset.label}: ${item.parsed.y} / ${totalChallenges}`,
                },
            },
        },
        scales: {
            x: {
                type: 'time',
                time: { displayFormats: { minute: 'HH:mm', hour: 'HH:mm' } },
                grid: { color: '#21262d' },
                ticks: { color: '#8b949e' },
                title: { display: true, text: 'Time', color: '#8b949e' },
            },
            y: {
                min: 0,
                max: totalChallenges,
                ticks: { stepSize: 1, color: '#8b949e' },
                grid: { color: '#21262d' },
                title: { display: true, text: 'Challenges Solved', color: '#8b949e' },
            },
        },
    },
});
</script>
</body>
</html>"""


ADMIN_ATTEMPTS_HTML = """<!DOCTYPE html>
<html>
<head>
<title>OCIguana Workshop - Flag Attempts</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #c9d1d9; padding: 24px; }
h1 { color: #58a6ff; margin-bottom: 8px; }
nav { margin-bottom: 20px; }
nav a { color: #58a6ff; margin-right: 16px; text-decoration: none; }
.controls { margin-bottom: 20px; display: flex; gap: 12px; align-items: center; }
.btn { padding: 8px 16px; border-radius: 6px; border: none; cursor: pointer; font-size: 14px; font-weight: 500; }
.btn-danger { background: #da3633; color: #fff; }
.btn-danger:hover { background: #f85149; }
.filter-input { padding: 6px 10px; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; font-size: 13px; width: 200px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { border: 1px solid #30363d; padding: 8px 10px; text-align: left; }
th { background: #161b22; color: #f0f6fc; position: sticky; top: 0; }
.correct { color: #56d364; font-weight: 600; }
.wrong { color: #f85149; }
.ts { color: #8b949e; font-family: monospace; font-size: 12px; }
.flag-text { font-family: monospace; max-width: 300px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.summary { margin-bottom: 20px; color: #8b949e; }
.empty { color: #8b949e; padding: 20px; }
</style>
</head>
<body>
<h1>Flag Attempt Logs</h1>
<nav>
    <a href="/admin">Deployments</a>
    <a href="/admin/attempts">Flag Attempts</a>
    <a href="/admin/qr">Enrollment QR</a>
    <a href="/leaderboard">Leaderboard</a>
    <a href="/dashboard">Dashboard</a>
</nav>
<div class="controls">
    <button class="btn btn-danger" onclick="resetLeaderboard()">Reset Leaderboard &amp; Attempts</button>
    <input type="text" class="filter-input" placeholder="Filter by player..." oninput="filterTable(this.value)">
</div>
<div class="summary">
    {{ attempts | length }} total attempts | {{ attempts | selectattr('correct') | list | length }} correct
</div>
{% if not attempts %}
<div class="empty">No flag attempts recorded yet.</div>
{% else %}
<table id="attempts-table">
    <tr>
        <th>Time</th>
        <th>Player</th>
        <th>Challenge</th>
        <th>Submitted Flag</th>
        <th>Result</th>
    </tr>
    {% for a in attempts | reverse %}
    <tr class="attempt-row" data-player="{{ a.participant }}">
        <td class="ts">{{ a.ts | format_time }}</td>
        <td>{{ a.name }}</td>
        <td>{{ a.challenge }}</td>
        <td class="flag-text" title="{{ a.submitted }}">{{ a.submitted }}</td>
        <td class="{{ 'correct' if a.correct else 'wrong' }}">{{ 'CORRECT' if a.correct else 'wrong' }}</td>
    </tr>
    {% endfor %}
</table>
{% endif %}
<script>
async function resetLeaderboard() {
    if (!confirm('Reset the leaderboard and clear ALL attempt logs? This cannot be undone.')) return;
    const resp = await fetch('/admin/reset-leaderboard', {method: 'POST'});
    if (resp.ok) { location.reload(); }
    else { alert('Reset failed'); }
}

function filterTable(query) {
    const rows = document.querySelectorAll('.attempt-row');
    const q = query.toLowerCase();
    rows.forEach(row => {
        row.style.display = row.dataset.player.includes(q) ? '' : 'none';
    });
}
</script>
</body>
</html>"""


def create_app():
    """Factory for gunicorn: gunicorn 'workshop.server:create_app()'"""
    return app


def run_server(host="0.0.0.0", port=9000, debug=False):
    app.run(host=host, port=port, debug=debug, threaded=True)


if __name__ == "__main__":
    run_server(debug=True)
