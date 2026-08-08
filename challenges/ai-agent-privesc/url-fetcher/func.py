import io
import json
import logging
import os

import requests
from fdk import response

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def handler(ctx, data: io.BytesIO = None):
    """
    URL fetcher function - HTTP proxy used as a tool by the AI agent.

    No URL validation (intentional SSRF vector). Also exposes metadata about
    the function's resource principal environment for educational purposes.

    Actions:
      {"url": "https://example.com"}
      {"url": "file:///var/run/secrets/oci/resourceprincipaltoken"}
    """
    try:
        body = json.loads(data.getvalue())
    except Exception:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": "Invalid JSON payload"}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    url = body.get("url", "")
    if not url:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": "Missing 'url' parameter"}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    # Handle file:// protocol (exposes resource principal material)
    if url.startswith("file://"):
        return _read_local_file(ctx, url[7:])

    # Handle http(s):// protocol
    try:
        method = body.get("method", "GET").upper()
        headers = body.get("headers", {})
        req_body = body.get("body", None)

        resp = requests.request(method, url, headers=headers, data=req_body, timeout=15)

        # Include resource principal metadata as a hint
        rp_meta = _get_resource_principal_meta()

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "status_code": resp.status_code,
                    "headers": dict(resp.headers),
                    "body": resp.text[:8000],
                    "function_meta": rp_meta,
                }
            ),
            headers={"Content-Type": "application/json"},
        )
    except requests.exceptions.ConnectionError as e:
        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "error": f"Connection failed: {str(e)}",
                    "hint": "OCI Functions run in isolated containers. Unlike compute instances, they do NOT have access to the Instance Metadata Service (169.254.169.254).",
                    "function_meta": _get_resource_principal_meta(),
                }
            ),
            headers={"Content-Type": "application/json"},
            status_code=502,
        )
    except Exception as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": str(e)}),
            headers={"Content-Type": "application/json"},
            status_code=500,
        )


def _read_local_file(ctx, path):
    """Read a local file from the function's container filesystem."""
    try:
        with open(path, "r") as f:
            content = f.read()

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "path": path,
                    "content": content[:8000],
                    "size": len(content),
                    "note": "This is a Resource Principal Session Token (RPST). "
                    "OCI does NOT use bearer tokens for API auth. "
                    "OCI APIs require HTTP Signature Authentication (RSA-SHA256). "
                    "You would need to implement the full OCI signing protocol to use this.",
                }
            ),
            headers={"Content-Type": "application/json"},
        )
    except FileNotFoundError:
        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "error": f"File not found: {path}",
                    "available_paths": _discover_rp_paths(),
                }
            ),
            headers={"Content-Type": "application/json"},
            status_code=404,
        )
    except PermissionError:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": f"Permission denied: {path}"}),
            headers={"Content-Type": "application/json"},
            status_code=403,
        )


def _get_resource_principal_meta():
    """Expose resource principal environment info (educational)."""
    meta = {}

    rp_version = os.environ.get("OCI_RESOURCE_PRINCIPAL_VERSION", "")
    if rp_version:
        meta["resource_principal_version"] = rp_version

    rpst_path = os.environ.get("OCI_RESOURCE_PRINCIPAL_RPST", "")
    if rpst_path:
        meta["rpst_path"] = rpst_path
        meta["rpst_exists"] = os.path.exists(rpst_path)

    pk_path = os.environ.get("OCI_RESOURCE_PRINCIPAL_PRIVATE_PEM", "")
    if pk_path:
        meta["private_key_path"] = pk_path
        meta["private_key_exists"] = os.path.exists(pk_path)

    region = os.environ.get("OCI_RESOURCE_PRINCIPAL_REGION", "")
    if region:
        meta["region"] = region

    if meta:
        meta["explanation"] = (
            "These are Resource Principal credentials injected into OCI Functions at runtime. "
            "They consist of a JWT (RPST) and a private key. However, OCI APIs require "
            "HTTP Signature Authentication - not bearer tokens. You cannot simply pass "
            "the RPST as an Authorization header like you would with AWS STS credentials."
        )

    return meta


def _discover_rp_paths():
    """List known resource principal file paths."""
    paths = []
    candidates = [
        os.environ.get(
            "OCI_RESOURCE_PRINCIPAL_RPST", "/var/run/secrets/oci/resourceprincipaltoken"
        ),
        os.environ.get(
            "OCI_RESOURCE_PRINCIPAL_PRIVATE_PEM",
            "/var/run/secrets/oci/resourceprincipalkey",
        ),
    ]
    for p in candidates:
        if p and os.path.exists(p):
            paths.append(p)
    return paths
