from dataclasses import replace
from uuid import UUID

import pytest

from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding, TargetRole
from netconsole.core.v2_identity_mapping import (
    BindingStatus,
    EndpointBinding,
    PhysicalEvidence,
    Validity,
    local_key_index,
    resolve_registered_endpoint,
)


def uid(n):
    return str(UUID(int=n))


def original():
    return EndpointBinding(
        DeviceKey(uid(1), uid(2)), uid(3), uid(4), TargetRole.PRIMARY,
        "192.0.2.3", Validity(100, 200), uid(5),
    )


def check(bindings, t, **kwargs):
    args = dict(site_id=uid(1), issuer_id=uid(3), target_id=uid(4),
                role=TargetRole.PRIMARY, address="192.0.2.3", explicit_utc_ms=t)
    return resolve_registered_endpoint(bindings, **(args | kwargs))


def test_ip_reuse_and_device_replacement_do_not_rewrite_history():
    first = original()
    replacement = replace(first, device=DeviceKey(uid(1), uid(12)), validity=Validity(200, None), evidence_id=uid(10))
    assert check([first, replacement], 199).binding == first
    assert check([first, replacement], 200).binding == replacement
    assert check([first, replacement], None).status is BindingStatus.UNKNOWN


def test_roles_and_sites_stay_independent_even_at_same_address():
    first = original()
    backup = replace(first, role=TargetRole.BACKUP, target_id=uid(14), evidence_id=uid(15))
    assert check([first, backup], 120).binding == first
    assert check([first, backup], 120, role=TargetRole.BACKUP).status is BindingStatus.UNKNOWN
    assert check([first, backup], 120, role=TargetRole.BACKUP, target_id=uid(14)).binding == backup
    assert check([first], 120, site_id=uid(7)).status is BindingStatus.UNKNOWN
    assert check([first], 120, issuer_id=uid(7)).status is BindingStatus.UNKNOWN


def test_overlap_unknown_time_and_wrong_address_never_invent_device():
    first = original()
    competing = replace(first, device=DeviceKey(uid(1), uid(7)), evidence_id=uid(9))
    assert check([first, competing], 120).status is BindingStatus.CONFLICT
    assert check([first], 120, address="192.0.2.4").status is BindingStatus.CONFLICT
    assert check([first], 201).status is BindingStatus.UNKNOWN
    assert check([first], None).binding is None


def test_conflicting_and_independent_local_integer_ids():
    a = LocalDeviceBinding(uid(3), 1, DeviceKey(uid(1), uid(2)), uid(4), "static")
    b = replace(a, authority_id=uid(7), device=DeviceKey(uid(1), uid(5)))
    assert len(local_key_index([a, a, b])) == 2
    with pytest.raises(ValueError, match="conflict"):
        local_key_index([a, replace(a, device=b.device)])


def test_ap_radio_chassis_namespaces_are_not_equated():
    radio = PhysicalEvidence(uid(1), "radio.bssid", "00:00:5e:00:53:00", Validity(1, 2))
    chassis = replace(radio, namespace="device.chassis")
    assert radio.normalized_value == chassis.normalized_value and radio != chassis
