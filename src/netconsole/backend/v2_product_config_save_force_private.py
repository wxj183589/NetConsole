"""Private parent protocol for exact, confirmed native configuration writes."""

import re
from sqlite3 import DatabaseError

from netconsole.core.v2_integer_identity import require_id

_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[1-9][0-9]{0,18}")
_SCOPE = {"command", "request_id", "site_id", "launch_id", "device_id", "address_id"}
_FIELDS = {
    "preview-config-save-force": _SCOPE,
    "confirm-config-save-force": _SCOPE | {"confirmation_token"},
    "provide-config-save-force-credential": _SCOPE | {"scope", "port", "username", "password"},
    "use-config-save-force-credential": _SCOPE | {"scope", "scope_key"},
    "cancel-config-save-force": _SCOPE,
    "recover-config-save-force": _SCOPE,
}


def config_save_force_private_command(message, *, owner, store, site_id, launch_id, running, emit):
    """Handle only the exact local parent/child protocol for save force.

    An authenticated Desktop Main caller can obtain a one-use preview,
    confirm its exact scope and supply a private credential. Dispatch uses
    the separate native route and shared scheduler.
    """
    if type(message) is not dict or type(message.get("command")) is not str:
        return False
    command = message["command"]
    fields = _FIELDS.get(command)
    if fields is None:
        return False
    request_id = message.get("request_id")
    result = {"status": "failed"}
    try:
        if type(request_id) is not str or not _HEX32.fullmatch(request_id):
            return True
        if (message.keys() != fields
                or (message["site_id"], message["launch_id"]) != (str(site_id), launch_id)
                or owner is None or not running()
                or not owner.matches(owner.live_static_enrollment.catalog, launch_id)):
            raise PermissionError("configuration write private launch scope differs")
        ids = (message["device_id"], message["address_id"])
        if any(type(value) is not str or not _ID.fullmatch(value) for value in ids):
            raise ValueError("configuration write requires canonical integer identities")
        device_id, address_id = (require_id(int(value)) for value in ids)
        if command == "preview-config-save-force":
            plan = owner.preview(device_id, address_id)
            plan["target"] = {key: str(value) if type(value) is int else value for key, value in plan["target"].items()}
            result.update(status="previewed", plan=plan)
        elif command == "confirm-config-save-force":
            token = message["confirmation_token"]
            if type(token) is not str or not _HEX32.fullmatch(token):
                raise ValueError("configuration write confirmation token is invalid")
            scope = owner.prepare_confirmed(device_id, address_id, request_id, token)
            task = owner.exact_dispatch_owner(device_id, address_id, request_id)._drain_admission()
            result.update(status="prepared", scope=scope, task_id=str(task.task_id), session_id=str(task.session_id))
        else:
            prepared = owner.exact_dispatch_owner(device_id, address_id, request_id)
            if command in {"cancel-config-save-force", "recover-config-save-force"}:
                drained = (owner.cancel(request_id) if command == "cancel-config-save-force"
                           else owner.recover_exact(device_id, address_id, request_id))
                result["status"] = "drained" if drained else "unconfirmed"
            else:
                scope = message["scope"]
                if scope != prepared.pending.scope:
                    raise PermissionError("configuration write credential scope changed")
                if command == "provide-config-save-force-credential":
                    owner.provide(request_id, scope, message["port"], message["username"], message["password"])
                else:
                    key = message["scope_key"]
                    if store is None or type(key) is not str or not _HEX64.fullmatch(key):
                        raise PermissionError("configuration write saved credential scope is invalid")
                    current = store.status(device_id, address_id)
                    if (current["scope_key"], current["role"], current["address"], current["configured"]) != (
                        key, scope["role"], scope["address"], True,
                    ):
                        raise PermissionError("configuration write saved credential scope changed")
                    credential = store.resolve(device_id, address_id, expected_scope=key)
                    if credential is None:
                        raise PermissionError("configuration write saved credential is unavailable")
                    try:
                        owner.provide(request_id, scope, credential.port, credential.username, credential.password)
                    finally:
                        del credential
                result["status"] = "accepted"
    except (OSError, RuntimeError, ValueError, TypeError, DatabaseError):
        pass
    finally:
        message.clear()
    emit(command, request_id=request_id, **result)
    return True
