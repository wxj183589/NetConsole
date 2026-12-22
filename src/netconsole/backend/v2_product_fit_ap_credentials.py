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


class PendingFitApCredential:
    """One prompt per approved current Host, empty until private parent input."""

    def __init__(self, launch_id: str, target: TrustedFitApTargetApproval):
        from threading import Lock

        self._lock = Lock()
        r = target.request
        self._scope = {
            "launch_id": launch_id, "site_id": str(r.site_id), "ac_id": str(r.ac_id),
            "fit_ap_id": str(r.fit_ap_id), "address_id": str(r.address_id), "role": r.role,
            "address": target.approved_address, "source_id": str(r.target.source_id),
            "generation_id": str(r.target.generation_id), "controller_local_id": str(r.controller.local_device_id),
            "target_local_id": str(r.target.local_device_id),
        }
        self._target = target
        self._credential = None
        self._closed = False
        self._dispatch = None

    @property
    def scope(self):
        return self._scope.copy()

    @property
    def ready(self):
        with self._lock:
            return not self._closed and self._credential is not None

    def authorized(self, dispatch_id: str | None) -> bool:
        from hmac import compare_digest

        with self._lock:
            return (not self._closed and self._credential is not None and type(dispatch_id) is str
                    and _hex(dispatch_id, 32) and compare_digest(dispatch_id, self._dispatch or ""))

    def supply(self, scope, port, username, password, dispatch_id):
        with self._lock:
            if self._closed or self._credential is not None or scope != self._scope or not _hex(dispatch_id, 32):
                raise PermissionError("FIT-AP credential prompt is unavailable")
            self._credential = HostFitApSshCredential(self._target, port, username, password)
            self._dispatch = dispatch_id

    def discard(self):
        with self._lock:
            self._closed = True
            self._credential = None
            self._dispatch = None

    def __call__(self, target: TrustedFitApTargetApproval):
        with self._lock:
            credential, self._credential = self._credential, None
            self._closed = True
            self._dispatch = None
            if credential is None or credential.target != target:
                raise PermissionError("private FIT-AP credential unavailable for current target")
            return credential
