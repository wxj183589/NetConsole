"""One-time machine-private source provenance; never a per-operation grant."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from ipaddress import ip_address
import json
import socket

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

def profile_filename(site_id):
    return f"local-collector-source-{site_id}.json"


@dataclass(frozen=True, slots=True)
class LocalSourceIdentity:
    source_id: int
    generation_id: int
    name: str
    device_id: int
    address_id: int
    local_device_id: int
    state: str
    expected_endpoint: tuple[str, str] | None = None


def _metadata(runtime):
    receipt, selection, pins = runtime._receipt, runtime._selection, runtime.pins
    return dict(kind="netconsole-v2-local-collector-source", schema=1, site_id=str(receipt.site_id),
                root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
                static_file_id=pins.static_file_id, guard_file_id=pins.reservation.guard_file_id,
                control_volume_id=selection.location.volume_id, control_file_id=selection.location.file_id)


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _payload(runtime, identity):
    value = _metadata(runtime)
    value.update(name=identity.name, state=identity.state)
    if identity.expected_endpoint is not None:
        role, address = identity.expected_endpoint
        value["expected_endpoint"] = {"role": role, "address": address}
    for field in ("source_id", "generation_id", "device_id", "address_id", "local_device_id"):
        value[field] = encode_id(getattr(identity, field))
    return _wire(value)


@contextmanager
def hold_profile(runtime):
    location = runtime._selection.location
    with _protected_profile(location.directory) as control:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("local source CONTROL identity changed")
        path = location.directory / profile_filename(runtime.enrollment.site_id)
        with ExitStack() as held:
            try:
                handle, file_id = _pin_raw_object(control, path, held)
            except FileNotFoundError:
                identity = file_id = None
            else:
                raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
                value = json.loads(raw.decode("utf-8"))
                expected = _metadata(runtime)
                fields = expected.keys() | {
                    "source_id", "generation_id", "name", "device_id", "address_id", "local_device_id", "state",
                }
                if (type(value) is not dict or value.keys() not in (fields, fields | {"expected_endpoint"})
                        or _wire(value) != raw or any(value[k] != v for k, v in expected.items())
                        or type(value["name"]) is not str or not value["name"].startswith("local-collector:")
                        or len(value["name"]) > 255 or value["state"] not in {"PENDING", "COMMITTED"}):
                    raise PermissionError("invalid local source provenance")
                endpoint = None
                if "expected_endpoint" in value:
                    target = value["expected_endpoint"]
                    if (value["state"] != "PENDING" or type(target) is not dict or set(target) != {"role", "address"}
                            or target["role"] not in ("PRIMARY", "BACKUP") or type(target["address"]) is not str
                            or str(ip_address(target["address"])) != target["address"]):
                        raise PermissionError("invalid pending local source endpoint")
                    endpoint = (target["role"], target["address"])
                identity = LocalSourceIdentity(
                    decode_id(value["source_id"]), decode_id(value["generation_id"]), value["name"],
                    decode_id(value["device_id"]), decode_id(value["address_id"]),
                    decode_id(value["local_device_id"]), value["state"], endpoint,
                )
            # A committed profile remains pinned against mutation for an actual collection.
            if identity is not None and identity.state == "COMMITTED":
                yield control, path, identity, file_id
                return
        # A PENDING profile may be transitioned ONLY by reopening the exact
        # native file ID, validating its prior bytes, and writing same handle.
        yield control, path, identity, file_id


def local_source_name():
    # The OS hostname is diagnostic, never an identity selector or credential.
    host = socket.gethostname()
    return "local-collector:" + "".join(c for c in host if c.isprintable())[:220]


def begin_profile(runtime, control, path, identity):
    """Exclusive persistent intent before source transaction COMMIT."""
    if identity.state != "PENDING":
        raise ValueError("local source creation requires pending intent")
    payload = _payload(runtime, identity)
    with ExitStack() as write:
        handle, file_id = _create_file(
            control, path, write, {control.file_id, runtime.pins.static_file_id, runtime.pins.reservation.guard_file_id},
        )
        _write_marker_handle(handle, payload)
    with ExitStack() as read:
        handle, actual = _pin_raw_object(control, path, read)
        if actual != file_id or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(payload))) != payload:
            raise PermissionError("local source pending intent readback unconfirmed")
    return file_id


@contextmanager
def pin_pending_profile(runtime, control, path, identity, expected_file_id):
    """Keep the original intent pinned until the retried Static commit ends."""
    if identity.state != "PENDING":
        raise ValueError("local source intent not pending")
    pending = _payload(runtime, identity)
    with ExitStack() as read:
        handle, file_id = _pin_raw_object(control, path, read)
        if file_id != expected_file_id or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(pending))) != pending:
            raise PermissionError("local source pending intent changed")
        yield


def finish_profile(runtime, control, path, identity, expected_file_id):
    """Publish exact committed source after independent SQLite readback."""
    if identity.state != "PENDING":
        raise ValueError("local source intent not pending")
    pending = _payload(runtime, identity)
    committed = _payload(runtime, replace(identity, state="COMMITTED", expected_endpoint=None))
    with ExitStack() as write:
        handle, file_id = _pin_raw_object(control, path, write, write=True)
        if file_id != expected_file_id or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(pending))) != pending:
            raise PermissionError("local source pending intent changed")
        _write_marker_handle(handle, committed)
    with ExitStack() as read:
        handle, actual = _pin_raw_object(control, path, read)
        if actual != file_id or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(committed))) != committed:
            raise PermissionError("local source committed intent readback unconfirmed")
