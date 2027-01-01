"""Parent-session runtime admission for ordinary native V2 collection actions.

The independently enrolled root remains the boundary. Renderer selections are
only integer resource selectors, never paths, credentials, source or grant IDs.
One parent-owned physical guard excludes external maintenance; short SQLite writes are serialized.
"""
from contextlib import ExitStack, closing, contextmanager
from logging import getLogger
from sqlite3 import DatabaseError
from dataclasses import dataclass, replace
from threading import Event

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, RuntimeCollectorGuard, TrustedQuickPingApproval, TrustedQuickPingDispatchApproval,
    _GUARD, _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    TrustedQuickPingFactsApproval, TrustedQuickPingPreparationApproval,
    _require_history_schema, abandon_persistent_quick_ping_preparation, recover_local_quick_ping_completions,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw_provision import provision_persistent_quick_ping_raw
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingDesktopApplication
from netconsole.backend.v2_product_local_source import (
    LocalSourceIdentity, hold_profile, local_source_name, begin_profile, finish_profile, pin_pending_profile,
)
from netconsole.backend.v2_product_static_publication import require_no_pending_publication
from netconsole.repositories.v2_ac_mesh_runtime_origins import has_ac_mesh_runtime_origin_schema
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import (
    TrustedLiveStaticCatalogEnrollment, _ReadOnlySite, require_published_static_extensions,
)
from netconsole.repositories.v2_persistent_collection_tasks import require_heartbeat_device_drained
from netconsole.repositories.v2_product_runtime_targets import (admit_runtime_quick_ping, resolve_runtime_target, preview_runtime_target)
from netconsole.repositories.v2_persistent_collector_source import (
    next_local_source_id, read_local_source_identity, write_local_source_binding, require_fresh_local_source_site,
    issue_peer_source,review_peer_device,bind_reviewed_peer_device,
)
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex, read_approved_catalog_receipt,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_logger = getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RuntimeSitePins:
    reservation: ApprovedV2CollectorReservation
    static_file_id: str
    dynamic_file_id: str
    tasks_file_id: str
    history_file_id: str
    raw_layer_id: str


class ProductRuntimeAdmission:
    """Created only after the actual protected parent launch was consumed."""

    def __init__(self, selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str, *,
                 verified_primary_anchor=None, recovered_writer_launch_id: str | None = None,
                 intermediate_writer_launch_ids: tuple[str, ...] = ()):
        if (type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
                or selection.additive != (receipt.primary_site_id is not None) or selection.site_id != receipt.site_id
                or not _hex(launch_id, 32)):
            raise PermissionError("ordinary runtime admission requires an enrolled site and trusted parent")
        if recovered_writer_launch_id is not None and (
            not _hex(recovered_writer_launch_id, 32)
            or recovered_writer_launch_id in {"0" * 32, launch_id}
        ):
            raise PermissionError("abrupt writer differs from exact selected-site predecessor")
        if type(intermediate_writer_launch_ids) is not tuple or (
            intermediate_writer_launch_ids and (
                not selection.additive or recovered_writer_launch_id is None
                or any(not _hex(prior, 32) or prior in {"0" * 32, launch_id, recovered_writer_launch_id}
                       for prior in intermediate_writer_launch_ids)
                or len(set(intermediate_writer_launch_ids)) != len(intermediate_writer_launch_ids)
            )
        ):
            raise PermissionError("abrupt intermediate writers differ from exact selected-site handoff")
        self._selection, self._receipt, self.launch_id = selection, receipt, launch_id
        self._recovered_writer_launch_id = recovered_writer_launch_id
        self._intermediate_writer_launch_ids = frozenset(intermediate_writer_launch_ids)
        from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt
        self.enrollment = enrollment_for_receipt(receipt, verified_primary_anchor=verified_primary_anchor)
        self._check_receipt()
        with pin_persistent_windows_root(receipt.root) as root, ExitStack() as held:
            self._check_root(root)
            directory = receipt.root / str(receipt.site_id)
            _, directory_id = _pin_raw_object(root, directory, held, directory=True)
            guard, guard_id = _pin_raw_object(root, directory / _GUARD, held)
            if root.api.snapshot_length(guard, 0) != 0:
                raise PermissionError("native runtime guard is not empty")
            ids = [self._pin_index(root, directory / f"{domain}.sqlite3", held) for domain in
                   ("static", "dynamic", "tasks", "history")]
            _, raw_id = _pin_raw_object(root, directory / "raw", held, directory=True)
            if len({root.file_id, directory_id, guard_id, raw_id, *ids}) != 8:
                raise PermissionError("native runtime site identities alias")
            self.pins = RuntimeSitePins(ApprovedV2CollectorReservation(self.enrollment, guard_id, RuntimeCollectorGuard(self.enrollment, guard_id, ids[0])), *ids, raw_id)
        self._local_profile_id = None
        with self.hold_site() as (site, _, __), site.transaction_guard(), closing(site._open("static")) as db:
            require_published_static_extensions(site, db, receipt.static_snapshot_sha256)
            try:
                ac_mesh_origin_schema = has_ac_mesh_runtime_origin_schema(site)
            except (OSError, ValueError, RuntimeError, DatabaseError) as exc:
                _logger.warning("AC Mesh-Link origin presence unconfirmed: %s", type(exc).__name__)
                ac_mesh_origin_schema = False
        with hold_profile(self) as (_, __, identity, file_id):
            if identity is not None:
                self._local_profile_id = file_id
        if identity is not None and identity.state == "COMMITTED":
            self._recover_heartbeat_completions()
            self._recover_quick_ping_completions()
            self._recover_syslog_interruption()
            self._recover_ac_resource_tasks()
            if self._recovered_writer_launch_id is not None:
                self._recover_optical_tasks()
                from netconsole.backend.v2_product_runtime_switch_recovery import recover_retired_switch_tasks

                recover_retired_switch_tasks(self)
            self._recover_mr_mesh_pre_dispatch_tasks()
            if ac_mesh_origin_schema:
                self._recover_ac_mesh_pre_dispatch_tasks()
            self._recover_ground_switch_dispatches()

    def _recover_heartbeat_completions(self):
        from netconsole.backend.v2_product_runtime_heartbeat_recovery import recover_prior_heartbeat_completions

        try:
            recovered, unconfirmed = recover_prior_heartbeat_completions(self)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("Heartbeat terminal recovery unavailable: %s", type(exc).__name__)
            return
        if unconfirmed:
            _logger.warning("Heartbeat terminal recovery incomplete: recovered=%d unconfirmed=%d", recovered, unconfirmed)
        elif recovered:
            _logger.info("Heartbeat terminal recovery restored %d task(s)", recovered)

    def _recover_quick_ping_completions(self):
        from netconsole.backend.v2_product_runtime_quick_ping_recovery import recover_verified_writer_quick_ping

        try:
            with self.hold_site(exclusive=True) as (site, root, _), self.hold_local_source(site) as identity:
                recovered, unconfirmed = recover_local_quick_ping_completions(
                    site, root, source_id=identity.source_id, generation_id=identity.generation_id,
                    current_launch_id=self.launch_id,
                )
            finished, pending = recover_verified_writer_quick_ping(self)
            recovered += finished
            unconfirmed += pending
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("Quick Ping terminal recovery unavailable: %s", type(exc).__name__)
            return
        if unconfirmed:
            _logger.warning("Quick Ping terminal recovery incomplete: recovered=%d unconfirmed=%d", recovered, unconfirmed)
        elif recovered:
            _logger.info("Quick Ping terminal recovery restored %d task(s)", recovered)

    def _recover_syslog_interruption(self):
        from netconsole.backend.v2_product_runtime_syslog_history import recover_verified_writer_syslog

        try:
            result = recover_verified_writer_syslog(self)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("Syslog interrupted recovery unavailable: %s", type(exc).__name__)
            return
        if result is not None and result["abandoned_more_segments"]:
            _logger.warning("Syslog interrupted recovery incomplete: recovered=%d", result["abandoned_confirmed_segments"])

    def _recover_ac_resource_tasks(self):
        from netconsole.backend.v2_product_runtime_ac_resource_recovery import recover_prior_ac_resource_tasks

        try:
            recovered, unconfirmed = recover_prior_ac_resource_tasks(self)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("AC resource terminal recovery unavailable: %s", type(exc).__name__)
            return
        if unconfirmed:
            _logger.warning("AC resource terminal recovery incomplete: recovered=%d unconfirmed=%d", recovered, unconfirmed)
        elif recovered:
            _logger.info("AC resource terminal recovery restored %d task(s)", recovered)

    def _recover_optical_tasks(self):
        from netconsole.backend.v2_product_runtime_optical_recovery import recover_retired_optical_tasks

        try:
            recover_retired_optical_tasks(self)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("FIT-AP optical recovery unavailable: %s", type(exc).__name__)

    def _recover_mr_mesh_pre_dispatch_tasks(self):
        from netconsole.backend.v2_product_runtime_mr_mesh_recovery import recover_prior_mr_mesh_pre_dispatch_tasks

        try:
            recovered, unconfirmed = recover_prior_mr_mesh_pre_dispatch_tasks(self)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("MR/MESH pre-dispatch recovery unavailable: %s", type(exc).__name__)
            return
        if unconfirmed:
            _logger.warning("MR/MESH pre-dispatch recovery incomplete: recovered=%d unconfirmed=%d", recovered, unconfirmed)
        elif recovered:
            _logger.info("MR/MESH pre-dispatch recovery cancelled %d task(s)", recovered)

    def _recover_ac_mesh_pre_dispatch_tasks(self):
        from netconsole.backend.v2_product_runtime_ac_mesh_recovery import recover_prior_ac_mesh_pre_dispatch_tasks

        try:
            recovered, unconfirmed = recover_prior_ac_mesh_pre_dispatch_tasks(self)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("AC Mesh-Link pre-dispatch recovery unavailable: %s", type(exc).__name__)
            return
        if unconfirmed:
            _logger.warning("AC Mesh-Link pre-dispatch recovery incomplete: recovered=%d unconfirmed=%d", recovered, unconfirmed)
        elif recovered:
            _logger.info("AC Mesh-Link pre-dispatch recovery cancelled %d task(s)", recovered)

    def _recover_ground_switch_dispatches(self):
        from netconsole.backend.v2_product_runtime_ground_switch_recovery import recover_prior_ground_switch_dispatches

        try:
            recovered, unconfirmed = recover_prior_ground_switch_dispatches(self)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
            _logger.warning("Ground switch dispatch recovery unavailable: %s", type(exc).__name__)
            return
        if unconfirmed:
            _logger.warning("Ground switch dispatch recovery incomplete: recovered=%d unconfirmed=%d", recovered, unconfirmed)
        elif recovered:
            _logger.info("Ground switch dispatch recovery restored %d Task(s)", recovered)

    @staticmethod
    def _pin_index(root, path, held):
        handle, identity = root.api.open_checked(path, held, directory=False, read_control=True, pinned_index=True)
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id:
            raise PermissionError("native runtime index crossed volume")
        return bytes(identity.file_id).hex()

    def _check_root(self, root):
        if (root.volume_id, root.file_id) != (self._receipt.root_volume_id, self._receipt.root_file_id):
            raise PermissionError("native runtime root identity changed")

    def _check_receipt(self):
        if read_approved_catalog_receipt(
            self._selection.location, expected_site_id=self.enrollment.site_id, expected_site_schema=_SCHEMA_VERSION,
            additive=self._selection.additive,
        ) != self._receipt:
            raise PermissionError("native runtime enrollment changed")

    @property
    def collector_guard_drained(self):
        return self.pins.reservation.runtime_guard.drained

    @property
    def recovered_writer_launch_id(self) -> str | None:
        """Exact prior writer evidenced by the current fixed Product startup."""
        return self._recovered_writer_launch_id

    def is_recovered_writer(self, launch_id: str) -> bool:
        """Whether this startup proved the selected site's specific writer exited."""
        return launch_id == self.recovered_writer_launch_id or launch_id in self._intermediate_writer_launch_ids

    @property
    def live_static_enrollment(self):
        return TrustedLiveStaticCatalogEnrollment(self.enrollment, self.pins.static_file_id)

    def matches(self, enrollment, launch_id):
        return (enrollment, launch_id) == (self.enrollment, self.launch_id)

    @contextmanager
    def hold_site(self, *, static_write=False, exclusive=False, _local_binding_write=False):
        """Yield (site, root, held) with exact native indexes, root and guard pinned."""
        self._check_receipt()
        p = self.pins
        reservation = replace(p.reservation, runtime_guard=None) if exclusive or (static_write and not _local_binding_write) else p.reservation
        with (
            _reserve_persistent_v2_collector(reservation, approved_static_file_id=p.static_file_id,
                                             approved_tasks_file_id=p.tasks_file_id, native_static_write=static_write) as site,
            pin_persistent_windows_root(self.enrollment.root) as root,
            ExitStack() as held,
        ):
            require_no_pending_publication(self._selection.location.directory)
            self._check_root(root)
            with site.transaction_guard():
                for domain in ("static", "dynamic", "tasks", "history"):
                    identity = self._pin_index(root, site.directory / f"{domain}.sqlite3", held)
                    if identity != getattr(p, f"{domain}_file_id"):
                        raise PermissionError("native runtime index identity changed")
                    with closing(site._open(domain)):
                        pass
                if _pin_raw_object(root, site.directory / "raw", held, directory=True)[1] != p.raw_layer_id:
                    raise PermissionError("native runtime Raw identity changed")
            yield site, root, held
            self._check_receipt()

    @contextmanager
    def hold_local_source(self, site):
        with hold_profile(self) as (_, __, identity, file_id):
            if (identity is None or identity.state != "COMMITTED" or file_id != self._local_profile_id
                    or not read_local_source_identity(site, identity.source_id, identity.generation_id, identity.name)):
                raise PermissionError("current machine-local source provenance unavailable")
            yield identity

    def local_source_state(self):
        """Non-mutating readiness; missing source is not automatic enrollment."""
        try:
            with self.hold_site() as (site, _, __), hold_profile(self) as (_, __, identity, file_id):
                if identity is None:
                    if self._local_profile_id is not None:
                        return "BLOCKED"
                    return "SETUP_REQUIRED"
                if file_id == self._local_profile_id:
                    if identity.state == "COMMITTED" and read_local_source_identity(
                        site, identity.source_id, identity.generation_id, identity.name,
                    ):
                        return "READY"
                    if identity.state == "PENDING" and (
                        self._pending_source_matches(site, identity) or self._pending_source_can_retry(site, identity)
                    ):
                        return "SETUP_REQUIRED"
        except (OSError, ValueError, RuntimeError, TypeError, DatabaseError):
            pass
        return "BLOCKED"

    def read_resident_plan_intent(self, *, include_revoked=False):
        """Return the latest durable explicit resident-plan admission, if any."""
        from netconsole.backend.v2_product_runtime_resident_plan import read_resident_plan_intent

        return read_resident_plan_intent(self, include_revoked=include_revoked)

    def append_resident_plan_event(self, action, *, plan, syslog_revision, source_id, generation_id, prior=None,
                                   mr_targets=None, switch_cycle_id=None, switch_syslog_run_id=None,
                                   plan_generation=None, stop_reason=None):
        """Append one exact-site lifecycle transition under the native admission locks."""
        from netconsole.backend.v2_product_runtime_resident_plan import append_resident_plan_event

        return append_resident_plan_event(
            self, action, plan=plan, syslog_revision=syslog_revision, source_id=source_id,
            generation_id=generation_id, prior=prior, mr_targets=mr_targets, switch_cycle_id=switch_cycle_id,
            switch_syslog_run_id=switch_syslog_run_id, plan_generation=plan_generation, stop_reason=stop_reason,
        )

    @staticmethod
    def _pending_source_matches(site, identity):
        try:
            target = resolve_runtime_target(site, identity.device_id, identity.address_id,
                                            source_id=identity.source_id, generation_id=identity.generation_id)
            return (
                target.local_device_id == identity.local_device_id
                and (identity.expected_endpoint is None or (target.role, target.address) == identity.expected_endpoint)
                and read_local_source_identity(site, identity.source_id, identity.generation_id, identity.name)
            )
        except (OSError, ValueError, RuntimeError):
            return False

    @staticmethod
    def _pending_source_can_retry(site, identity):
        if (identity.expected_endpoint is None or identity.generation_id != 1 or identity.local_device_id != 1
                or next_local_source_id(site) != identity.source_id):
            return False
        target = preview_runtime_target(site, identity.device_id, identity.address_id)
        return (target.role, target.address) == identity.expected_endpoint

    def register_local_source(self, device_id, address_id, *, issued=None):
        """Explicit distinct machine-local source registration; no peer adoption."""
        with self.hold_site(static_write=True) as (site, _, __), site.transaction_guard(), hold_profile(self) as (control, path, existing, file_id):
            if existing is not None:
                if issued is not None and self._parse_peer_descriptor(issued,require_snapshot=True)!=(existing.name,existing.source_id,existing.generation_id):
                    raise PermissionError("pending peer issued identity differs")
                if (file_id != self._local_profile_id
                        or (device_id, address_id) != (existing.device_id, existing.address_id)):
                    raise PermissionError("local source exists or pending commit unconfirmed")
                matches = self._pending_source_matches(site, existing)
                # An exact already-committed peer request can acknowledge a lost response.
                if existing.state == "COMMITTED":
                    if issued is not None and matches:
                        return
                    raise PermissionError("local source exists or pending commit unconfirmed")
                if not matches:
                    if issued is not None or not self._pending_source_can_retry(site, existing):
                        raise PermissionError("local source exists or pending commit unconfirmed")

                    def require_pending_binding(binding):
                        if (binding.source_id, binding.generation_id, binding.local_device_id) != (
                            existing.source_id, existing.generation_id, existing.local_device_id,
                        ) or (binding.role, binding.address) != existing.expected_endpoint:
                            raise PermissionError("retried local source differs from the original pending intent")

                    with pin_pending_profile(self, control, path, existing, file_id):
                        write_local_source_binding(
                            site, source=None, source_name=existing.name, device_id=device_id, address_id=address_id,
                            before_commit=require_pending_binding,
                        )
                    if not self._pending_source_matches(site, existing):
                        raise PermissionError("local source database identity not committed")
                finish_profile(self, control, path, existing, file_id)
                return
            if self._local_profile_id is not None:
                raise PermissionError("local source provenance removed; cannot recreate")
            target = preview_runtime_target(site, device_id, address_id)
            issued_scope=None
            if issued is not None:
                # Field accepts only a user-selected host-issued descriptor
                # before any source/task/history allocation, never renumbers
                # an already collected site or adopts a return-package source.
                name,source,generation=self._parse_peer_descriptor(issued,require_snapshot=True)
                require_fresh_local_source_site(site)
                issued_scope=(source,generation)
            else:
                name=local_source_name()
            pending = None

            def before_commit(binding):
                nonlocal pending
                endpoint = (target.role, target.address) if issued_scope is None else None
                if endpoint is not None and (binding.role, binding.address) != endpoint:
                    raise PermissionError("local source target differs from the original selected endpoint")
                pending = LocalSourceIdentity(binding.source_id, binding.generation_id, name,
                                              binding.device_id, binding.address_id, binding.local_device_id,
                                              "PENDING", endpoint)
                self._local_profile_id = begin_profile(self, control, path, pending)

            write_local_source_binding(site, source=None, source_name=name, device_id=device_id,
                                       address_id=address_id, before_commit=before_commit,issued_source=issued_scope)
            if pending is None or not self._pending_source_matches(site, pending):
                raise PermissionError("local source database identity not committed")
            finish_profile(self, control, path, pending, self._local_profile_id)

    @staticmethod
    def _peer_integer(value):
        import re
        from netconsole.core.v2_integer_identity import require_id
        if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}",value) is None:
            raise ValueError("canonical peer integer required")
        return require_id(int(value))

    def _parse_peer_descriptor(self, value, *, require_snapshot):
        if (type(value) is not dict or set(value)!={"kind","schema","site_id","source_id","generation_id","name","static_snapshot_sha256"}
                or value["kind"]!="netconsole-v2-peer-source" or type(value["schema"]) is not int or value["schema"]!=1
                or value["site_id"]!=str(self.enrollment.site_id) or not _hex(value["static_snapshot_sha256"],64)
                or (require_snapshot and value["static_snapshot_sha256"]!=self.static_receipt.static_snapshot_sha256)
                or type(value["name"]) is not str or not value["name"].startswith("local-collector:") or len(value["name"])>255 or not value["name"].isprintable()):
            raise PermissionError("selected peer descriptor site or snapshot differs")
        return value["name"],self._peer_integer(value["source_id"]),self._peer_integer(value["generation_id"])

    def issue_peer_descriptor(self, display_name):
        if type(display_name) is not str or not 1<=len(display_name.strip())<=200 or not display_name.strip().isprintable():
            raise ValueError("explicit peer computer name required")
        name="local-collector:"+display_name.strip()
        with self.hold_site(static_write=True,exclusive=True) as (site,root,held),hold_profile(self) as (_,__,local,file_id):
            if local is not None and (local.state!="COMMITTED" or file_id!=self._local_profile_id):
                raise PermissionError("local source provenance unconfirmed")
            source,generation=issue_peer_source(site,name,own_source_id=None if local is None else local.source_id)
            return {"kind":"netconsole-v2-peer-source","schema":1,"site_id":str(site.site_id),"source_id":str(source),
                "generation_id":str(generation),"name":name,"static_snapshot_sha256":self.static_receipt.static_snapshot_sha256}

    def describe_peer_device(self,device_id):
        # Field export describes the exact current selected resource ID used
        # by machine return resources (not the collection-local number).
        with self.hold_site() as (site,root,held),self.hold_local_source(site) as source:
            review=review_peer_device(site,device_id)
            return {"kind":"netconsole-v2-peer-device-review","schema":1,"site_id":str(site.site_id),
                    "source_id":str(source.source_id),"generation_id":str(source.generation_id),"source_name":source.name,
                    "remote_device_id":str(device_id),"review":review}

    def confirm_peer_device(self,device_id,descriptor):
        from ipaddress import ip_address
        if (type(descriptor) is not dict or set(descriptor)!={"kind","schema","site_id","source_id","generation_id","source_name","remote_device_id","review"}
                or descriptor["kind"]!="netconsole-v2-peer-device-review" or type(descriptor["schema"]) is not int or descriptor["schema"]!=1
                or descriptor["site_id"]!=str(self.enrollment.site_id) or type(descriptor["source_name"]) is not str
                or len(descriptor["source_name"])>255):
            raise PermissionError("selected peer device descriptor differs")
        review=descriptor["review"]
        if (type(review) is not dict or set(review)!={"name","kind","addresses"} or type(review["name"]) is not str
                or not 1<=len(review["name"])<=255 or review["kind"] not in {"switch","ac","fit_ap","mr","other"}
                or type(review["addresses"]) is not dict or not review["addresses"] or set(review["addresses"])-{"PRIMARY","BACKUP"}
                or any(type(address) is not str or str(ip_address(address))!=address for address in review["addresses"].values())):
            raise ValueError("invalid independently reviewed peer device identity")
        remote,source,generation=(self._peer_integer(descriptor[key]) for key in ("remote_device_id","source_id","generation_id"))
        with self.hold_site(static_write=True,exclusive=True) as (site,root,held),hold_profile(self) as (_,__,local,file_id):
            if local is not None and (file_id!=self._local_profile_id or local.state!="COMMITTED"):
                raise PermissionError("local source provenance unconfirmed")
            bind_reviewed_peer_device(site,source_id=source,generation_id=generation,source_name=descriptor["source_name"],
                remote_device_id=remote,host_device_id=device_id,review=review,own_source_id=None if local is None else local.source_id)

    def preview_target(self, device_id, address_id):
        with self.hold_site() as (site, _, __):
            return preview_runtime_target(site, device_id, address_id)

    def resolve_target(self, device_id, address_id, operation="QUICK_PING"):
        with self.hold_site() as (site, _, __), self.hold_local_source(site) as identity:
            return resolve_runtime_target(site, device_id, address_id,
                                          source_id=identity.source_id, generation_id=identity.generation_id)

    def allocate_target(self, device_id, address_id, operation="QUICK_PING", *, expected_target=None):
        """Bind the local source after verifying any caller-reviewed endpoint under the native guard."""
        with self.hold_site(static_write=True, _local_binding_write=True) as (site, _, __), site.transaction_guard(), self.hold_local_source(site) as identity:
            current = preview_runtime_target(site, device_id, address_id)
            if expected_target is not None and current != expected_target:
                raise PermissionError("runtime collection target differs from the reserved exact endpoint")
            if operation == "HEARTBEAT":
                require_heartbeat_device_drained(site, device_id)
            write_local_source_binding(site, source=(identity.source_id, identity.generation_id),
                                       device_id=device_id, address_id=address_id)
            return resolve_runtime_target(site, device_id, address_id,
                                          source_id=identity.source_id, generation_id=identity.generation_id)

    def prepare_quick_ping(self, device_id, address_id, *, resident_execution=None):
        from netconsole.backend.v2_product_runtime_quick_ping_recovery import retain_runtime_quick_ping_origin

        p = self.pins
        self.allocate_target(device_id, address_id)
        with self.hold_site() as (site, _, __), site.transaction_guard(), self.hold_local_source(site) as identity:
            target = resolve_runtime_target(site, device_id, address_id,
                                            source_id=identity.source_id, generation_id=identity.generation_id)
            _require_history_schema(site)
            if resident_execution is not None:
                resident_execution.require_current(self)
            request, admitted = admit_runtime_quick_ping(
                site, target, runtime_launch_id=self.launch_id, resident_execution=resident_execution,
            )
        scope = TrustedQuickPingApproval(p.reservation, p.tasks_file_id, request)
        preparation = TrustedQuickPingPreparationApproval(scope, p.static_file_id, p.history_file_id, target.address)
        dispatch = TrustedQuickPingDispatchApproval(scope, admitted, target.address)
        try:
            self._check_receipt()
            slots = provision_persistent_quick_ping_raw(dispatch, approved_raw_layer_id=p.raw_layer_id, slot_count=4)
            retain_runtime_quick_ping_origin(self, dispatch, slots)
            return IntegerQuickPingDesktopApplication(
                TrustedQuickPingFactsApproval(dispatch, self.launch_id, p.history_file_id, slots),
                preparation=preparation,
            )
        except BaseException:
            # Preserve partial Raw and consumed integer IDs, never silently retry.
            abandon_persistent_quick_ping_preparation(preparation, admitted)
            raise

    @contextmanager
    def hold_identity(self, *, verify_exit=True):
        """Keep indexes and Raw location pinned across the actual native owner.

        The owner itself takes the exclusive collector guard, so this context
        never acquires another guard or opens writable SQLite handles.
        """
        self._check_receipt()
        with pin_persistent_windows_root(self.enrollment.root) as root, ExitStack() as held:
            self._check_root(root)
            directory = self.enrollment.root / str(self.enrollment.site_id)
            for domain in ("static", "dynamic", "tasks", "history"):
                if self._pin_index(root, directory / f"{domain}.sqlite3", held) != getattr(self.pins, f"{domain}_file_id"):
                    raise PermissionError("native runtime index identity changed")
            if _pin_raw_object(root, directory / "raw", held, directory=True)[1] != self.pins.raw_layer_id:
                raise PermissionError("native runtime Raw identity changed")
            yield
            if verify_exit:
                self._check_receipt()

    def require_current(self):
        with self.hold_identity():
            pass

    def revalidate_quick_ping(self, approval):
        with self.hold_site():
            if approval.start.scope.reservation != self.pins.reservation or (
                approval.launch_id, approval.history_file_id, approval.start.scope.tasks_file_id
            ) != (self.launch_id, self.pins.history_file_id, self.pins.tasks_file_id):
                raise PermissionError("runtime Quick Ping readback scope changed")
        return approval


    @contextmanager
    def hold_static_mutation(self):
        """Exact selected-site native writer reservation without pinning READY read-only.

        The normal collector reservation pins READY against writes, so it
        cannot publish a Static generation. Keep the same exact index/root
        identity checks and exclusive native guard, but let the catalog
        writer hold the marker's own exclusive writable handle.
        """
        with self.hold_identity(verify_exit=False), pin_persistent_windows_root(self.enrollment.root) as root, ExitStack() as held:
            self._check_root(root)
            directory = self.enrollment.root / str(self.enrollment.site_id)
            _pin_raw_object(root, directory, held, directory=True)
            guard, identity = root.api.open_checked(
                directory / _GUARD, held, directory=False, read_control=True, raw_writer=True,
            )
            root.acl.check(guard, protected=False)
            if (f"{int(identity.volume):016x}", bytes(identity.file_id).hex()) != (
                root.volume_id, self.pins.reservation.guard_file_id,
            ) or root.api.snapshot_length(guard, 0) != 0:
                raise PermissionError("ordinary metadata mutation guard changed")
            self._check_receipt()
            # The existing identity lease pins the four indexes. Qualify
            # their v3 identities under the exclusive guard before yield.
            closed = Event()
            held.callback(closed.set)
            view = _ReadOnlySite(directory, self.enrollment.site_id, closed)
            for domain in view.domains:
                with closing(view._open(domain)):
                    pass
            yield

    def accept_static_successor(self, previous, successor, *, recoverable_publication=False):
        """Renew only the selected fully published and independently re-read generation."""
        from hashlib import sha256
        from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
        from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
        from netconsole.repositories.v2_persistent_catalog import _ready_marker, _MAX_MARKER

        if (
            previous != self._receipt or type(successor) is not ApprovedCatalogReceipt
            or (successor.root, successor.root_volume_id, successor.root_file_id, successor.site_id,
                successor.site_schema, successor.primary_site_id, successor.primary_ready_marker_sha256) != (
                previous.root, previous.root_volume_id, previous.root_file_id, previous.site_id,
                previous.site_schema, previous.primary_site_id, previous.primary_ready_marker_sha256)
            or read_approved_catalog_receipt(
                self._selection.location, expected_site_id=previous.site_id, expected_site_schema=_SCHEMA_VERSION,
                additive=self._selection.additive,
            ) != successor
        ):
            raise PermissionError("ordinary metadata successor enrollment differs")
        renewed = replace(self.enrollment, approved_ready_marker_sha256=successor.ready_marker_sha256,
                          approved_snapshot_sha256=successor.static_snapshot_sha256)
        from contextlib import nullcontext
        from netconsole.backend.v2_persistent_catalog_writer import hold_additive_writer_anchor
        from netconsole.backend.v2_product_primary_anchor import publish_site_static_successor
        from netconsole.repositories.v2_persistent_catalog import _ADDITIVE_MARKER
        anchor_context = hold_additive_writer_anchor(self._selection,successor,renewed) if self._selection.additive else nullcontext()
        with anchor_context, pin_persistent_windows_root(successor.root) as root, ExitStack() as held:
            self._check_root(root)
            selected_marker = successor.root / str(successor.site_id) / _ADDITIVE_MARKER if self._selection.additive else successor.root / ".netconsole-v2-persistent"
            marker, _ = _pin_raw_object(root, selected_marker, held)
            raw = root.api.read_snapshot(marker, root.api.snapshot_length(marker, _MAX_MARKER))
            _ready_marker(renewed, raw, root.volume_id, root.file_id)
            if self._pin_index(root,successor.root/str(successor.site_id)/"static.sqlite3",held)!=self.pins.static_file_id:
                raise PermissionError("ordinary metadata successor native Static identity differs")
            if sha256(_static_snapshot(PersistentIntegerSite(successor.root, successor.site_id))).hexdigest() != successor.static_snapshot_sha256:
                raise PermissionError("ordinary metadata successor Static digest differs")
            publish_site_static_successor(self._selection, previous, successor, atomic=recoverable_publication)
        self._receipt = successor
        self.enrollment = renewed
        guard_id = self.pins.reservation.guard_file_id
        self.pins = replace(self.pins, reservation=ApprovedV2CollectorReservation(
            renewed, guard_id, RuntimeCollectorGuard(renewed, guard_id, self.pins.static_file_id),
        ))

    def metadata_writer(self):
        from netconsole.backend.v2_persistent_catalog_writer import PersistentCatalogWriteOwner, hold_additive_writer_anchor
        from netconsole.backend.v2_product_primary_anchor import validate_primary_dependents

        try:
            if self._selection.additive:
                with hold_additive_writer_anchor(self._selection,self._receipt,self.enrollment):
                    pass
            else:
                validate_primary_dependents(self._selection, self._receipt)
        except (OSError, ValueError, RuntimeError) as exc:
            raise PermissionError("primary dependent site proof unavailable") from exc
        return PersistentCatalogWriteOwner(self.enrollment, self._selection, self._receipt, self.launch_id)

    @property
    def static_receipt(self):
        return self._receipt


def provision_finite_raw(root, site, held, *, operation_directory, session_id):
    """Create a bounded unique Raw pair under caller-held native site/Raw pins."""
    from netconsole.core.v2_integer_identity import require_id

    if operation_directory not in {"mr_mesh_link", "mr_mesh_switch_history", "mr_channel_busy", "mr_radio_statistics", "ac_mesh_link", "switch_lldp", "switch_port_inventory",
                                   "fit_ap_optical", "ac_fit_ap_resources", "config_snapshot", "config_save_force",
                                   "device_diagnostic"}:
        raise ValueError("unsupported finite Raw operation")
    require_id(session_id)
    raw = site.directory / "raw"
    base = raw / operation_directory
    try:
        base.mkdir()
    except FileExistsError:
        pass
    _, raw_id = _pin_raw_object(root, raw, held, directory=True)
    _, base_id = _pin_raw_object(root, base, held, directory=True)
    scoped = base / f"session-{session_id}"
    scoped.mkdir()
    _, directory_id = _pin_raw_object(root, scoped, held, directory=True)
    identities = {root.file_id, raw_id, base_id, directory_id}
    if len(identities) != 4:
        raise ValueError("finite Raw directories alias")
    files = []
    sequences = (1, 2) if operation_directory == "config_save_force" else (1,)
    paths = tuple(path for sequence in sequences for path in (scoped / f"{sequence}.raw", scoped / f"{sequence}.receipt"))
    with ExitStack() as writers:
        for path in paths:
            handle, identity = root.api.create_empty_raw_slot(path, writers)
            root.acl.check(handle, protected=False)
            file_id = bytes(identity.file_id).hex()
            if f"{int(identity.volume):016x}" != root.volume_id or file_id in identities:
                raise ValueError("finite Raw file aliases or crossed volume")
            if root.api.snapshot_length(handle, 0) != 0:
                raise ValueError("finite Raw slot not empty")
            _write_marker_handle(handle, b"")
            identities.add(file_id)
            files.append(file_id)
    for path, expected in zip(paths, files, strict=True):
        with ExitStack() as verify:
            handle, actual = _pin_raw_object(root, path, verify)
            if actual != expected or root.api.snapshot_length(handle, 0) != 0:
                raise ValueError("finite Raw slot readback changed")
    return directory_id, *files
