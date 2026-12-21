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
