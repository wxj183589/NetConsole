"""Resolve effective engineering attributes for collected switch interfaces."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from netconsole.utils.interface_normalize import normalize_interface_name

_PHASES = {"phase_1", "phase_2", "phase_3", "other", "unspecified"}
_DEBUGGING = {"included", "excluded", "unspecified"}


def normalize_override(value: object, allowed: set[str]) -> str | None:
    if value is None:
        return None
    text = str(value).strip().casefold()
    return text if text in allowed else None


def resolve_interface_engineering_scope(
    *,
    device_project_phase: object,
    device_debugging_status: object,
    device_collect_enabled: object,
    override: Mapping[str, Any] | None = None,
) -> dict[str, object]:
    """Return field-level effective values and whether each value is inherited.

    The returned values are projections only.  Collection facts remain owned by
    ``device_interfaces`` and the override row contains only engineering intent.
    """

    row = override or {}
    phase_override = normalize_override(row.get("project_phase_override"), _PHASES)
    debugging_override = normalize_override(row.get("debugging_status_override"), _DEBUGGING)
    collect_override = row.get("collect_enabled_override")
    if collect_override is not None:
        collect_override = bool(int(collect_override))
    phase = phase_override or str(device_project_phase or "unspecified").strip().casefold()
    if phase not in _PHASES:
        phase = "unspecified"
    debugging = debugging_override or str(device_debugging_status or "unspecified").strip().casefold()
    if debugging not in _DEBUGGING:
        debugging = "unspecified"
    collect_enabled = bool(device_collect_enabled)
    if collect_override is not None:
        collect_enabled = collect_override
    return {
        "project_phase": phase,
        "debugging_status": debugging,
        "collect_enabled": collect_enabled,
        "project_phase_source": "custom" if phase_override is not None else "inherited",
        "debugging_status_source": "custom" if debugging_override is not None else "inherited",
        "collect_enabled_source": "custom" if collect_override is not None else "inherited",
        "reason": str(row.get("reason") or ""),
        "updated_by": str(row.get("updated_by") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def annotate_interface_rows(
    rows: list[dict[str, object | None]],
    *,
    device_project_phase: object,
    device_debugging_status: object,
    device_collect_enabled: object,
    overrides: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, object | None]]:
    result: list[dict[str, object | None]] = []
    for row in rows:
        interface_key = normalize_interface_name(row.get("interface_name") or "").casefold()
        scope = resolve_interface_engineering_scope(
            device_project_phase=device_project_phase,
            device_debugging_status=device_debugging_status,
            device_collect_enabled=device_collect_enabled,
            override=(overrides or {}).get(interface_key),
        )
        result.append({**row, "engineering_scope": scope})
    return result
