"""OCI SDK client for managing tenancy-level resources from the deployer."""
from __future__ import annotations

import json
import os
from pathlib import Path

import oci

LOCAL_MODE = os.environ.get("OCIGUANA_LOCAL", "").lower() in ("1", "true", "yes")
REPO_ROOT = Path(__file__).resolve().parent.parent


def get_signer():
    """Return (config_dict, signer) for OCI SDK calls."""
    if LOCAL_MODE:
        config_file = REPO_ROOT / ".ociguana.json"
        profile = "DEFAULT"
        if config_file.exists():
            cfg = json.loads(config_file.read_text())
            profile = cfg.get("oci_profile", "DEFAULT")
        config = oci.config.from_file(profile_name=profile)
        return config, oci.signer.Signer(
            tenancy=config["tenancy"],
            user=config["user"],
            fingerprint=config["fingerprint"],
            private_key_file_location=config.get("key_file"),
            pass_phrase=config.get("pass_phrase"),
        )
    else:
        signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        config = {"tenancy": signer.tenancy_id, "region": os.environ.get("OCI_REGION", "")}
        return config, signer


def _get_identity_client():
    config, signer = get_signer()
    return oci.identity.IdentityClient(config=config, signer=signer)


def _get_tenancy_id():
    config, _ = get_signer()
    return config["tenancy"]


def ensure_compartment(parent_ocid: str, name: str, description: str = "") -> str:
    """Create compartment if it doesn't exist, return its OCID."""
    client = _get_identity_client()
    existing = client.list_compartments(
        parent_ocid, name=name, lifecycle_state="ACTIVE"
    ).data
    if existing:
        return existing[0].id
    resp = client.create_compartment(
        oci.identity.models.CreateCompartmentDetails(
            compartment_id=parent_ocid,
            name=name,
            description=description or f"OCIguana workshop compartment: {name}",
            enable_delete=True,
        )
    )
    oci.wait_until(client, client.get_compartment(resp.data.id), "lifecycle_state", "ACTIVE")
    return resp.data.id


def delete_compartment(compartment_ocid: str):
    """Delete a compartment."""
    client = _get_identity_client()
    client.delete_compartment(compartment_ocid)


def create_dynamic_group(name: str, matching_rule: str, description: str = "") -> str:
    """Create a dynamic group, return its OCID. Returns existing OCID if name already taken."""
    client = _get_identity_client()
    tenancy_id = _get_tenancy_id()
    existing = [
        dg for dg in client.list_dynamic_groups(tenancy_id).data
        if dg.name == name and dg.lifecycle_state == "ACTIVE"
    ]
    if existing:
        return existing[0].id
    resp = client.create_dynamic_group(
        oci.identity.models.CreateDynamicGroupDetails(
            compartment_id=tenancy_id,
            name=name,
            matching_rule=matching_rule,
            description=description or f"OCIguana workshop dynamic group: {name}",
        )
    )
    return resp.data.id


def update_dynamic_group(dynamic_group_ocid: str, matching_rule: str):
    """Update a dynamic group's matching rule."""
    client = _get_identity_client()
    client.update_dynamic_group(
        dynamic_group_ocid,
        oci.identity.models.UpdateDynamicGroupDetails(matching_rule=matching_rule),
    )


def delete_dynamic_group(name: str):
    """Delete a dynamic group by name (idempotent)."""
    client = _get_identity_client()
    tenancy_id = _get_tenancy_id()
    existing = [
        dg for dg in client.list_dynamic_groups(tenancy_id).data
        if dg.name == name and dg.lifecycle_state == "ACTIVE"
    ]
    if existing:
        client.delete_dynamic_group(existing[0].id)


def create_policy(compartment_ocid: str, name: str, statements: list[str], description: str = "") -> str:
    """Create a policy, return its OCID. Returns existing OCID if name already taken."""
    client = _get_identity_client()
    existing = [
        p for p in client.list_policies(compartment_ocid).data
        if p.name == name and p.lifecycle_state == "ACTIVE"
    ]
    if existing:
        return existing[0].id
    resp = client.create_policy(
        oci.identity.models.CreatePolicyDetails(
            compartment_id=compartment_ocid,
            name=name,
            statements=statements,
            description=description or f"OCIguana workshop policy: {name}",
        )
    )
    return resp.data.id


def delete_policy(compartment_ocid: str, name: str):
    """Delete a policy by name (idempotent)."""
    client = _get_identity_client()
    existing = [
        p for p in client.list_policies(compartment_ocid).data
        if p.name == name and p.lifecycle_state == "ACTIVE"
    ]
    if existing:
        client.delete_policy(existing[0].id)


def create_group(name: str, description: str = "") -> str:
    """Create a group, return its OCID. Returns existing OCID if name taken."""
    client = _get_identity_client()
    tenancy_id = _get_tenancy_id()
    existing = [
        g for g in client.list_groups(tenancy_id).data
        if g.name == name and g.lifecycle_state == "ACTIVE"
    ]
    if existing:
        return existing[0].id
    resp = client.create_group(
        oci.identity.models.CreateGroupDetails(
            compartment_id=tenancy_id,
            name=name,
            description=description or f"OCIguana workshop group: {name}",
        )
    )
    return resp.data.id


def delete_group(name: str):
    """Delete a group by name (idempotent)."""
    client = _get_identity_client()
    tenancy_id = _get_tenancy_id()
    existing = [
        g for g in client.list_groups(tenancy_id).data
        if g.name == name and g.lifecycle_state == "ACTIVE"
    ]
    if existing:
        client.delete_group(existing[0].id)


def create_user(name: str, description: str = "") -> str:
    """Create a user, return its OCID. Returns existing OCID if name taken."""
    client = _get_identity_client()
    tenancy_id = _get_tenancy_id()
    existing = [
        u for u in client.list_users(tenancy_id).data
        if u.name == name and u.lifecycle_state == "ACTIVE"
    ]
    if existing:
        return existing[0].id
    resp = client.create_user(
        oci.identity.models.CreateUserDetails(
            compartment_id=tenancy_id,
            name=name,
            description=description or f"OCIguana workshop user: {name}",
        )
    )
    return resp.data.id


def delete_user(name: str):
    """Delete a user by name (idempotent). Removes from all groups and deletes API keys first."""
    client = _get_identity_client()
    tenancy_id = _get_tenancy_id()
    existing = [
        u for u in client.list_users(tenancy_id).data
        if u.name == name and u.lifecycle_state == "ACTIVE"
    ]
    if not existing:
        return
    user_ocid = existing[0].id
    memberships = client.list_user_group_memberships(tenancy_id, user_id=user_ocid).data
    for m in memberships:
        client.remove_user_from_group(m.id)
    api_keys = client.list_api_keys(user_ocid).data
    for key in api_keys:
        client.delete_api_key(user_ocid, key.fingerprint)
    client.delete_user(user_ocid)


def add_user_to_group(user_ocid: str, group_ocid: str) -> str:
    """Add a user to a group (idempotent)."""
    client = _get_identity_client()
    tenancy_id = _get_tenancy_id()
    existing = client.list_user_group_memberships(
        tenancy_id, user_id=user_ocid, group_id=group_ocid
    ).data
    if existing:
        return existing[0].id
    resp = client.add_user_to_group(
        oci.identity.models.AddUserToGroupDetails(
            user_id=user_ocid, group_id=group_ocid
        )
    )
    return resp.data.id


def upload_api_key(user_ocid: str, public_key_pem: str) -> str:
    """Upload an API key for a user, return the fingerprint."""
    client = _get_identity_client()
    resp = client.upload_api_key(
        user_ocid,
        oci.identity.models.CreateApiKeyDetails(key=public_key_pem),
    )
    return resp.data.fingerprint
