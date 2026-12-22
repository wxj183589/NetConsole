"""One-use FIT-AP credentials from the private first-party parent stream.

The stream supplies secrets, never authority. The independent native launch,
protected optical grant and exact current Static lease remain mandatory.
"""

from dataclasses import dataclass, field

from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCredential
from netconsole.application.rail_transit.v2_persistent_fit_ap import TrustedFitApTargetApproval
from netconsole.core.v2_integer_identity import decode_id
from netconsole.storage.v2_catalog_operator_receipt import _hex


_FIELDS = frozenset({
    "launch_id", "site_id", "ac_id", "fit_ap_id", "address_id", "role", "address",
    "source_id", "generation_id", "controller_local_id", "target_local_id", "port", "username", "password",
})


@dataclass(slots=True, repr=False)
class PrivateFitApCredential:
    """A private, scoped, one-use handoff; no serialization or cached lookup."""

    launch_id: str
    scope: tuple
    port: int
    _secret: tuple[str, str] | None = field(repr=False)

    @classmethod
    def from_control(cls, wire: object):
        if type(wire) is not dict or wire.keys() != _FIELDS or not _hex(wire["launch_id"], 32):
            raise ValueError("invalid private FIT-AP credential handoff")
        if (
            type(wire["role"]) is not str or wire["role"] not in ("PRIMARY", "BACKUP")
            or type(wire["address"]) is not str or not 1 <= len(wire["address"]) <= 45
            or type(wire["port"]) is not int or not 1 <= wire["port"] <= 65535
            or type(wire["username"]) is not str or not 1 <= len(wire["username"]) <= 255 or "\0" in wire["username"]
            or type(wire["password"]) is not str or not 1 <= len(wire["password"]) <= 1024 or "\0" in wire["password"]
        ):
            raise ValueError("invalid private FIT-AP credential fields")
        scope = (
            *(decode_id(wire[k]) for k in ("site_id", "ac_id", "fit_ap_id", "address_id")),
            wire["role"], wire["address"],
            *(decode_id(wire[k]) for k in ("source_id", "generation_id", "controller_local_id", "target_local_id")),
        )
        return cls(wire["launch_id"], scope, wire["port"], (wire["username"], wire["password"]))

    def matches(self, target: TrustedFitApTargetApproval) -> bool:
        request = target.request
        return self.scope == (
            request.site_id, request.ac_id, request.fit_ap_id, request.address_id, request.role, target.approved_address,
            request.target.source_id, request.target.generation_id,
            request.controller.local_device_id, request.target.local_device_id,
        )

    def discard(self):
        self._secret = None

    def __call__(self, target: TrustedFitApTargetApproval) -> HostFitApSshCredential:
        secret, self._secret = self._secret, None
        if secret is None or not self.matches(target):
            raise PermissionError("private FIT-AP credential unavailable for current target")
        return HostFitApSshCredential(target, self.port, *secret)
