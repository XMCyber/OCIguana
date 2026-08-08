import io
import json
import logging
import base64
import requests

import oci
from fdk import response

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def handler(ctx, data: io.BytesIO = None):
    """
    A data processing function that proxies various OCI service operations.

    Accepts JSON payload:
      { "action": "fetch_url", "url": "https://..." }
      { "action": "read_object", "namespace": "...", "bucket": "...", "object": "..." }
      { "action": "list_buckets", "compartment_id": "..." }
      { "action": "kms_encrypt", "plaintext": "...", "key_id": "...", "crypto_endpoint": "..." }
      { "action": "kms_decrypt", "ciphertext": "...", "key_id": "...", "crypto_endpoint": "..." }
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

    action = body.get("action", "")

    if action == "fetch_url":
        return _fetch_url(ctx, body)
    elif action == "read_object":
        return _read_object(ctx, body)
    elif action == "list_buckets":
        return _list_buckets(ctx, body)
    elif action == "kms_encrypt":
        return _kms_encrypt(ctx, body)
    elif action == "kms_decrypt":
        return _kms_decrypt(ctx, body)
    else:
        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "error": "Unknown action",
                    "available_actions": [
                        "fetch_url",
                        "read_object",
                        "list_buckets",
                        "kms_encrypt",
                        "kms_decrypt",
                    ],
                }
            ),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )


def _fetch_url(ctx, body):
    url = body.get("url", "")
    if not url:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": "Missing 'url' parameter"}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        resp = requests.get(url, timeout=10)
        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "status_code": resp.status_code,
                    "body": resp.text[:4000],
                }
            ),
            headers={"Content-Type": "application/json"},
        )
    except Exception as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": str(e)}),
            headers={"Content-Type": "application/json"},
            status_code=500,
        )


def _read_object(ctx, body):
    """Read an object from Object Storage using the function's resource principal."""
    ns = body.get("namespace", "")
    bucket = body.get("bucket", "")
    obj_name = body.get("object", "")

    if not all([ns, bucket, obj_name]):
        return response.Response(
            ctx,
            response_data=json.dumps(
                {"error": "Missing required parameters: namespace, bucket, object"}
            ),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        signer = oci.auth.signers.get_resource_principals_signer()
        client = oci.object_storage.ObjectStorageClient({}, signer=signer)
        obj = client.get_object(ns, bucket, obj_name)
        content = obj.data.text

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "namespace": ns,
                    "bucket": bucket,
                    "object": obj_name,
                    "content": content,
                }
            ),
            headers={"Content-Type": "application/json"},
        )
    except oci.exceptions.ServiceError as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": f"OCI API error: {e.message}"}),
            headers={"Content-Type": "application/json"},
            status_code=e.status,
        )
    except Exception as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": str(e)}),
            headers={"Content-Type": "application/json"},
            status_code=500,
        )


def _list_buckets(ctx, body):
    """List buckets in a given compartment using the function's resource principal."""
    compartment_id = body.get("compartment_id", "")
    if not compartment_id:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": "Missing 'compartment_id' parameter"}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        signer = oci.auth.signers.get_resource_principals_signer()
        client = oci.object_storage.ObjectStorageClient({}, signer=signer)
        ns_resp = client.get_namespace(compartment_id=compartment_id)
        ns = ns_resp.data
        buckets = client.list_buckets(ns, compartment_id)

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "namespace": ns,
                    "compartment_id": compartment_id,
                    "buckets": [b.name for b in buckets.data],
                }
            ),
            headers={"Content-Type": "application/json"},
        )
    except oci.exceptions.ServiceError as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": f"OCI API error: {e.message}"}),
            headers={"Content-Type": "application/json"},
            status_code=e.status,
        )
    except Exception as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": str(e)}),
            headers={"Content-Type": "application/json"},
            status_code=500,
        )


def _kms_encrypt(ctx, body):
    """Encrypt plaintext using a KMS key via the function's resource principal."""
    plaintext = body.get("plaintext", "")
    key_id = body.get("key_id", "")
    crypto_endpoint = body.get("crypto_endpoint", "")

    if not all([plaintext, key_id, crypto_endpoint]):
        return response.Response(
            ctx,
            response_data=json.dumps(
                {"error": "Missing required parameters: plaintext, key_id, crypto_endpoint"}
            ),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        signer = oci.auth.signers.get_resource_principals_signer()
        client = oci.key_management.KmsCryptoClient(
            {}, signer=signer, service_endpoint=crypto_endpoint
        )

        plaintext_b64 = base64.b64encode(plaintext.encode("utf-8")).decode("utf-8")

        result = client.encrypt(
            oci.key_management.models.EncryptDataDetails(
                key_id=key_id,
                plaintext=plaintext_b64,
            )
        )

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "ciphertext": result.data.ciphertext,
                    "key_id": key_id,
                    "encryption_algorithm": result.data.encryption_algorithm,
                }
            ),
            headers={"Content-Type": "application/json"},
        )
    except oci.exceptions.ServiceError as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": f"OCI API error: {e.message}"}),
            headers={"Content-Type": "application/json"},
            status_code=e.status,
        )
    except Exception as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": str(e)}),
            headers={"Content-Type": "application/json"},
            status_code=500,
        )


def _kms_decrypt(ctx, body):
    """Decrypt ciphertext using a KMS key via the function's resource principal."""
    ciphertext = body.get("ciphertext", "")
    key_id = body.get("key_id", "")
    crypto_endpoint = body.get("crypto_endpoint", "")

    if not all([ciphertext, key_id, crypto_endpoint]):
        return response.Response(
            ctx,
            response_data=json.dumps(
                {"error": "Missing required parameters: ciphertext, key_id, crypto_endpoint"}
            ),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        signer = oci.auth.signers.get_resource_principals_signer()
        client = oci.key_management.KmsCryptoClient(
            {}, signer=signer, service_endpoint=crypto_endpoint
        )

        result = client.decrypt(
            oci.key_management.models.DecryptDataDetails(
                ciphertext=ciphertext,
                key_id=key_id,
            )
        )

        plaintext = base64.b64decode(result.data.plaintext).decode("utf-8")

        return response.Response(
            ctx,
            response_data=json.dumps({"plaintext": plaintext}),
            headers={"Content-Type": "application/json"},
        )
    except oci.exceptions.ServiceError as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": f"OCI API error: {e.message}"}),
            headers={"Content-Type": "application/json"},
            status_code=e.status,
        )
    except Exception as e:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": str(e)}),
            headers={"Content-Type": "application/json"},
            status_code=500,
        )
