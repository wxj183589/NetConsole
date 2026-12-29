"""Private Control storage for one exact V2 site's SSH jump configuration."""

from base64 import b64decode, b64encode
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
import json

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.windows_dpapi import protect_windows_data, unprotect_windows_data
from netconsole.services.v2_site_ssh_relay import SiteSshRelayConfiguration, SiteSshRelayRoute, SiteSshTargetKey
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile


_MAX_RECORD_BYTES = 32768


def _wire(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class SiteSshRelayConfigurationUnreadable(PermissionError):
    """A protected relay record exists but could not be authenticated."""


class ProductSiteSshRelayStore:
    """Private Control records used within a caller-held native Catalog scope."""

    def __init__(self, selection, receipt):
        self._selection, self._receipt = selection, receipt

    @contextmanager
    def _hold(self, site_id: int, *, target=None):
        require_id(site_id)
        receipt, location = self._receipt, self._selection.location
        if receipt.site_id != site_id or self._selection.site_id != site_id:
            raise PermissionError("V2 SSH relay requires the exact admitted site")
        scope = {
            "kind": "netconsole-v2-site-ssh-relay", "schema": 1, "site_id": str(site_id),
            "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
            "control_volume_id": location.volume_id, "control_file_id": location.file_id,
        }
        name = f"site-ssh-relay-{site_id}.json"
        if target is not None:
            device_id, address_id, role, address, port = target
            scope.update(kind="netconsole-v2-ssh-target-key", device_id=str(device_id), address_id=str(address_id),
                         role=role, address=address, port=port)
            name = f"site-ssh-target-{site_id}-{device_id}-{address_id}-{port}.json"
        with _protected_profile(location.directory) as control:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("V2 SSH relay Control identity changed")
            yield control, location.directory / name, scope

    @staticmethod
    def _read(control, handle) -> bytes:
        return control.api.read_snapshot(handle, control.api.snapshot_length(handle, _MAX_RECORD_BYTES))

    @staticmethod
    def _decode(record: bytes, scope):
        try:
            value = json.loads(record)
            if (type(value) is not dict or value.keys() != {"scope", "ciphertext"}
                    or value["scope"] != scope or _wire(value) != record):
                raise ValueError
            cipher = b64decode(value["ciphertext"], validate=True)
            if not cipher:
                raise ValueError
            plaintext = unprotect_windows_data(cipher, _wire(scope))
            config = json.loads(plaintext)
            if _wire(config) != plaintext:
                raise ValueError
            if scope["kind"] == "netconsole-v2-ssh-target-key":
                return SiteSshTargetKey(scope["address"], scope["port"], config)
            if config is None:
                return None
            return SiteSshRelayConfiguration(**config)
        except (ValueError, TypeError, RuntimeError, OSError, UnicodeError):
            raise SiteSshRelayConfigurationUnreadable("V2 SSH relay configuration unreadable") from None

    def _resolve(self, site_id: int, *, target=None):
        with self._hold(site_id, target=target) as (control, path, scope), ExitStack() as held:
            try:
                handle, _ = _pin_raw_object(control, path, held)
            except FileNotFoundError:
                return None
            return self._decode(self._read(control, handle), scope)

    def resolve(self, site_id: int) -> SiteSshRelayConfiguration | None:
        return self._resolve(site_id)

    def resolve_for_credential(self, credential) -> SiteSshRelayRoute | None:
        approval = credential.target
        request = approval.request
        jump = self.resolve(request.site_id)
        if jump is None:
            return None
        scope = (request.fit_ap_id, request.address_id, request.role, approval.approved_address, credential.port)
        key = self._resolve(request.site_id, target=scope)
        if key is None:
            raise SiteSshRelayConfigurationUnreadable("V2 SSH target host key approval unavailable")
        return SiteSshRelayRoute(jump, key)

    def save(self, site_id: int, config: SiteSshRelayConfiguration, *, replace_existing: bool = False) -> None:
        if type(config) is not SiteSshRelayConfiguration or type(replace_existing) is not bool:
            raise ValueError("explicit V2 SSH relay configuration required")
        self._write(site_id, asdict(config), config, replace_existing=replace_existing)

    def disable(self, site_id: int) -> None:
        self._write(site_id, None, None, replace_existing=True)

    def save_target(self, site_id: int, target, key: SiteSshTargetKey, *, replace_existing: bool = False) -> None:
        if (type(key) is not SiteSshTargetKey or type(replace_existing) is not bool or target.kind != "fit_ap"
                or target.address != key.address or target.role not in {"PRIMARY", "BACKUP"}):
            raise PermissionError("V2 SSH target key requires an exact current FIT-AP address")
        scope = (require_id(target.device_id), require_id(target.address_id), target.role, target.address, key.port)
        self._write(site_id, key.fingerprint, key, replace_existing=replace_existing, target=scope)

    def _write(self, site_id, payload, expected, *, replace_existing, target=None):
        with self._hold(site_id, target=target) as (control, path, scope):
            plaintext = _wire(payload)
            cipher = protect_windows_data(plaintext, _wire(scope))
            record = _wire({"scope": scope, "ciphertext": b64encode(cipher).decode("ascii")})
            if not 1 <= len(record) <= _MAX_RECORD_BYTES:
                raise ValueError("V2 SSH relay configuration size rejected")
            with ExitStack() as held:
                try:
                    handle, identity = _pin_raw_object(control, path, held, write=True)
                except FileNotFoundError:
                    if expected is None:
                        return
                    handle, identity = _create_file(control, path, held, {control.file_id, self._receipt.root_file_id})
                else:
                    if not replace_existing and self._decode(self._read(control, handle), scope) is not None:
                        raise PermissionError("explicit V2 SSH relay configuration replacement required")
                _write_marker_handle(handle, record)
            with ExitStack() as held:
                handle, actual = _pin_raw_object(control, path, held)
                if (actual != identity or self._read(control, handle) != record
                        or self._decode(record, scope) != expected):
                    raise PermissionError("V2 SSH relay configuration write readback unconfirmed")
