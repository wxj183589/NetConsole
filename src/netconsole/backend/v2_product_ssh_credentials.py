"""Machine-private V2 SSH configuration (not a collection authorization).

Only the first-party parent/child owner may call these methods. The exact
registered current address is resolved while native site and CONTROL pins
remain held. Passwords never enter Static, the renderer, exchange or logs.
"""
from base64 import b64decode, b64encode
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.windows_dpapi import protect_windows_data, unprotect_windows_data
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

_MAX = 32768


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True, slots=True)
class SshConfiguration:
    port: int
    username: str = field(repr=False)
    password: str = field(repr=False)

    def __post_init__(self):
        if (type(self.port) is not int or not 1 <= self.port <= 65535
                or type(self.username) is not str or not 1 <= len(self.username) <= 255
                or type(self.password) is not str or not 1 <= len(self.password) <= 1024
                or any(c in self.username + self.password for c in "\0\r\n")):
            raise ValueError("invalid SSH configuration")


def _encode_config(config):
    return _wire({"port": config.port, "username": config.username, "password": config.password})


def _decode_config(raw):
    try:
        value = json.loads(raw)
        if type(value) is not dict or set(value) != {"port", "username", "password"} or _wire(value) != raw:
            raise ValueError
        return SshConfiguration(**value)
    except (ValueError, TypeError, UnicodeError):
        raise PermissionError("local SSH configuration unreadable") from None


class ProductSshCredentialStore:
    def __init__(self, runtime):
        self._runtime = runtime

    @contextmanager
    def _hold(self, device_id, address_id):
        device_id, address_id = require_id(device_id), require_id(address_id)
        runtime = self._runtime
        receipt, location = runtime.static_receipt, runtime._selection.location
        with runtime.hold_site() as (site, _, __):
            try:
                target = preview_runtime_target(site, device_id, address_id)
            except PermissionError as exc:
                raise PermissionError("current exact SSH target unavailable") from exc
            if target.role not in {"PRIMARY", "BACKUP"}:
                raise PermissionError("current exact SSH target unavailable")
            scope = {
                "kind": "netconsole-v2-local-ssh-credential", "schema": 1,
                "site_id": str(receipt.site_id), "device_id": str(device_id), "address_id": str(address_id),
                "device_kind": target.kind, "role": target.role, "address": target.address,
                "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
                "static_file_id": runtime.pins.static_file_id,
                "control_volume_id": location.volume_id, "control_file_id": location.file_id,
            }
            with _protected_profile(location.directory) as control:
                if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                    raise PermissionError("local SSH CONTROL identity changed")
                path = location.directory / f"local-ssh-credential-{receipt.site_id}-{device_id}-{address_id}.json"
                yield control, path, scope, target.role_revision

    @staticmethod
    def _read(control, handle):
        return control.api.read_snapshot(handle, control.api.snapshot_length(handle, _MAX))

    @staticmethod
    def _decode(raw, scope, role_revision=None):
        try:
            record = json.loads(raw)
            if type(record) is not dict or set(record) != {"scope", "ciphertext"} or _wire(record) != raw:
                raise ValueError
            # A verified Static role swap preserves the exact endpoint. Verify
            # every original pin and authenticate with the original DPAPI scope.
            entropy = _wire(scope)
            recorded = _wire(record["scope"])
            if recorded != entropy:
                previous_role = "BACKUP" if scope["role"] == "PRIMARY" else "PRIMARY"
                if role_revision is None or recorded != _wire(scope | {"role": previous_role}):
                    raise ValueError
                entropy = recorded
            if record["ciphertext"] is None:
                return None
            cipher = b64decode(record["ciphertext"], validate=True)
            if not cipher:
                raise ValueError
            return _decode_config(unprotect_windows_data(cipher, entropy))
        except (ValueError, TypeError, RuntimeError, OSError, UnicodeError):
            raise PermissionError("local SSH configuration unreadable") from None

    @staticmethod
    def _scope_key(scope, role_revision):
        if role_revision is not None:
            scope = scope | {"role_revision": str(role_revision)}
        return sha256(_wire(scope)).hexdigest()

    def _read_configuration(self, control, path, scope, role_revision):
        with ExitStack() as held:
            try:
                handle, _ = _pin_raw_object(control, path, held)
            except FileNotFoundError:
                return None
            return self._decode(self._read(control, handle), scope, role_revision)

    def resolve(self, device_id, address_id, *, expected_scope=None):
        """Private use only; this is not a network connection or admission grant."""
        with self._hold(device_id, address_id) as (control, path, scope, role_revision):
            if expected_scope is not None and self._scope_key(scope, role_revision) != expected_scope:
                raise PermissionError("local SSH target scope changed")
            return self._read_configuration(control, path, scope, role_revision)

    def status(self, device_id, address_id):
        with self._hold(device_id, address_id) as (control, path, scope, role_revision):
            try:
                configured, unreadable = self._read_configuration(control, path, scope, role_revision) is not None, False
            except PermissionError:
                configured, unreadable = False, True
            return {key: scope[key] for key in ("site_id", "device_id", "address_id", "role", "address")} | {
                "scope_key": self._scope_key(scope, role_revision), "configured": configured, "unreadable": unreadable,
            }

    def configured(self, device_id, address_id):
        return self.resolve(device_id, address_id) is not None

    def save(self, device_id, address_id, configuration, *, replace_existing=False, expected_scope=None):
        if type(configuration) is not SshConfiguration or type(replace_existing) is not bool:
            raise ValueError("explicit valid SSH configuration required")
        self._write(device_id, address_id, configuration, replace_existing=replace_existing, expected_scope=expected_scope)

    def reset(self, device_id, address_id, *, expected_scope=None):
        """Explicitly discard the encrypted payload; do not delete a protected path."""
        self._write(device_id, address_id, None, replace_existing=True, expected_scope=expected_scope)

    def _write(self, device_id, address_id, config, *, replace_existing, expected_scope):
        with self._hold(device_id, address_id) as (control, path, scope, role_revision):
            if expected_scope is not None and expected_scope != self._scope_key(scope, role_revision):
                raise PermissionError("local SSH target scope changed")
            cipher = None if config is None else b64encode(
                protect_windows_data(_encode_config(config), _wire(scope))).decode("ascii")
            raw = _wire({"scope": scope, "ciphertext": cipher})
            if not 1 <= len(raw) <= _MAX:
                raise ValueError("local SSH configuration size rejected")
            with ExitStack() as held:
                try:
                    handle, identity = _pin_raw_object(control, path, held, write=True)
                except FileNotFoundError:
                    if config is None:
                        return
                    handle, identity = _create_file(
                        control, path, held, {control.file_id, scope["static_file_id"]})
                else:
                    if not replace_existing and self._decode(self._read(control, handle), scope, role_revision) is not None:
                        raise PermissionError("explicit SSH configuration replacement required")
                _write_marker_handle(handle, raw)
            with ExitStack() as held:
                handle, actual = _pin_raw_object(control, path, held)
                if actual != identity or self._read(control, handle) != raw:
                    raise PermissionError("local SSH configuration write readback unconfirmed")
                if self._decode(raw, scope) != config:
                    raise PermissionError("local SSH configuration write readback unconfirmed")


def local_ssh_private_command(message, *, store, site_id, launch_id, running, output, coordinators=None):
    """Private parent stream only. No plaintext in status, errors or return events."""
    operations = {
        "local-ssh-status": "status", "local-ssh-save": "save", "local-ssh-reset": "reset",
        "local-ssh-use-prepared": "use",
    }
    if type(message) is not dict or type(message.get("command")) is not str:
        return False
    command = message["command"]
    if command not in operations:
        return False
    request_id = message.get("request_id")
    result = {"event": command, "request_id": request_id, "status": "failed"}
    try:
        if type(request_id) is not str or re.fullmatch(r"[0-9a-f]{32}",request_id) is None:
            return True
        common = {"command", "request_id", "site_id", "launch_id", "device_id", "address_id"}
        op = operations[command]
        extras = set() if op == "status" else {"scope_key"}
        if op == "save":
            extras |= {"port","username","password","replace_existing"}
        elif op == "use":
            extras |= {"operation","scope"}
        if (store is None or not running() or message.keys() != common | extras
                or (message["site_id"],message["launch_id"]) != (str(site_id),launch_id)):
            raise PermissionError("local SSH private scope changed")
        ids = (message["device_id"],message["address_id"])
        if any(type(v) is not str or re.fullmatch(r"[1-9][0-9]{0,18}",v) is None for v in ids):
            raise ValueError("current native integer selectors required")
        target = tuple(require_id(int(v)) for v in ids)
        if op == "status":
            result["credential"] = store.status(*target)
        else:
            key = message["scope_key"]
            if type(key) is not str or re.fullmatch(r"[0-9a-f]{64}",key) is None:
                raise ValueError("exact confirmed credential scope required")
            if op == "save":
                value = SshConfiguration(message["port"],message["username"],message["password"])
                store.save(*target,value,replace_existing=message["replace_existing"],expected_scope=key)
            elif op == "reset":
                store.reset(*target,expected_scope=key)
            else:
                operation = {
                    "fit-ap":"FIT_AP_OPTICAL", "switch-lldp":"SWITCH_LLDP",
                    "switch-port-inventory":"SWITCH_PORT_INVENTORY",
                    "config-snapshot":"CONFIG_SNAPSHOT",
                    "ac-fit-ap-resources":"AC_FIT_AP_RESOURCES",
                    "mr-mesh-link":"MR_MESH_LINK","mr-mesh-switch-history":"MR_MESH_SWITCH_HISTORY",
                    "mr-channel-busy":"MR_CHANNEL_BUSY", "mr-radio-statistics":"MR_RADIO_STATISTICS", "ac-mesh-link":"AC_MESH_LINK",
                }.get(message["operation"])
                coordinator = (coordinators or {}).get(operation)
                scope = message["scope"]
                if (coordinator is None or not coordinator.has_request(request_id)
                        or type(scope) is not dict
                        or (scope.get("site_id"),scope.get("launch_id"),scope.get("address_id")) !=
                            (str(site_id),launch_id,str(target[1]))
                        or (scope.get("fit_ap_id") if operation=="FIT_AP_OPTICAL" else
                            scope.get("ac_id") if operation=="AC_FIT_AP_RESOURCES" else scope.get("device_id")) != str(target[0])):
                    raise PermissionError("saved credential requires exact prepared native target")
                current = store.status(*target)
                if (current["scope_key"],current["role"],current["address"],current["configured"]) != (
                        key,scope.get("role"),scope.get("address"),True):
                    raise PermissionError("saved credential scope changed")
                value = store.resolve(*target,expected_scope=key)
                if value is None:
                    raise PermissionError("saved credential unavailable")
                coordinator.provide(request_id,scope,value.port,value.username,value.password)
        result["status"] = "accepted"
    except (OSError, ValueError, RuntimeError, TypeError, DatabaseError):
        pass
    finally:
        message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n")
    output.flush()
    return True
