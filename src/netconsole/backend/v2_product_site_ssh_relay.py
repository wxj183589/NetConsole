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
from netconsole.services.v2_site_ssh_relay import SiteSshRelayConfiguration
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile


_MAX_RECORD_BYTES = 32768


def _wire(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class SiteSshRelayConfigurationUnreadable(PermissionError):
    """A protected relay record exists but could not be authenticated."""


class ProductSiteSshRelayStore:
    """Use the selected site's independently verified native lifetime pins."""

    def __init__(self, runtime):
        self._runtime = runtime

    @contextmanager
    def _hold(self, site_id: int):
        require_id(site_id)
        runtime = self._runtime
        receipt, location = runtime.static_receipt, runtime._selection.location
        with runtime.hold_site() as (site, _, __):
            if site.site_id != site_id or receipt.site_id != site_id:
                raise PermissionError("V2 SSH relay requires the exact admitted site")
            scope = {
                "kind": "netconsole-v2-site-ssh-relay", "schema": 1, "site_id": str(site_id),
                "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
                "control_volume_id": location.volume_id, "control_file_id": location.file_id,
            }
            with _protected_profile(location.directory) as control:
                if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                    raise PermissionError("V2 SSH relay Control identity changed")
                yield control, location.directory / f"site-ssh-relay-{site_id}.json", scope

    @staticmethod
    def _read(control, handle) -> bytes:
        return control.api.read_snapshot(handle, control.api.snapshot_length(handle, _MAX_RECORD_BYTES))

    @staticmethod
    def _decode(record: bytes, scope) -> SiteSshRelayConfiguration | None:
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
            if config is None:
                return None
            return SiteSshRelayConfiguration(**config)
        except (ValueError, TypeError, RuntimeError, OSError, UnicodeError):
            raise SiteSshRelayConfigurationUnreadable("V2 SSH relay configuration unreadable") from None

    def resolve(self, site_id: int) -> SiteSshRelayConfiguration | None:
        with self._hold(site_id) as (control, path, scope), ExitStack() as held:
            try:
                handle, _ = _pin_raw_object(control, path, held)
            except FileNotFoundError:
                return None
            return self._decode(self._read(control, handle), scope)

    def save(self, site_id: int, config: SiteSshRelayConfiguration, *, replace_existing: bool = False) -> None:
        if type(config) is not SiteSshRelayConfiguration or type(replace_existing) is not bool:
            raise ValueError("explicit V2 SSH relay configuration required")
        self._write(site_id, config, replace_existing=replace_existing)

    def disable(self, site_id: int) -> None:
        self._write(site_id, None, replace_existing=True)

    def _write(self, site_id, config, *, replace_existing):
        with self._hold(site_id) as (control, path, scope):
            plaintext = _wire(asdict(config) if config is not None else None)
            cipher = protect_windows_data(plaintext, _wire(scope))
            record = _wire({"scope": scope, "ciphertext": b64encode(cipher).decode("ascii")})
            if not 1 <= len(record) <= _MAX_RECORD_BYTES:
                raise ValueError("V2 SSH relay configuration size rejected")
            with ExitStack() as held:
                try:
                    handle, identity = _pin_raw_object(control, path, held, write=True)
                except FileNotFoundError:
                    if config is None:
                        return
                    handle, identity = _create_file(control, path, held, {control.file_id, self._runtime.pins.static_file_id})
                else:
                    if not replace_existing and self._decode(self._read(control, handle), scope) is not None:
                        raise PermissionError("explicit V2 SSH relay configuration replacement required")
                _write_marker_handle(handle, record)
            with ExitStack() as held:
                handle, actual = _pin_raw_object(control, path, held)
                if (actual != identity or self._read(control, handle) != record
                        or self._decode(record, scope) != config):
                    raise PermissionError("V2 SSH relay configuration write readback unconfirmed")
