"""Integer-only TEST Quick Ping admission over the V2 authority stores."""

from contextlib import closing
from dataclasses import dataclass

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import IntegerSite


LOOPBACK = "127.0.0.1"
_ROLES = frozenset({"PRIMARY", "BACKUP"})


@dataclass(frozen=True, slots=True)
class IntegerQuickPingRequest:
    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str

    def __post_init__(self) -> None:
        for value in (
            self.site_id, self.task_id, self.session_id, self.source_id,
            self.generation_id, self.device_id, self.address_id,
        ):
            require_id(value)
        if type(self.role) is not str or self.role not in _ROLES:
            raise ValueError("Quick Ping requires an explicit management address role")


@dataclass(frozen=True, slots=True)
class IntegerQuickPingTarget:
    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    address: str

    def __post_init__(self) -> None:
        for value in (
            self.site_id, self.task_id, self.session_id, self.source_id,
            self.generation_id, self.device_id, self.address_id,
        ):
            require_id(value)
        if type(self.role) is not str or self.role not in _ROLES or self.address != LOOPBACK:
            raise ValueError("Quick Ping target is outside the TEST loopback scope")


def resolve_integer_quick_ping_target(
    site: IntegerSite, request: IntegerQuickPingRequest,
) -> IntegerQuickPingTarget:
    """Resolve only persisted IDs; the caller never supplies an endpoint."""

    if type(site) is not IntegerSite or type(request) is not IntegerQuickPingRequest:
        raise ValueError("an admitted integer TEST site and request are required")
    if request.site_id != site.site_id:
        raise PermissionError("Quick Ping site identity does not match the admitted site")

    with closing(site._open("tasks")) as tasks:
        session = tasks.execute(
            """
            SELECT task.state, session.source_id, session.generation_id
            FROM tasks AS task
            JOIN sessions AS session ON session.task_id = task.task_id
            WHERE task.task_id = ? AND session.session_id = ?
            """,
            (request.task_id, request.session_id),
        ).fetchone()
    if session is None or type(session[0]) is not str or not session[0].strip():
        raise PermissionError("Quick Ping task/session is not persisted in the admitted site")
    if (session[1], session[2]) != (request.source_id, request.generation_id):
        raise PermissionError("Quick Ping session source generation does not match the request")

    with closing(site._open("static")) as static:
        if static.execute(
            "SELECT 1 FROM source_generations WHERE source_id=? AND generation_id=?",
            (request.source_id, request.generation_id),
        ).fetchone() is None:
            raise PermissionError("Quick Ping source generation is not enrolled")
        if static.execute(
            """
            SELECT 1 FROM source_device_bindings
            WHERE source_id=? AND generation_id=? AND device_id=?
            """,
            (request.source_id, request.generation_id, request.device_id),
        ).fetchone() is None:
            raise PermissionError("Quick Ping device is not bound to the session source generation")
        address = static.execute(
            """
            SELECT device.device_id, device.retired, management.address
            FROM devices AS device
            JOIN management_addresses AS management
              ON management.device_id = device.device_id
            WHERE device.device_id=? AND management.address_id=?
              AND management.role=?
            """,
            (request.device_id, request.address_id, request.role),
        ).fetchone()
    if address is None or address[1] or address[2] != LOOPBACK:
        raise PermissionError("Quick Ping target is not the authorized TEST loopback address")
    return IntegerQuickPingTarget(
        request.site_id, request.task_id, request.session_id, request.source_id,
        request.generation_id, request.device_id, request.address_id,
        request.role, address[2],
    )
