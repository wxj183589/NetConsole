"""Operator-only initial import of an approved Static Snapshot; no enrollment."""

from contextlib import ExitStack
from pathlib import Path
import re

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    IntegerPersistentAddSiteOperator,
    IntegerPersistentAddSitePin,
    IntegerPersistentBootstrapOperator,
    IntegerPersistentBootstrapPin,
    IntegerPersistentBootstrapResult,
)
from netconsole.core.v2_static_snapshot_validation import MAX_SNAPSHOT_BYTES, preflight_static_snapshot
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

_FILENAME = re.compile(r"[\w-][\w -]{0,95}\.json", re.ASCII)
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.json", re.IGNORECASE)


def validate_static_snapshot_filename(filename: object) -> str:
    if type(filename) is not str or not _FILENAME.fullmatch(filename) or _RESERVED.fullmatch(filename):
        raise ValueError("invalid Static Snapshot filename")
    return filename


def import_approved_static_snapshot(
    data_root: Path,
    approval: IntegerPersistentAddSitePin | IntegerPersistentBootstrapPin,
    *,
    inbox: Path,
    inbox_volume_id: str,
    inbox_file_id: str,
    filename: str,
) -> IntegerPersistentBootstrapResult:
    """Explicit operator boundary; never derive approval from the incoming file.

    The caller must supply separately approved DATA/site/digest and inbox identity
    pins. A BootstrapPin is for the first site in a new empty DATA root only;
    an AddSitePin requires an existing separately approved primary READY site.
    This service neither selects a site for launch nor creates an enrollment.
    """
    if type(approval) not in {IntegerPersistentAddSitePin, IntegerPersistentBootstrapPin} or not isinstance(data_root, Path):
        raise ValueError("independently approved DATA and candidate site are required")
    first_site = type(approval) is IntegerPersistentBootstrapPin
    candidate = approval if first_site else approval.candidate
    filename = validate_static_snapshot_filename(filename)
    if (
        type(inbox_volume_id) is not str or not re.fullmatch("[0-9a-f]{16}", inbox_volume_id)
        or type(inbox_file_id) is not str or not re.fullmatch("[0-9a-f]{32}", inbox_file_id)
    ):
        raise ValueError("independent Static import inbox identity is required")
    IntegerPersistentBootstrapOperator._reject_test_promotion()
    with pin_operator_private_windows_profile(inbox) as source, ExitStack() as files:
        source_root = source.canonical_root
        if source_root.is_relative_to(data_root) or data_root.is_relative_to(source_root):
            raise ValueError("Static import inbox overlaps the DATA root")
        if (source.volume_id, source.file_id) != (inbox_volume_id, inbox_file_id):
            raise ValueError("Static import inbox identity changed")
        handle, identity = source.api.open_checked(
            source_root / filename, files, directory=False, read_control=True, snapshot_reader=True,
        )
        source.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != source.volume_id:
            raise ValueError("Static import file crossed the approved volume")
        raw = source.api.read_snapshot(handle, source.api.snapshot_length(handle, MAX_SNAPSHOT_BYTES))
    snapshot = preflight_static_snapshot(raw, expected_site_id=candidate.site_id_int)
    if not snapshot.records.get("site_profile"):
        raise ValueError("initial import requires a schema 3 or 4 Static Snapshot")
    # The selected existing operator independently checks the digest and actual
    # DATA identity. First import insists on a completely empty root; additive
    # import checks both site IDs and the primary READY receipt.
    if first_site:
        return IntegerPersistentBootstrapOperator(data_root, approval, raw).construct()
    return IntegerPersistentAddSiteOperator(data_root, approval, raw).construct()
