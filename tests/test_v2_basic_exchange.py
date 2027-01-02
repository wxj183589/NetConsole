from dataclasses import replace
from uuid import UUID

import pytest

from netconsole.core.v2_basic_exchange import Decision, FoundationEntity, HostChange, preview_host_change
from netconsole.core.v2_identity_contract import DeviceKey


def uid(n):
    return str(UUID(int=n))


def entity():
    return FoundationEntity(DeviceKey(uid(1), uid(2)), uid(3), (("name", "A"), ("port", 1)))


def run(base, local, author=None, tombstone=False, **override):
    key = (base or local or author).key
    incoming = HostChange(key, uid(3), 4, 5, author, tombstone)
    c = dict(expected_site=uid(1), expected_authority=uid(3), accepted_revision=4,
             base=base, current=local, incoming=incoming)
    return preview_host_change(**(c | override))


def test_omitted_device_and_omitted_fields_keep_local_history_and_edit():
    a = entity()
    local = replace(a, fields=(("alias", "local note"), *a.fields))
    assert run(a, local).result is local
    preview = run(a, local, replace(a, fields=(("port", 2),)))
    assert preview.status is Decision.APPLY
    assert dict(preview.result.fields) == {"alias": "local note", "name": "A", "port": 2}


def test_independent_local_and_host_edits_merge_and_explicit_null_is_not_omission():
    a = entity()
    local = replace(a, fields=(("name", "onboard"), ("port", 1)))
    host = replace(a, fields=(("name", "A"), ("port", None)))
    assert dict(run(a, local, host).result.fields) == {"name": "onboard", "port": None}


def test_conflict_prevents_partial_updates_and_reports_field_without_value():
    a = entity()
    local = replace(a, fields=(("name", "local"), ("port", 1)))
    host = replace(a, fields=(("name", "host"), ("port", 2)))
    r = run(a, local, host)
    assert r.status is Decision.CONFLICT and r.result is local and r.conflicts == ("name",)


def test_tombstone_retains_references_and_local_edits_require_review():
    a = entity()
    r = run(a, a, tombstone=True)
    assert r.status is Decision.APPLY and r.result.retired and r.result.fields == a.fields
    assert run(a, r.result, tombstone=True).status is Decision.UNCHANGED
    b = replace(a, fields=(("name", "local"), ("port", 1)))
    assert run(a, b, tombstone=True).conflicts == ("tombstone_local_change",)


def test_from_machine_new_entities_not_cleared_or_taken_over():
    a = entity()
    local = replace(a, owner_id=uid(4))
    assert run(None, local).result is local
    assert run(None, local, a).conflicts == ("authority_collision",)
    assert run(None, local, tombstone=True).status is Decision.CONFLICT


@pytest.mark.parametrize("override", [{"expected_site": uid(6)}, {"accepted_revision": 3},
                                       {"expected_authority": uid(8)}])
def test_wrong_site_authority_or_base_revision_rejects(override):
    a = entity()
    with pytest.raises(ValueError, match="wrong"):
        run(a, a, a, **override)


def test_boolean_change_is_not_equal_to_integer():
    a = entity()
    host = replace(a, fields=(("name", "A"), ("port", True)))
    r = run(a, a, host)
    assert r.status is Decision.APPLY and dict(r.result.fields)["port"] is True


def test_true_and_one_disagree_for_tombstone_review():
    a = entity()
    local = replace(a, fields=(("name", "A"), ("port", True)))
    assert run(a, local, tombstone=True).conflicts == ("tombstone_local_change",)


def test_foundation_package_pin_retry_and_same_revision_conflict():
    from netconsole.core.v2_basic_exchange import FoundationManifest, foundation_manifest_sha256, preview_foundation_manifest

    a = entity()
    host = replace(a, fields=(("name", "new"), ("port", 1)))
    change = HostChange(a.key, uid(3), 4, 5, host)
    manifest = FoundationManifest(uid(1), uid(3), 4, 5, (change,))
    digest = foundation_manifest_sha256(manifest)
    kw = dict(expected_site=uid(1), expected_authority=uid(3), expected_sha256=digest,
              accepted_revision=4, latest_receipt=None, baseline={a.key: a}, current={a.key: a})
    preview = preview_foundation_manifest(manifest, **kw)
    assert preview.candidate_receipt is not None and preview.results[0][1].result == host
    installed = kw | dict(accepted_revision=5, latest_receipt=preview.candidate_receipt)
    assert preview_foundation_manifest(manifest, **installed).identical_replay
    different = replace(manifest, changes=(replace(change, authoritative=a),))
    with pytest.raises(ValueError, match="manifest mismatch"):
        preview_foundation_manifest(different, **kw)
    with pytest.raises(ValueError, match="same revision"):
        preview_foundation_manifest(different, **(installed | dict(expected_sha256=foundation_manifest_sha256(different))))


def test_foundation_package_conflict_does_not_issue_receipt():
    from netconsole.core.v2_basic_exchange import FoundationManifest, foundation_manifest_sha256, preview_foundation_manifest

    a = entity()
    local = replace(a, fields=(("name", "local"), ("port", 1)))
    host = replace(a, fields=(("name", "host"), ("port", 1)))
    change = HostChange(a.key, uid(3), 4, 5, host)
    manifest = FoundationManifest(uid(1), uid(3), 4, 5, (change,))
    result = preview_foundation_manifest(
        manifest, expected_site=uid(1), expected_authority=uid(3),
        expected_sha256=foundation_manifest_sha256(manifest), accepted_revision=4,
        latest_receipt=None, baseline={a.key: a}, current={a.key: local},
    )
    assert result.candidate_receipt is None and result.results[0][1].status is Decision.CONFLICT
    with pytest.raises(ValueError, match="unique"):
        replace(manifest, changes=(change, change))
