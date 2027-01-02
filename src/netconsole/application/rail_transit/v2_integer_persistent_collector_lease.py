"""The private, site-one operator-approved collector storage reservation."""

from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import dataclass
from ipaddress import ip_address
import re
from pathlib import Path
from threading import Event, RLock

from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_persistent_catalog import (
    _MAX_MARKER, _ADDITIVE_MARKER,
    _ReadOnlySite,
    _no_live_journals,
    _ready_marker,
    _rollback_header,
    TrustedV2CatalogEnrollment,
)
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    AdmittedQuickPing, ClaimedQuickPingDispatch, QuickPingAdmission,
    _admit_under_held_pins, _claim_dispatch_under_held_pins,
)
from netconsole.storage.v2_persistent_bootstrap import PERSISTENT_COLLECTOR_GUARD_NAME, pin_persistent_windows_root

_GUARD = PERSISTENT_COLLECTOR_GUARD_NAME
_ROOT_MARKER = ".netconsole-v2-persistent"


class RuntimeCollectorGuard:
    """One trusted parent runtime's physical guard and short SQLite gate.

    Not a root-keyed global registry: separately constructed runtimes cannot
    borrow this handle. Each sublease still verifies the native site/index
    receipt; the physical reservation remains until its final sublease exits.
    """
    def __init__(self, enrollment, guard_file_id, static_file_id):
        self.enrollment = enrollment
        self.guard_file_id = guard_file_id
        self.static_file_id = static_file_id
        self.transaction_gate = RLock()
        self._lock = RLock()
        self._references = 0
        self._stack = None

    @property
    def drained(self):
        with self._lock:
            return self._references == 0 and self._stack is None

    @contextmanager
    def hold(self, approval):
        if (approval.runtime_guard is not self or approval.enrollment != self.enrollment
                or approval.guard_file_id != self.guard_file_id):
            raise PermissionError("collector runtime guard scope differs")
        with self._lock:
            if not self._references:
                if self._stack is not None:
                    raise PermissionError("collector runtime guard release is unconfirmed")
                stack = ExitStack()
                try:
                    root = stack.enter_context(pin_persistent_windows_root(self.enrollment.root))
                    if (root.volume_id, root.file_id) != (
                        self.enrollment.approved_root_volume_id, self.enrollment.approved_root_file_id,
                    ):
                        raise PermissionError("collector runtime root differs")
                    directory = self.enrollment.root / str(self.enrollment.site_id)
                    dh, di = root.api.open_checked(directory, stack, directory=True, read_control=True)
                    root.acl.check(dh, protected=False)
                    guard, gi = root.api.open_checked(directory / _GUARD, stack, directory=False, read_control=True, raw_writer=True)
                    root.acl.check(guard, protected=False)
                    if (f"{int(di.volume):016x}" != root.volume_id or f"{int(gi.volume):016x}" != root.volume_id
                            or bytes(gi.file_id).hex() != self.guard_file_id
                            or bytes(gi.file_id) == bytes(di.file_id)
                            or root.api.snapshot_length(guard, 1) != 0):
                        raise PermissionError("collector runtime guard differs")
                    self._site_file_id = bytes(di.file_id).hex()
                except BaseException:
                    self._stack = stack
                    stack.close()
                    self._stack = None
                    raise
                self._stack = stack
            self._references += 1
        try:
            yield self._site_file_id
        finally:
            with self._lock:
                self._references -= 1
                if not self._references:
                    self._stack.close()
                    self._stack = None


@dataclass(frozen=True, slots=True)
class ApprovedV2CollectorReservation:
    """Supplied by a trusted operator host, not a renderer, task or data marker."""

    enrollment: TrustedV2CatalogEnrollment
    guard_file_id: str
    runtime_guard: RuntimeCollectorGuard | None = None

    def __post_init__(self) -> None:
        if (
            type(self.enrollment) is not TrustedV2CatalogEnrollment
            or self.enrollment.approved_root_volume_id is None
            or self.enrollment.approved_root_file_id is None
            or self.enrollment.approved_snapshot_sha256 is None
            or type(self.guard_file_id) is not str
            or re.fullmatch("[0-9a-f]{32}", self.guard_file_id) is None
            or (self.runtime_guard is not None and (type(self.runtime_guard) is not RuntimeCollectorGuard
                or self.runtime_guard.enrollment != self.enrollment or self.runtime_guard.guard_file_id != self.guard_file_id))
        ):
            raise ValueError("independent collector root, snapshot and guard pins are required")


@contextmanager
def _reserve_persistent_v2_collector(
    approval: ApprovedV2CollectorReservation, *, approved_tasks_file_id: str | None = None,
    approved_static_file_id: str | None = None, native_static_write: bool = False,
) -> Iterator[_ReadOnlySite]:
    """Hold one site's pre-provisioned guard and verified read-only Static.

    The existing root-level READY receipt is required; this does not admit
    additive sites. It opens no writable SQLite handle, creates nothing and
    grants no permission to reach a device. A future writer must stay within
    this lease and use separately proven storage/operation authorization.
    An independently recorded Tasks file identity optionally preflights a
    no-delete pin with read/write sharing, without granting or using writer
    access. The catalog-only reservation does not open Tasks.
    """
    if type(approval) is not ApprovedV2CollectorReservation:
        raise ValueError("explicit operator collector reservation is required")
    for domain, identity in (("Tasks", approved_tasks_file_id), ("Static", approved_static_file_id)):
        if identity is not None and (type(identity) is not str or re.fullmatch("[0-9a-f]{32}", identity) is None):
            raise ValueError(f"invalid independently approved {domain} file identity")
    enrollment = approval.enrollment
    broker = approval.runtime_guard
    if broker is not None:
        if approved_static_file_id is not None and approved_static_file_id != broker.static_file_id:
            raise PermissionError("collector runtime Static differs from enrollment")
        approved_static_file_id = broker.static_file_id
    with (broker.hold(approval) if broker else nullcontext()) as shared_site_id, pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held:
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            raise ValueError("collector root differs from operator receipt")

        def pin(path: Path, *, directory: bool = False, reserve: bool = False) -> tuple[int, str]:
            handle, identity = root.api.open_checked(
                path, held, directory=directory, read_control=True, raw_writer=reserve,
                snapshot_reader=not directory and not reserve,
            )
            root.acl.check(handle, protected=False)
            if f"{int(identity.volume):016x}" != root.volume_id:
                raise ValueError("collector object crossed its approved volume")
            return handle, bytes(identity.file_id).hex()

        marker, marker_id = pin(enrollment.root / _ROOT_MARKER)
        raw = root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER))
        _ready_marker(enrollment, raw, root.volume_id, root.file_id, primary=enrollment.primary_site_id is not None)

        directory = enrollment.root / str(enrollment.site_id)
        if enrollment.primary_site_id is not None:
            primary = enrollment.root / str(enrollment.primary_site_id)
            pin(primary, directory=True)
            primary_ready, _ = pin(primary / "ready")
            if root.api.snapshot_length(primary_ready, 0) != 0:
                raise ValueError("primary site readiness changed")
        _, site_file_id = pin(directory, directory=True)
        if enrollment.primary_site_id is not None:
            selected_marker, selected_marker_id = pin(directory / _ADDITIVE_MARKER)
            _ready_marker(enrollment, root.api.read_snapshot(
                selected_marker, root.api.snapshot_length(selected_marker, _MAX_MARKER),
            ), root.volume_id, root.file_id)
            if selected_marker_id in {marker_id, site_file_id}:
                raise PermissionError("additive marker aliases primary marker")
        ready, ready_id = pin(directory / "ready")
        if root.api.snapshot_length(ready, 1) != 0:
            raise ValueError("invalid collector site readiness file")

        # Share-read-only on a GENERIC_READ|GENERIC_WRITE guard handle forbids
        # a competing reservation. Windows open checks regular identity, link
        # count and reparse status on that same handle; it never creates a file.
        if broker is None:
            guard, guard_file_id = pin(directory / _GUARD, reserve=True)
            if (
                guard_file_id != approval.guard_file_id or guard_file_id == site_file_id
                or root.api.snapshot_length(guard, 1) != 0
            ):
                raise ValueError("collector guard is not the independently approved empty file")

        else:
            if shared_site_id != site_file_id:
                raise PermissionError("collector runtime site directory changed")
            guard_file_id = approval.guard_file_id

        static = directory / "static.sqlite3"
        if native_static_write or broker is not None:
            if native_static_write and approved_static_file_id is None:
                raise PermissionError("native Static write reservation needs exact independent file identity")
            static_handle, identity = root.api.open_checked(
                static, held, directory=False, read_control=True, pinned_index=True,
            )
            root.acl.check(static_handle, protected=False)
            if f"{int(identity.volume):016x}" != root.volume_id:
                raise PermissionError("native Static write reservation crossed volume")
            static_id = bytes(identity.file_id).hex()
        else:
            static_handle, static_id = pin(static)
        if approved_static_file_id is not None and static_id != approved_static_file_id:
            raise ValueError("Static file differs from the independently approved identity")
        if enrollment.site_schema == 4 and (native_static_write or approved_static_file_id is None):
            raise PermissionError("split collector precheck requires read-only independent Static pin")
        with broker.transaction_gate if broker else nullcontext():
            _no_live_journals(static)
            length = root.api.snapshot_length(static_handle, 1 << 50)
            _rollback_header(next(root.api.snapshot_chunks(static_handle, length), b""))
            closed = Event()
            view = _ReadOnlySite(
                directory, enrollment.site_id, closed,
                _transaction_gate=broker.transaction_gate if broker else None,
                site_schema=enrollment.site_schema,
            )
            with closing(view._open("static")) as db:
                if enrollment.site_schema == 4:
                    from hashlib import sha256
                    from netconsole.repositories.v2_integer_foundation import (
                        _split_static_bytes, _verify_split_static_ddl,
                        _verify_fit_ap_subjects_for_site_schema,
                    )

                    # READY binds the published snapshot, not merely a schema
                    # number. Validate the pinned live Static in one read view.
                    db.execute("BEGIN")
                    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                        raise ValueError("split collector Static has inconsistent references")
                    _verify_fit_ap_subjects_for_site_schema(db, "static", version=4)
                    _verify_split_static_ddl(db)
                    if sha256(_split_static_bytes(db, enrollment.site_id)).hexdigest() != enrollment.approved_snapshot_sha256:
                        raise ValueError("split collector Static differs from its published receipt")
            if approved_tasks_file_id is not None:
                tasks = directory / "tasks.sqlite3"
                tasks_handle, tasks_identity = root.api.open_checked(
                    tasks, held, directory=False, read_control=True, pinned_index=True,
                )
                root.acl.check(tasks_handle, protected=False)
                tasks_id = bytes(tasks_identity.file_id).hex()
                if (
                    f"{int(tasks_identity.volume):016x}" != root.volume_id
                    or tasks_id != approved_tasks_file_id
                    or tasks_id in {static_id, marker_id, ready_id, guard_file_id, site_file_id}
                ):
                    raise ValueError("Tasks file differs from the independently approved identity")
                _no_live_journals(tasks)
                length = root.api.snapshot_length(tasks_handle, 1 << 50)
                _rollback_header(next(root.api.snapshot_chunks(tasks_handle, length), b""))
                # The pin denies rename/delete, not writes; this checks a
                # quiescent candidate only. The pin never exports a path, raw
                # handle or general-purpose SQLite write connection.
                with closing(view._open("tasks")):
                    pass
                _no_live_journals(tasks)
        held.callback(closed.set)
        yield view


@contextmanager
def reserve_persistent_v2_collector(
    approval: ApprovedV2CollectorReservation, *, approved_tasks_file_id: str | None = None,
) -> Iterator[IntegerCatalog]:
    """Public Catalog view is strictly read-only; never export the leased Tasks path."""
    with _reserve_persistent_v2_collector(approval, approved_tasks_file_id=approved_tasks_file_id) as site:
        yield IntegerCatalog(site)


@dataclass(frozen=True, slots=True)
class TrustedQuickPingApproval:
    """Internal authority from an already-authenticated operator host.

    This is not a request parser, renderer DTO, token minting interface, or
    independently reachable authentication mechanism. No route consumes it.
    """

    reservation: ApprovedV2CollectorReservation
    tasks_file_id: str
    approved_request: QuickPingAdmission

    def __post_init__(self) -> None:
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.approved_request) is not QuickPingAdmission
            or self.reservation.enrollment.site_id != self.approved_request.site_id
            or type(self.tasks_file_id) is not str
            or re.fullmatch("[0-9a-f]{32}", self.tasks_file_id) is None
        ):
            raise ValueError("Quick Ping requires a scoped original-site Tasks approval")


def admit_persistent_quick_ping(
    authority: TrustedQuickPingApproval, request: QuickPingAdmission,
) -> AdmittedQuickPing:
    """Consume the exact one-use authorization, durably admit, never start."""
    if type(authority) is not TrustedQuickPingApproval or type(request) is not QuickPingAdmission:
        raise ValueError("explicit trusted operator approval is required")
    if authority.approved_request != request:
        raise ValueError("Quick Ping request differs from trusted approval")
    with _reserve_persistent_v2_collector(
        authority.reservation, approved_tasks_file_id=authority.tasks_file_id,
    ) as site:
        return _admit_under_held_pins(site, request)


@dataclass(frozen=True, slots=True)
class TrustedQuickPingDispatchApproval:
    """Fresh, independent trusted-host execution approval; admission is not start consent."""

    scope: TrustedQuickPingApproval
    approved_admission: AdmittedQuickPing
    approved_address: str

    def __post_init__(self) -> None:
        if (
            type(self.scope) is not TrustedQuickPingApproval
            or type(self.approved_admission) is not AdmittedQuickPing
            or self.scope.approved_request.site_id != self.approved_admission.site_id
            or self.scope.approved_request.admission_id != self.approved_admission.admission_id
            or type(self.approved_address) is not str
            or str(ip_address(self.approved_address)) != self.approved_address
        ):
            raise ValueError("explicit trusted approval of this admission and canonical IP is required")


def claim_persistent_quick_ping_dispatch(
    authority: TrustedQuickPingDispatchApproval, admitted: AdmittedQuickPing,
) -> ClaimedQuickPingDispatch:
    """Consume an authorization once. A crash never auto-retries this claim.

    No launch occurs here. The formal execution owner must have a durable Raw
    sink before it may use the result with the native process controller.
    """
    if (
        type(authority) is not TrustedQuickPingDispatchApproval
        or type(admitted) is not AdmittedQuickPing
        or admitted != authority.approved_admission
    ):
        raise ValueError("Quick Ping dispatch approval differs from admitted receipt")
    with _reserve_persistent_v2_collector(
        authority.scope.reservation, approved_tasks_file_id=authority.scope.tasks_file_id,
    ) as site:
        return _claim_dispatch_under_held_pins(
            site, authority.scope.approved_request, admitted, authority.approved_address,
        )
