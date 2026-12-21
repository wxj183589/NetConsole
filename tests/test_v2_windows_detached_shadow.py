from dataclasses import replace
from uuid import UUID

import pytest

from netconsole.repositories.v2_shadow import Domain, Shadow
from netconsole.storage.v2_windows_detached_shadow import (
    WindowsDetachedShadowPin, verify_windows_test_detached_shadow,
)


def test_detached_pin_ties_slot_to_generation_and_requires_exact_digest_arity():
    pin = WindowsDetachedShadowPin(str(UUID(int=1)), str(UUID(int=2)), ("a" * 64,) * 4)
    assert len(pin.slot) == 64 and int(pin.slot, 16) > 0
    assert replace(pin, generation=str(UUID(int=3))).slot != pin.slot
    with pytest.raises(ValueError):
        replace(pin, content_sha256=("a" * 64,) * 3)
    with pytest.raises(ValueError):
        replace(pin, content_sha256=("bad",) * 4)


def test_unscoped_verifier_rejects_before_opening_a_candidate(tmp_path, monkeypatch):
    monkeypatch.delenv("NETCONSOLE_STORAGE_MODE", raising=False)
    pin = WindowsDetachedShadowPin(str(UUID(int=1)), str(UUID(int=2)), ("a" * 64,) * 4)
    with pytest.raises(ValueError, match="isolated Windows TEST"):
        verify_windows_test_detached_shadow(tmp_path, pin)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("write,closed", [(True, True), (False, False)])
def test_immutable_mode_cannot_be_used_for_write_or_normal_reads(tmp_path, write, closed):
    shadow = Shadow(tmp_path, str(UUID(int=1)))
    with pytest.raises(ValueError, match="pinned closed read"):
        with shadow._db(Domain.STATIC, write=write, closed_snapshot=closed, immutable_snapshot=True):
            pytest.fail("opened a non-detached immutable connection")


def test_migration_report_is_bound_to_external_source_generation_and_four_ordered_domains():
    from hashlib import sha256

    from netconsole.storage.v2_shadow_switch import GenerationPin, _encoded, validate_pinned_migration_report

    site, generation = str(UUID(int=1)), str(UUID(int=2))
    domains = tuple(char * 64 for char in "abcd")
    body = {
        "version": 1, "site": site, "generation": generation, "legacy_sha256": "e" * 64,
        "content_sha256": domains, "comparisons": {"data": [1, "a" * 64, "a" * 64]},
    }
    raw = _encoded(body)
    pin = GenerationPin(site, generation, 1, "e" * 64, sha256(raw).hexdigest(), domains)
    validate_pinned_migration_report(raw, pin)
    for changed in (
        replace(pin, site=str(UUID(int=3))), replace(pin, generation=str(UUID(int=3))),
        replace(pin, legacy_sha256="f" * 64), replace(pin, content_sha256=domains[::-1]),
        replace(pin, schema=2, profile="foundation-static-v2"),
    ):
        with pytest.raises(ValueError, match="invalid or failing"):
            validate_pinned_migration_report(raw, changed)
    duplicate = raw.replace(b'"version":1', b'"version":1,"version":1')
    with pytest.raises(ValueError, match="invalid or failing"):
        validate_pinned_migration_report(duplicate, replace(pin, parity_sha256=sha256(duplicate).hexdigest()))


def test_detached_business_read_requires_full_migration_pin_and_test_scope(tmp_path, monkeypatch):
    from netconsole.storage.v2_shadow_switch import GenerationPin
    from netconsole.storage.v2_windows_detached_shadow import resolve_windows_test_detached_binding

    monkeypatch.delenv("NETCONSOLE_STORAGE_MODE", raising=False)
    site, generation = str(UUID(int=1)), str(UUID(int=2))
    domains = ("a" * 64,) * 4
    key = (site, generation, "static", 7)
    with pytest.raises(ValueError, match="migration pin required"):
        resolve_windows_test_detached_binding(tmp_path, WindowsDetachedShadowPin(site, generation, domains), *key)
    pin = GenerationPin(site, generation, 1, "b" * 64, "c" * 64, domains)
    with pytest.raises(ValueError, match="isolated Windows TEST"):
        resolve_windows_test_detached_binding(tmp_path, pin, *key)
    assert not list(tmp_path.iterdir())
