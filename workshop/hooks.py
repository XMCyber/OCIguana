"""Deployer hooks for managing tenancy-level OCI resources per challenge.

These resources (dynamic groups, users, groups, tenancy-scoped policies) cannot
be created inside a compartment by OCI design, so the deployer manages them
via OCI SDK before/after Terraform runs.
"""

from . import oci_client


def _resource_prefix(participant: str, challenge_suffix: str) -> str:
    return f"ociguana-ws-{participant}-{challenge_suffix}"


def pre_deploy(participant: str, challenge: str, participant_compartment_ocid: str) -> dict:
    """Create tenancy-level resources needed before Terraform apply.

    Returns a dict of resource OCIDs/names to pass as Terraform variables.
    """
    handler = _PRE_DEPLOY_HANDLERS.get(challenge)
    if handler:
        return handler(participant, participant_compartment_ocid)
    return {}


def post_deploy(participant: str, challenge: str, terraform_outputs: dict) -> None:
    """Update tenancy-level resources after Terraform apply (e.g., refine dynamic group matching rules)."""
    handler = _POST_DEPLOY_HANDLERS.get(challenge)
    if handler:
        handler(participant, terraform_outputs)


def post_destroy(participant: str, challenge: str) -> None:
    """Clean up tenancy-level resources after Terraform destroy."""
    handler = _POST_DESTROY_HANDLERS.get(challenge)
    if handler:
        handler(participant)


# ---------------------------------------------------------------------------
# ssrf-petting-zoo
# ---------------------------------------------------------------------------

def _ssrf_pre_deploy(participant: str, compartment_ocid: str) -> dict:
    prefix = _resource_prefix(participant, "petting-zoo")
    dg_name = f"{prefix}-dg"
    dg_ocid = oci_client.create_dynamic_group(
        dg_name,
        f"ALL {{instance.compartment.id = '{compartment_ocid}'}}",
        "SSRF petting zoo instance dynamic group",
    )
    return {"dynamic_group_name": dg_name, "dynamic_group_ocid": dg_ocid}


def _ssrf_post_deploy(participant: str, outputs: dict) -> None:
    prefix = _resource_prefix(participant, "petting-zoo")
    dg_name = f"{prefix}-dg"
    instance_ocid = outputs.get("instance_ocid", "")
    if instance_ocid:
        config, _ = oci_client.get_signer()
        tenancy_id = config["tenancy"]
        client = oci_client._get_identity_client()
        existing = [
            dg for dg in client.list_dynamic_groups(tenancy_id).data
            if dg.name == dg_name and dg.lifecycle_state == "ACTIVE"
        ]
        if existing:
            oci_client.update_dynamic_group(
                existing[0].id,
                f"instance.id = '{instance_ocid}'",
            )


def _ssrf_post_destroy(participant: str) -> None:
    prefix = _resource_prefix(participant, "petting-zoo")
    oci_client.delete_dynamic_group(f"{prefix}-dg")


# ---------------------------------------------------------------------------
# tag-to-dynamic-group
# ---------------------------------------------------------------------------

def _tag_pre_deploy(participant: str, compartment_ocid: str) -> dict:
    prefix = _resource_prefix(participant, "tag")
    dev_dg = f"{prefix}-dev-dg"
    prod_dg = f"{prefix}-prod-dg"
    # Placeholder rules — updated post-deploy once tag namespace is known
    dev_ocid = oci_client.create_dynamic_group(
        dev_dg,
        f"ALL {{instance.compartment.id = '{compartment_ocid}'}}",
        "Tag privesc - dev dynamic group",
    )
    prod_ocid = oci_client.create_dynamic_group(
        prod_dg,
        f"ALL {{instance.compartment.id = '{compartment_ocid}'}}",
        "Tag privesc - prod dynamic group",
    )
    return {
        "dynamic_group_dev_name": dev_dg,
        "dynamic_group_dev_ocid": dev_ocid,
        "dynamic_group_prod_name": prod_dg,
        "dynamic_group_prod_ocid": prod_ocid,
    }


def _tag_post_deploy(participant: str, outputs: dict) -> None:
    prefix = _resource_prefix(participant, "tag")
    dev_dg = f"{prefix}-dev-dg"
    prod_dg = f"{prefix}-prod-dg"
    compartment_ocid = outputs.get("compartment_ocid", "")
    tag_namespace_name = outputs.get("tag_namespace_name", "")
    if not compartment_ocid or not tag_namespace_name:
        return

    config, _ = oci_client.get_signer()
    tenancy_id = config["tenancy"]
    client = oci_client._get_identity_client()

    for dg_name, tag_value in [(dev_dg, "dev"), (prod_dg, "prod")]:
        existing = [
            dg for dg in client.list_dynamic_groups(tenancy_id).data
            if dg.name == dg_name and dg.lifecycle_state == "ACTIVE"
        ]
        if existing:
            rule = f"all {{instance.compartment.id = '{compartment_ocid}', tag.{tag_namespace_name}.Environment.value = '{tag_value}'}}"
            oci_client.update_dynamic_group(existing[0].id, rule)


def _tag_post_destroy(participant: str) -> None:
    prefix = _resource_prefix(participant, "tag")
    oci_client.delete_dynamic_group(f"{prefix}-dev-dg")
    oci_client.delete_dynamic_group(f"{prefix}-prod-dg")


# ---------------------------------------------------------------------------
# vault-hopper
# ---------------------------------------------------------------------------

def _vault_pre_deploy(participant: str, compartment_ocid: str) -> dict:
    prefix = _resource_prefix(participant, "fn")
    fn_dg = f"{prefix}-dg"
    user_name = f"ociguana-ws-{participant}-fn-attacker"
    group_name = f"ociguana-ws-{participant}-fn-users"

    fn_dg_ocid = oci_client.create_dynamic_group(
        fn_dg,
        f"ALL {{resource.type = 'fnfunc', resource.compartment.id = '{compartment_ocid}'}}",
        "Vault hopper functions dynamic group",
    )
    user_ocid = oci_client.create_user(user_name, "Vault hopper attacker user")
    group_ocid = oci_client.create_group(group_name, "Vault hopper attacker group")
    oci_client.add_user_to_group(user_ocid, group_ocid)

    # Tenancy-scoped policy for attacker reconnaissance
    config, _ = oci_client.get_signer()
    tenancy_id = config["tenancy"]
    policy_name = f"ociguana-ws-{participant}-fn-recon-policy"
    oci_client.create_policy(
        tenancy_id,
        policy_name,
        [
            f"allow group {group_name} to read dynamic-groups in tenancy where target.dynamic-group.name = '{fn_dg}'",
            f"allow group {group_name} to inspect compartments in compartment id {compartment_ocid}",
        ],
        "Vault hopper attacker reconnaissance policy",
    )

    return {
        "dynamic_group_name": fn_dg,
        "dynamic_group_ocid": fn_dg_ocid,
        "attacker_user_ocid": user_ocid,
        "attacker_user_name": user_name,
        "attacker_group_name": group_name,
        "attacker_group_ocid": group_ocid,
    }


def _vault_post_deploy(participant: str, outputs: dict) -> None:
    # _vault_pre_deploy's matching rule is scoped to the workshop ceiling
    # compartment (the real "app" compartment doesn't exist yet at that
    # point) -- every participant's fn_dg ends up with the *same* broad
    # rule. Confirmed live (2026-08-01) that this causes real, non-transient
    # resource-principal resolution failures for other participants' functions
    # once more than one dynamic group shares an identical broad matching
    # rule: not just a slow-propagation race, functions kept failing after
    # 25+ minutes until each dynamic group's rule was narrowed to its own
    # function's exact compartment. Narrow it here now that Terraform has
    # created the real app compartment.
    prefix = _resource_prefix(participant, "fn")
    fn_dg = f"{prefix}-dg"
    app_compartment_ocid = outputs.get("app_compartment_ocid", "")
    if app_compartment_ocid:
        config, _ = oci_client.get_signer()
        tenancy_id = config["tenancy"]
        client = oci_client._get_identity_client()
        existing = [
            dg for dg in client.list_dynamic_groups(tenancy_id).data
            if dg.name == fn_dg and dg.lifecycle_state == "ACTIVE"
        ]
        if existing:
            oci_client.update_dynamic_group(
                existing[0].id,
                f"ALL {{resource.type = 'fnfunc', resource.compartment.id = '{app_compartment_ocid}'}}",
            )


def _vault_post_destroy(participant: str) -> None:
    prefix = _resource_prefix(participant, "fn")
    config, _ = oci_client.get_signer()
    tenancy_id = config["tenancy"]

    oci_client.delete_dynamic_group(f"{prefix}-dg")
    oci_client.delete_user(f"ociguana-ws-{participant}-fn-attacker")
    oci_client.delete_group(f"ociguana-ws-{participant}-fn-users")
    oci_client.delete_policy(tenancy_id, f"ociguana-ws-{participant}-fn-recon-policy")


# ---------------------------------------------------------------------------
# ai-agent-privesc
# ---------------------------------------------------------------------------

def _agent_pre_deploy(participant: str, compartment_ocid: str) -> dict:
    prefix = _resource_prefix(participant, "agent")
    fn_dg = f"{prefix}-functions-dg"
    webapp_dg = f"{prefix}-webapp-dg"
    user_name = f"ociguana-ws-{participant}-agent-attacker"
    attacker_group = f"ociguana-ws-{participant}-agent-users"
    admins_group = f"ociguana-ws-{participant}-agent-admins"

    fn_dg_ocid = oci_client.create_dynamic_group(
        fn_dg,
        f"ALL {{resource.type = 'fnfunc', resource.compartment.id = '{compartment_ocid}'}}",
        "AI agent functions dynamic group",
    )
    webapp_dg_ocid = oci_client.create_dynamic_group(
        webapp_dg,
        f"ALL {{instance.compartment.id = '{compartment_ocid}'}}",
        "AI agent webapp dynamic group",
    )
    user_ocid = oci_client.create_user(user_name, "AI agent attacker user")
    attacker_group_ocid = oci_client.create_group(attacker_group, "AI agent attacker group")
    admins_group_ocid = oci_client.create_group(admins_group, "AI agent admins group")
    oci_client.add_user_to_group(user_ocid, attacker_group_ocid)

    # Tenancy-scoped policies
    config, _ = oci_client.get_signer()
    tenancy_id = config["tenancy"]

    # Functions can manage group membership (the attack vector)
    oci_client.create_policy(
        tenancy_id,
        f"ociguana-ws-{participant}-agent-fn-iam-policy",
        [f"allow dynamic-group {fn_dg} to manage group-membership in tenancy where target.group.name = /ociguana-ws-{participant}-agent-*/"],
        "AI agent functions IAM policy (scoped to participant groups)",
    )

    # Attacker reconnaissance
    oci_client.create_policy(
        tenancy_id,
        f"ociguana-ws-{participant}-agent-recon-policy",
        [
            f"allow group {attacker_group} to inspect groups in tenancy where target.group.name = '{admins_group}'",
            f"allow group {attacker_group} to read dynamic-groups in tenancy where target.dynamic-group.name = /ociguana-ws-{participant}-agent-*/",
        ],
        "AI agent attacker reconnaissance policy",
    )

    return {
        "dynamic_group_functions_name": fn_dg,
        "dynamic_group_functions_ocid": fn_dg_ocid,
        "dynamic_group_webapp_name": webapp_dg,
        "dynamic_group_webapp_ocid": webapp_dg_ocid,
        "attacker_user_ocid": user_ocid,
        "attacker_user_name": user_name,
        "attacker_group_name": attacker_group,
        "attacker_group_ocid": attacker_group_ocid,
        "admins_group_name": admins_group,
        "admins_group_ocid": admins_group_ocid,
    }


def _agent_post_deploy(participant: str, outputs: dict) -> None:
    prefix = _resource_prefix(participant, "agent")
    webapp_dg = f"{prefix}-webapp-dg"
    instance_ocid = outputs.get("instance_ocid", "")
    if instance_ocid:
        config, _ = oci_client.get_signer()
        tenancy_id = config["tenancy"]
        client = oci_client._get_identity_client()
        existing = [
            dg for dg in client.list_dynamic_groups(tenancy_id).data
            if dg.name == webapp_dg and dg.lifecycle_state == "ACTIVE"
        ]
        if existing:
            oci_client.update_dynamic_group(
                existing[0].id,
                f"instance.id = '{instance_ocid}'",
            )


def _agent_post_destroy(participant: str) -> None:
    prefix = _resource_prefix(participant, "agent")
    config, _ = oci_client.get_signer()
    tenancy_id = config["tenancy"]

    oci_client.delete_dynamic_group(f"{prefix}-functions-dg")
    oci_client.delete_dynamic_group(f"{prefix}-webapp-dg")
    oci_client.delete_user(f"ociguana-ws-{participant}-agent-attacker")
    oci_client.delete_group(f"ociguana-ws-{participant}-agent-users")
    oci_client.delete_group(f"ociguana-ws-{participant}-agent-admins")
    oci_client.delete_policy(tenancy_id, f"ociguana-ws-{participant}-agent-fn-iam-policy")
    oci_client.delete_policy(tenancy_id, f"ociguana-ws-{participant}-agent-recon-policy")


# ---------------------------------------------------------------------------
# Handler registries
# ---------------------------------------------------------------------------

_PRE_DEPLOY_HANDLERS = {
    "ssrf-petting-zoo": _ssrf_pre_deploy,
    "tag-to-dynamic-group": _tag_pre_deploy,
    "vault-hopper": _vault_pre_deploy,
    "ai-agent-privesc": _agent_pre_deploy,
}

_POST_DEPLOY_HANDLERS = {
    "ssrf-petting-zoo": _ssrf_post_deploy,
    "tag-to-dynamic-group": _tag_post_deploy,
    "vault-hopper": _vault_post_deploy,
    "ai-agent-privesc": _agent_post_deploy,
}

_POST_DESTROY_HANDLERS = {
    "ssrf-petting-zoo": _ssrf_post_destroy,
    "tag-to-dynamic-group": _tag_post_destroy,
    "vault-hopper": _vault_post_destroy,
    "ai-agent-privesc": _agent_post_destroy,
}
