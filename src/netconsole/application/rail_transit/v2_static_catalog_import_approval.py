"""Read a fixed operator-side authorization for one initial Static import."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    IntegerPersistentAddSitePin,
    IntegerPersistentBootstrapPin,
)
from netconsole.application.rail_transit.v2_static_catalog_import import (
    StaticCatalogImportPreview, import_approved_static_snapshot, preview_approved_static_snapshot,
    validate_static_snapshot_filename,
)
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, _canonical_absolute, _hex
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

_RECEIPT = "catalog-static-import.json"
_V1_FIELDS = {
    "kind", "schema", "primary_site_id", "primary_ready_marker_sha256", "candidate_site_id",
    "static_snapshot_sha256", "inbox", "inbox_volume_id", "inbox_file_id",
}
_V2_FIELDS = _V1_FIELDS | {"filename"}
_FIRST_FIELDS = {
    "kind", "schema", "root", "root_volume_id", "root_file_id", "candidate_site_id",
    "static_snapshot_sha256", "inbox", "inbox_volume_id", "inbox_file_id", "filename",
}


@dataclass(frozen=True, slots=True)
class ApprovedStaticCatalogImport:
    plan: IntegerPersistentAddSitePin
    inbox: Path
    volume_id: str
    file_id: str
    filename: str = "Static.json"

    @property
    def target_site_id(self) -> int:
        return self.plan.candidate.site_id_int

    def preview(self, data_root: Path) -> StaticCatalogImportPreview:
        return preview_approved_static_snapshot(
            data_root, self.plan, inbox=self.inbox, inbox_volume_id=self.volume_id,
            inbox_file_id=self.file_id, filename=self.filename,
        )

    def apply(self, data_root: Path) -> None:
        import_approved_static_snapshot(
            data_root, self.plan, inbox=self.inbox, inbox_volume_id=self.volume_id,
            inbox_file_id=self.file_id, filename=self.filename,
        )


def read_static_catalog_import_approval(
    operator: Path, primary: ApprovedCatalogReceipt,
) -> ApprovedStaticCatalogImport:
    if primary.primary_site_id is not None:
        raise ValueError("Static import requires the approved primary Catalog")
    with pin_operator_private_windows_profile(operator) as control, ExitStack() as held:
        handle, identity = control.api.open_checked(
            control.canonical_root / _RECEIPT, held, directory=False, read_control=True, snapshot_reader=True,
        )
        control.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != control.volume_id:
            raise ValueError("Static import receipt crossed authority volume")
        raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    record = json.loads(raw.decode("utf-8"))
    keys = set(record) if type(record) is dict else None
    if (
        keys not in (_V1_FIELDS, _V2_FIELDS)
        or record["kind"] != "netconsole-v2-static-import-approval"
        or type(record["schema"]) is not int
        or (keys == _V1_FIELDS and record["schema"] != 1)
        or (keys == _V2_FIELDS and record["schema"] != 2)
        or json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw
        or decode_id(record["primary_site_id"]) != primary.site_id
        or record["primary_ready_marker_sha256"] != primary.ready_marker_sha256
        or type(record["inbox"]) is not str
        or not _hex(record["inbox_volume_id"], 16) or not _hex(record["inbox_file_id"], 32)
    ):
        raise ValueError("invalid protected Static import receipt")
    filename = "Static.json" if keys == _V1_FIELDS else record["filename"]
    try:
        filename = validate_static_snapshot_filename(filename)
    except ValueError as exc:
        raise ValueError("invalid protected Static import receipt") from exc
    inbox = Path(record["inbox"])
    if str(inbox) != record["inbox"] or not _canonical_absolute(inbox) or any(
        inbox.is_relative_to(other) or other.is_relative_to(inbox) for other in (control.canonical_root, primary.root)
    ):
        raise ValueError("Static import inbox must be separate from operator control and DATA")
    source = IntegerPersistentBootstrapPin(
        primary.root_volume_id, primary.root_file_id, encode_id(primary.site_id), primary.static_snapshot_sha256,
    )
    candidate = IntegerPersistentBootstrapPin(
        primary.root_volume_id, primary.root_file_id, record["candidate_site_id"], record["static_snapshot_sha256"],
    )
    plan = IntegerPersistentAddSitePin(source, candidate, primary.ready_marker_sha256)
    return ApprovedStaticCatalogImport(
        plan, inbox, record["inbox_volume_id"], record["inbox_file_id"], filename,
    )


@dataclass(frozen=True, slots=True)
class ApprovedFirstStaticCatalogImport:
    """Existing BootstrapPin in the protected import receipt; not an enrollment."""

    root: Path
    plan: IntegerPersistentBootstrapPin
    inbox: Path
    volume_id: str
    file_id: str
    filename: str

    @property
    def target_site_id(self) -> int:
        return self.plan.site_id_int

    def apply(self):
        return import_approved_static_snapshot(
            self.root, self.plan, inbox=self.inbox, inbox_volume_id=self.volume_id,
            inbox_file_id=self.file_id, filename=self.filename,
        )


@contextmanager
def hold_first_static_catalog_import_approval(operator: Path):
    """Read the explicit first-site case of the existing fixed import receipt.

    Hold it across review and application. Never infer root, identity or
    digest from the nominated package, and never create an approval file.
    """
    with pin_operator_private_windows_profile(operator) as control, ExitStack() as held:
        handle, identity = control.api.open_checked(
            control.canonical_root / _RECEIPT, held, directory=False, read_control=True, snapshot_reader=True,
        )
        control.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != control.volume_id:
            raise ValueError("Static import receipt crossed authority volume")

        def read():
            # Win32 ReadFile advances the held handle; every revalidation must
            # seek that same protected file identity back to byte zero.
            control.api.rewind(handle)
            return control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))

        raw = read()
        record = json.loads(raw.decode("utf-8"))
        if (
            type(record) is not dict or record.keys() != _FIRST_FIELDS
            or record["kind"] != "netconsole-v2-static-import-approval"
            or type(record["schema"]) is not int or record["schema"] != 3
            or json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") != raw
            or type(record["root"]) is not str or type(record["inbox"]) is not str
            or not _hex(record["inbox_volume_id"], 16) or not _hex(record["inbox_file_id"], 32)
        ):
            raise ValueError("invalid protected first Static import receipt")
        root, inbox = Path(record["root"]), Path(record["inbox"])
        if (
            str(root) != record["root"] or str(inbox) != record["inbox"]
            or not _canonical_absolute(root) or not _canonical_absolute(inbox)
            or any(root.is_relative_to(path) or path.is_relative_to(root) for path in (control.canonical_root, inbox))
            or inbox.is_relative_to(control.canonical_root) or control.canonical_root.is_relative_to(inbox)
        ):
            raise ValueError("first Static import DATA, inbox and control must be separate")
        plan = IntegerPersistentBootstrapPin(
            record["root_volume_id"], record["root_file_id"], record["candidate_site_id"], record["static_snapshot_sha256"],
        )
        if len({(plan.root_volume_id, plan.root_file_id), (record["inbox_volume_id"], record["inbox_file_id"]),
                (control.volume_id, control.file_id)}) != 3:
            raise ValueError("first Static import requires distinct native DATA, inbox and control identities")
        approval = ApprovedFirstStaticCatalogImport(
            root, plan, inbox, record["inbox_volume_id"], record["inbox_file_id"],
            validate_static_snapshot_filename(record["filename"]),
        )

        def revalidate():
            if read() != raw:
                raise PermissionError("first Static import approval changed during review")

        yield approval, revalidate
