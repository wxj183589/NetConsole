from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from netconsole.models.device import Device
from netconsole.services import device_config_deployment as deployment


PORTS = ("Ten-GigabitEthernet1/0/51", "Ten-GigabitEthernet1/0/52")
COMMANDS = tuple(command for name in PORTS for command in (f"interface {name}", "description Stage42", "quit"))


@pytest.mark.parametrize("commands", [
    ("save force",), ("reload",), ("interface Vlan-interface1", "description test", "quit"),
    ("interface GigabitEthernet1/0/1", "shutdown", "quit"),
    ("interface GigabitEthernet1/0/1", "description test", "quit", "local-user user"),
])
def test_config_plan_refuses_unsupported_operations(commands):
    with pytest.raises(ValueError):
        deployment.ComwareConfigAdapter.plan(commands)


@dataclass
class Lab:
    failure: str
    values: dict

    def read(self, _connection, _changes):
        return {"identity": {"model": "S6850", "host_key_sha256": "lab"},
                "values": dict(self.values), "sha256": repr(self.values)}

    def write(self, _connection, change):
        if change.value is None and self.failure == "rollback-fails":
            raise TimeoutError("rollback connection dropped")
        if change.value is None:
            self.values[change.interface] = None
            return
        if change.interface == PORTS[1] and self.failure == "before-second":
            raise TimeoutError("second write unavailable")
        self.values[change.interface] = change.value
        if change.interface == PORTS[1] and self.failure in {"lost-ack", "rollback-fails"}:
            raise TimeoutError("response dropped after write")
        if change.interface == PORTS[1] and self.failure == "different-state":
            self.values[change.interface] = "operator change"


@pytest.mark.parametrize(("failure", "expected"), [
    ("before-second", "ROLLBACK_SUCCEEDED"),
    ("lost-ack", "ROLLBACK_SUCCEEDED"),
    ("rollback-fails", "ROLLBACK_FAILED"),
    ("different-state", "ROLLBACK_BLOCKED"),
])
def test_reconnect_and_verify_before_restoring(tmp_path, monkeypatch, failure, expected):
    device = Device(primary_address="192.0.2.25")
    context = SimpleNamespace(paths=SimpleNamespace(data_root=tmp_path), check_cancelled=lambda: None)
    env = Lab(failure, dict.fromkeys(PORTS))
    sessions = []
    monkeypatch.setattr(deployment, "_validate_target", lambda *_args: None)
    monkeypatch.setattr(deployment.ComwareConfigAdapter, "read", lambda _, *args: env.read(*args))
    monkeypatch.setattr(deployment.ComwareConfigAdapter, "write", lambda _, *args: env.write(*args))

    def connect(_device, callback, **kwargs):
        sessions.append(kwargs["check_cancelled"])
        return callback(None, None)

    monkeypatch.setattr(deployment, "run_netmiko_with_retry", connect)
    preview = deployment.run_lab_deployment(context, "demo", device, COMMANDS)["deployment"]
    outcome = deployment.run_lab_deployment(context, "demo", device, COMMANDS, preview=preview)

    assert outcome["status"] == "failed"
    assert outcome["deployment"]["rollback_status"] == expected
    assert sessions[-1] is None
    if expected == "ROLLBACK_SUCCEEDED":
        assert env.values == dict.fromkeys(PORTS)
