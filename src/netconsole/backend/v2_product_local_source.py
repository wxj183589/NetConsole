"""One-time machine-private source provenance; never a per-operation grant."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import json
import socket

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

_FILENAME = "local-collector-source.json"


@dataclass(frozen=True, slots=True)
class LocalSourceIdentity:
    source_id: int
    generation_id: int
    name: str


def _metadata(runtime):
    receipt, selection, pins = runtime._receipt, runtime._selection, runtime.pins
    return dict(kind="netconsole-v2-local-collector-source", schema=1, site_id=str(receipt.site_id),
                root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
                static_file_id=pins.static_file_id, guard_file_id=pins.reservation.guard_file_id,
                control_volume_id=selection.location.volume_id, control_file_id=selection.location.file_id)


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


@contextmanager
def hold_profile(runtime):
    location = runtime._selection.location
    with _protected_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("local source CONTROL identity changed")
        path = location.directory / _FILENAME
        try:
            handle, file_id = _pin_raw_object(control, path, held)
        except FileNotFoundError:
            yield control, path, None, None
            return
        raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
        value = json.loads(raw.decode("utf-8"))
        expected = _metadata(runtime)
        if (type(value) is not dict or value.keys() != expected.keys() | {"source_id", "generation_id", "name"}
                or _wire(value) != raw or any(value[k] != v for k, v in expected.items())
                or type(value["name"]) is not str or not value["name"].startswith("local-collector:")
                or len(value["name"]) > 255):
            raise PermissionError("invalid local source provenance")
        yield control, path, LocalSourceIdentity(decode_id(value["source_id"]), decode_id(value["generation_id"]), value["name"]), file_id


def local_source_name():
    # The OS hostname is diagnostic, never an identity selector or credential.
    host = socket.gethostname()
    return "local-collector:" + "".join(c for c in host if c.isprintable())[:220]


def publish_first_profile(runtime, control, path, identity):
    """CREATE_NEW after committed source row; ambiguous commit stays fenced."""
    value = _metadata(runtime)
    value.update(source_id=encode_id(identity.source_id), generation_id=encode_id(identity.generation_id), name=identity.name)
    payload = _wire(value)
    with ExitStack() as write:
        handle, file_id = _create_file(
            control, path, write, {control.file_id, runtime.pins.static_file_id, runtime.pins.reservation.guard_file_id},
        )
        _write_marker_handle(handle, payload)
    with ExitStack() as read:
        handle, actual = _pin_raw_object(control, path, read)
        if actual != file_id or control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(payload))) != payload:
            raise PermissionError("local source provenance readback unconfirmed")
    return file_id
