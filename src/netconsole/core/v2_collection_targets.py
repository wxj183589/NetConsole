"""Typed execution endpoints and AP observation subjects, without shared ID allocation."""

from dataclasses import dataclass

from netconsole.core.v2_integer_identity import require_id


@dataclass(frozen=True, slots=True)
class DeviceExecutionTarget:
    device_id: int
    address_id: int
    role: str
    entity_kind: str = "DEVICE"

    def __post_init__(self):
        require_id(self.device_id)
        require_id(self.address_id)
        if self.entity_kind != "DEVICE" or self.role not in {"PRIMARY", "BACKUP"}:
            raise ValueError("execution target requires a typed ordinary device endpoint")


@dataclass(frozen=True, slots=True)
class FitApObservationSubject:
    fit_ap_id: int
    ac_id: int
    observation_kind: str
    observation_ordinal: int
    entity_kind: str = "FIT_AP"

    def __post_init__(self):
        for value in (self.fit_ap_id, self.ac_id, self.observation_ordinal):
            require_id(value)
        if (self.entity_kind != "FIT_AP" or type(self.observation_kind) is not str
                or not self.observation_kind or len(self.observation_kind) > 64
                or not self.observation_kind.isascii()
                or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789" for c in self.observation_kind)):
            raise ValueError("AP subject requires its explicit type and stable observation key")


def require_ac_observation_subject(execution: DeviceExecutionTarget, subject: FitApObservationSubject):
    """Numeric equality across DEVICE/FIT_AP domains is deliberately legal."""
    if type(execution) is not DeviceExecutionTarget or type(subject) is not FitApObservationSubject:
        raise ValueError("typed AC execution and FIT-AP observation subject required")
    if execution.device_id != subject.ac_id:
        raise ValueError("AP observation belongs to another execution AC")
