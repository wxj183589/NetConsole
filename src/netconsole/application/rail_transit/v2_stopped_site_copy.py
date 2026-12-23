"""Copy one positively stopped native V2 site to an independently approved absent location."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, ExitStack
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path
from secrets import token_hex

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _rename_no_replace, _require_absent
from netconsole.repositories.v2_integer_site_copy_read import (
    _check_children,
    _entry_parts,
    _pin_entry,
    _verify_copied_payload,
)
from netconsole.repositories.v2_integer_site_copy_source import (
    HeldStoppedSiteCopyPlan,
    StoppedSiteCopyLifecycle,
    TrustedStoppedSiteCopySource,
    prepare_stopped_site_copy,
)
from netconsole.repositories.v2_persistent_catalog import _hex
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory, pin_operator_private_windows_profile

_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class TrustedNewSiteCopyDestination:
    """Out-of-band permission to create exactly one absent child, not to replace anything."""

    parent: Path
    name: str
    approved_parent_volume_id: str
    approved_parent_file_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.parent, Path) or not self.parent.is_absolute() or ".." in self.parent.parts:
            raise ValueError("site copy destination requires an absolute enrolled parent")
        if len(_entry_parts(self.name)) != 1 or self.name.startswith("."):
            raise ValueError("site copy destination requires one non-hidden ordinary directory name")
        if not (_hex(self.approved_parent_volume_id, 16) and _hex(self.approved_parent_file_id, 32)):
            raise ValueError("site copy destination requires independent native parent identity")


@dataclass(frozen=True, slots=True)
class StoppedSiteCopyResult:
    """Evidence for separate read-only enrollment, never an enrollment or write authority."""

    directory: Path
    site_id: int
    destination_volume_id: str
    destination_file_id: str
    manifest: bytes
    manifest_sha256: str
    excluded_source_controls: tuple[str, ...]


def _source_chunks(path: Path, remaining: int) -> Iterator[bytes]:
    # The source plan retains all native handles denying writes/deletes for
    # these exact validated paths until the entire copy operation returns.
    with path.open("rb") as stream:
        while remaining:
            chunk = stream.read(min(_CHUNK_BYTES, remaining))
            if not chunk:
                raise ValueError("stopped copy source ended before its verified size")
            yield chunk
            remaining -= len(chunk)
        if stream.read(1):
            raise ValueError("stopped copy source exceeded its verified size")


def _write_and_flush_new_file(handle: int, chunks: Iterable[bytes]) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    write = kernel.WriteFile
    write.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    write.restype = wintypes.BOOL
    flush = kernel.FlushFileBuffers
    flush.argtypes = [wintypes.HANDLE]
    flush.restype = wintypes.BOOL
    for chunk in chunks:
        buffer = ctypes.create_string_buffer(chunk)
        offset = 0
        while offset < len(chunk):
            written = wintypes.DWORD()
            if not write(handle, ctypes.byref(buffer, offset), len(chunk) - offset, ctypes.byref(written), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not 0 < written.value <= len(chunk) - offset:
                raise OSError("native site copy write did not advance")
            offset += written.value
    if not flush(handle):
        raise ctypes.WinError(ctypes.get_last_error())


def _write_new_file(
    root: HeldPrivateWindowsDirectory, target: Path, chunks: Iterable[bytes], length: int,
) -> bytes:
    with ExitStack() as writer:
        handle, identity = root.api.create_empty_raw_slot(target, writer)
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id:
            raise ValueError("new site copy file crossed its approved volume")
        if root.api.snapshot_length(handle, 0) != 0:
            raise ValueError("new site copy file is not empty")
        _write_and_flush_new_file(handle, chunks)
        if root.api.snapshot_length(handle, length) != length:
            raise ValueError("new site copy file length differs from the verified plan")
        return bytes(identity.file_id)


def _child_scope(
    parent: HeldPrivateWindowsDirectory, path: Path, held: ExitStack,
) -> HeldPrivateWindowsDirectory:
    parent_with_handles = replace(parent, held=held)
    _, file_id = _pin_entry(parent_with_handles, (path.name,), directory=True)
    return replace(parent_with_handles, canonical_root=path, file_id=file_id.hex())


def _copy_stage(root: HeldPrivateWindowsDirectory, plan: HeldStoppedSiteCopyPlan) -> None:
    for entry in plan.entries:
        # Source READY is verified as empty but never copied. The destination
        # receives a new empty marker only after published payload readback.
        if entry.parts == ("ready",):
            continue
        target = root.canonical_root.joinpath(*entry.parts)
        if entry.is_directory:
            target.mkdir()
            _pin_entry(root, entry.parts, directory=True)
        else:
            assert entry.length is not None
            _write_new_file(
                root, target, _source_chunks(plan.directory.joinpath(*entry.parts), entry.length), entry.length,
            )


def copy_stopped_site(
    source: TrustedStoppedSiteCopySource,
    destination: TrustedNewSiteCopyDestination,
    lifecycle: StoppedSiteCopyLifecycle,
) -> StoppedSiteCopyResult:
    """Stage and publish exact business Data without carrying forward source authority.

    Failure before READY publication leaves an unready target or isolated
    staging evidence; a failed post-move identity check is unconfirmed.
    Nothing is deleted automatically.
    The caller still needs an independent read-only destination enrollment.
    """
    return _copy_site_from_held_plan(
        source, destination, lambda: prepare_stopped_site_copy(source, lifecycle),
    )


def _copy_site_from_held_plan(
    source: TrustedStoppedSiteCopySource,
    destination: TrustedNewSiteCopyDestination,
    prepare: Callable[[], AbstractContextManager[HeldStoppedSiteCopyPlan]],
    *, pin_destination=None,
) -> StoppedSiteCopyResult:
    """Shared byte-publication path; caller keeps actual stop proof and native pins held."""
    if type(source) is not TrustedStoppedSiteCopySource or type(destination) is not TrustedNewSiteCopyDestination:
        raise ValueError("site copy needs independent source and new destination approvals")
    with (pin_destination or pin_operator_private_windows_profile)(destination.parent) as parent:
        if (parent.volume_id, parent.file_id) != (
            destination.approved_parent_volume_id, destination.approved_parent_file_id,
        ):
            raise ValueError("site copy destination differs from the approved native parent")
        target = parent.canonical_root / destination.name
        if target.is_relative_to(source.directory) or source.directory.is_relative_to(target):
            raise ValueError("site copy target overlaps the original source")
        _require_absent(target)

        with prepare() as plan:
            return _publish_verified_copy_plan(parent,target,plan,source.source_volume_id,source.source_file_id)


def _publish_verified_copy_plan(parent,target,plan,source_volume_id,source_file_id):
    """Publish a held, independently verified immutable copy plan only.

    Neither this helper nor its result is writable site admission. Callers
    own the exact source native read lease and parent pin for the entire call.
    """
    _require_absent(target)
    if target.is_relative_to(plan.directory) or plan.directory.is_relative_to(target):
        raise ValueError("site copy target overlaps the pinned original source")
    temporary_name = f".netconsole-v2-copy-{token_hex(16)}"
    stage = parent.canonical_root / temporary_name
    stage.mkdir()
    try:
        with ExitStack() as held_stage:
            staged = _child_scope(parent, stage, held_stage)
            if (staged.volume_id, staged.file_id) == (source_volume_id, source_file_id):
                raise ValueError("site copy staging aliases the original source")
            _check_children(staged.canonical_root, (), set())
            _copy_stage(staged, plan)
        _rename_no_replace(stage, target)

        with ExitStack() as held_target:
            copied = _child_scope(parent, target, held_target)
            if copied.file_id != staged.file_id:
                raise ValueError("published site copy does not match the staged native directory")
            payload = tuple(entry for entry in plan.entries if entry.parts != ("ready",))
            _verify_copied_payload(copied, payload, plan.site_id)
            result = StoppedSiteCopyResult(
                target, plan.site_id, copied.volume_id, copied.file_id, plan.manifest, plan.manifest_sha256,
                plan.excluded_source_controls,
            )
            # Flush a new empty witness before exposing READY. Native
            # no-replace move is the publication point; do not remove
            # a target if publication becomes uncertain.
            marker_stage = parent.canonical_root / (temporary_name + ".ready")
            marker_id = _write_new_file(parent, marker_stage, (), 0)
            _rename_no_replace(marker_stage, target / "ready")
            marker, published_id = _pin_entry(copied, ("ready",), directory=False)
            if published_id != marker_id or copied.api.snapshot_length(marker, 0) != 0:
                raise ValueError("published site copy READY identity is unconfirmed")
            return result
    except Exception as exc:
        exc.add_note("V2 site copy failed; incomplete staging or target evidence was not removed")
        raise


__all__ = ["StoppedSiteCopyResult", "TrustedNewSiteCopyDestination", "copy_stopped_site"]
