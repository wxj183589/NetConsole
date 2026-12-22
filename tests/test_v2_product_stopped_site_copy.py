"""Product stopped-site copy construction remains bound to the approved root and owner."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation,
)
from netconsole.backend import v2_product_stopped_site_copy as product
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt


@pytest.fixture
def approval(tmp_path, monkeypatch):
    root = tmp_path / "data"
    directory = root / "8"
    directory.mkdir(parents=True)
    volume_id, root_file_id, site_file_id, guard_file_id = (
        "a" * 16, "b" * 32, "c" * 32, "d" * 32,
    )
    receipt = ApprovedCatalogReceipt(
        root, volume_id, root_file_id, 8, 3, "e" * 64, "f" * 64,
    )
    enrollment = TrustedV2CatalogEnrollment(
        root, 8, receipt.ready_marker_sha256, volume_id, root_file_id, receipt.static_snapshot_sha256,
    )
    reservation = ApprovedV2CollectorReservation(enrollment, guard_file_id)

    class Api:
        def open_checked(self, path, _held, *, directory, read_control):
            assert path == root / "8" and directory and read_control
            return 1, SimpleNamespace(volume=int(volume_id, 16), file_id=bytes.fromhex(site_file_id))

    @contextmanager
    def pin(path):
        assert path == root
        yield SimpleNamespace(
            canonical_root=root,
            volume_id=volume_id,
            file_id=root_file_id,
            api=Api(),
            acl=SimpleNamespace(check=lambda _handle, protected: not protected),
            held=object(),
        )

    monkeypatch.setattr(product, "pin_persistent_windows_root", pin)
    return receipt, reservation, site_file_id, root_file_id


def test_formal_source_carries_the_exact_approved_data_root_id(approval):
    receipt, reservation, site_file_id, root_file_id = approval

    source = product.build_stopped_site_copy_source(receipt, reservation)

    assert source.source_file_id == site_file_id
    assert source.approved_data_root_file_id == root_file_id
    assert source.directory == reservation.enrollment.root / str(reservation.enrollment.site_id)


def test_product_caller_fails_closed_without_registered_host_owner(approval):
    receipt, reservation, _site_file_id, _root_file_id = approval

    with pytest.raises(RuntimeError, match="registered Host writer owner"):
        product.copy_approved_stopped_site(receipt, reservation, object(), None)
