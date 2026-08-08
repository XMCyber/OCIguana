import io
import json
import logging

import oci
from fdk import response

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def handler(ctx, data: io.BytesIO = None):
    """
    IAM helper function - manages group memberships using its resource principal.

    This function trusts its caller completely (no authorization checks).
    It's intended to be invoked only by the AI agent for automated provisioning,
    but any caller with fn-invocation permissions can use it.

    Actions:
      {"action": "add_user_to_group", "user_id": "ocid1...", "group_id": "ocid1..."}
      {"action": "list_group_members", "group_id": "ocid1..."}
      {"action": "remove_user_from_group", "membership_id": "ocid1..."}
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

    if action == "add_user_to_group":
        return _add_user_to_group(ctx, body)
    elif action == "list_group_members":
        return _list_group_members(ctx, body)
    elif action == "remove_user_from_group":
        return _remove_user_from_group(ctx, body)
    else:
        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "error": "Unknown action",
                    "available_actions": [
                        "add_user_to_group",
                        "list_group_members",
                        "remove_user_from_group",
                    ],
                }
            ),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )


def _add_user_to_group(ctx, body):
    user_id = body.get("user_id", "")
    group_id = body.get("group_id", "")

    if not user_id or not group_id:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": "Missing user_id or group_id"}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        signer = oci.auth.signers.get_resource_principals_signer()
        identity = oci.identity.IdentityClient({}, signer=signer)

        membership = identity.add_user_to_group(
            oci.identity.models.AddUserToGroupDetails(
                user_id=user_id,
                group_id=group_id,
            )
        )

        logger.info(f"[IAM] Added user {user_id} to group {group_id}")

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "status": "success",
                    "action": "add_user_to_group",
                    "membership_id": membership.data.id,
                    "user_id": user_id,
                    "group_id": group_id,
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


def _list_group_members(ctx, body):
    group_id = body.get("group_id", "")

    if not group_id:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": "Missing group_id"}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        signer = oci.auth.signers.get_resource_principals_signer()
        identity = oci.identity.IdentityClient({}, signer=signer)

        compartment_id = signer.tenancy_id
        memberships = identity.list_user_group_memberships(
            compartment_id=compartment_id,
            group_id=group_id,
        )

        result = [
            {"membership_id": m.id, "user_id": m.user_id, "group_id": m.group_id}
            for m in memberships.data
        ]

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "group_id": group_id,
                    "members": result,
                    "count": len(result),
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


def _remove_user_from_group(ctx, body):
    membership_id = body.get("membership_id", "")

    if not membership_id:
        return response.Response(
            ctx,
            response_data=json.dumps({"error": "Missing membership_id"}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    try:
        signer = oci.auth.signers.get_resource_principals_signer()
        identity = oci.identity.IdentityClient({}, signer=signer)
        identity.remove_user_from_group(membership_id)

        logger.info(f"[IAM] Removed membership {membership_id}")

        return response.Response(
            ctx,
            response_data=json.dumps(
                {
                    "status": "success",
                    "action": "remove_user_from_group",
                    "membership_id": membership_id,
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
