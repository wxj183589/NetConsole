"""Read the original MR radio cycle evidence for a Ground resident plan."""

from hashlib import sha256

from netconsole.backend.v2_product_runtime_mr_mesh_recovery import require_mr_radio_cycle_raw
from netconsole.core.v2_unattended_plan_contract import MR_RADIO_PLAN_FIELD, validate_unattended_mr_radio_targets
from netconsole.repositories.v2_mr_runtime_dispatch_origins import require_mr_radio_cycle_terminal


MR_RADIO_CYCLE_FIELD = "mr_radio_cycle_id"


def read_radio_cycle_evidence(runtime, site, root, **scope):
    evidence = require_mr_radio_cycle_terminal(site, **scope)
    for item, origin in evidence:
        require_mr_radio_cycle_raw(runtime, site, root, item, origin)
    return tuple(item for item, _ in evidence)


def require_resident_mr_radio_terminal(runtime, site, root, owner, claim):
    """Verify the cycle of the protected launch claim before activation or replacement."""
    from netconsole.backend.v2_product_runtime_resident_plan import _canonical

    pending = {"START_PENDING", "RECOVERY_CLAIM"}
    if (claim["action"] not in pending or owner["action"] not in pending | {"ACTIVE", "STOP_REQUESTED"}
            or (owner["action"] in pending and owner != claim)
            or owner["site_id"] != str(site.site_id)
            or any(owner[key] != claim[key] for key in (
                "site_id", "launch_id", "source_id", "generation_id", "plan", MR_RADIO_CYCLE_FIELD,
            ))
            or owner.get("plan_generation", 1) != claim.get("plan_generation", 1)):
        raise PermissionError("resident MR radio owner differs from its original plan claim")
    target, = validate_unattended_mr_radio_targets(owner["plan"][MR_RADIO_PLAN_FIELD])
    evidence = read_radio_cycle_evidence(
        runtime, site, root, launch_id=owner["launch_id"], cycle_id=owner[MR_RADIO_CYCLE_FIELD],
        source_id=owner["source_id"], generation_id=owner["generation_id"], period_seconds=owner["plan"]["period_seconds"],
        resident_plan_sha256=sha256(_canonical(claim)).hexdigest(), **target,
    )
    if owner["action"] in pending and evidence:
        raise PermissionError("an unactivated resident MR radio claim has an original round")
    return evidence
