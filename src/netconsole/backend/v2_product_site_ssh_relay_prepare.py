"""Configure local FIT-AP SSH routing under the fixed Windows operator authority."""

from functools import partial
from getpass import GetPassWarning, getpass
import re
import sys
from sqlite3 import DatabaseError
from warnings import catch_warnings, simplefilter

from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_primary_anchor import enrollment_for_receipt, verify_primary_anchor_successor
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.backend.v2_product_site_ssh_relay import ProductSiteSshRelayStore
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import open_pinned_catalog_scope
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
from netconsole.services.v2_site_ssh_relay import SiteSshRelayConfiguration, SiteSshTargetKey
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogSelection, read_approved_catalog_receipt, read_fixed_catalog_roster, read_fixed_catalog_selection,
)


COMMAND = "--v2-site-ssh-relay-prepare"
_MODES = {"--enable", "--disable", "--approve-target"}


def _operator_id(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("V2 SSH configuration requires a canonical positive integer ID")
    return require_id(int(value))


def _load_selection(operator, site_id):
    primary = read_fixed_catalog_selection(operator)
    if primary.additive:
        raise PermissionError("V2 SSH configuration requires a fixed primary authority")
    first = read_approved_catalog_receipt(
        primary.location, expected_site_id=primary.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    if primary.site_id == site_id:
        return primary, first, enrollment_for_receipt(first)
    location = read_fixed_catalog_roster(operator, primary.site_id).get(site_id)
    if location is None:
        raise PermissionError("V2 SSH configuration site is not in the protected roster")
    selected = read_approved_catalog_receipt(
        location, expected_site_id=site_id, expected_site_schema=_SCHEMA_VERSION, additive=True,
    )
    anchor = verify_primary_anchor_successor(primary, first, selected)
    return ApprovedCatalogSelection(location, site_id, True), selected, enrollment_for_receipt(
        selected, verified_primary_anchor=anchor,
    )


def _prepare(operator, mode, site_id):
    selection, receipt, enrollment = _load_selection(operator, site_id)
    with open_pinned_catalog_scope(enrollment) as site:
        store = ProductSiteSshRelayStore(selection, receipt)
        print(f"Enrolled V2 site {site_id}")
        if mode == "--enable":
            address = input("Jump SSH host: ")
            port = int(input("Jump SSH port: "))
            fingerprint = input("Approved jump host SHA256 fingerprint: ")
            username = input("Jump SSH username: ")
            with catch_warnings():
                simplefilter("error", GetPassWarning)
                password = getpass("Jump SSH password: ")
            config = SiteSshRelayConfiguration(address, port, fingerprint, username, password)
            confirmation = input(f"Enable jump {address}:{port} with approved key {fingerprint}? Type ENABLE or REPLACE: ")
            write = partial(store.save, site_id, config, replace_existing=confirmation == "REPLACE")
            allowed = {"ENABLE", "REPLACE"}
        elif mode == "--approve-target":
            device_id = _operator_id(input("FIT-AP device ID: "))
            address_id = _operator_id(input("FIT-AP management address ID: "))
            target = preview_runtime_target(site, device_id, address_id)
            if target.kind != "fit_ap":
                raise PermissionError("V2 SSH relay currently supports FIT-AP optical targets")
            port = int(input("FIT-AP SSH port: "))
            fingerprint = input("Approved FIT-AP host SHA256 fingerprint: ")
            key = SiteSshTargetKey(target.address, port, fingerprint)
            confirmation = input(
                f"Approve FIT-AP {device_id} address {address_id} {target.role} {target.address}:{port} "
                f"with key {fingerprint}? Type APPROVE or REPLACE: "
            )
            write = partial(store.save_target, site_id, target, key, replace_existing=confirmation == "REPLACE")
            allowed = {"APPROVE", "REPLACE"}
        else:
            confirmation = input(f"Disable the SSH relay and use direct FIT-AP connections for site {site_id}? Type DISABLE: ")
            write = partial(store.disable, site_id)
            allowed = {"DISABLE"}
        if confirmation not in allowed:
            return False
        if _load_selection(operator, site_id) != (selection, receipt, enrollment):
            raise PermissionError("V2 SSH relay site changed during operator confirmation")
        write()
        return True


def main(argv=None, *, packaged=False) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] not in _MODES or not _local_console(packaged=packaged):
        print("NETCONSOLE_V2_SSH_RELAY_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1
    try:
        written = _prepare(_windows_operator_directory(), args[0], _operator_id(args[1]))
    except (OSError, RuntimeError, ValueError, TypeError, EOFError, DatabaseError, GetPassWarning):
        print("NETCONSOLE_V2_SSH_RELAY_CONFIGURATION_UNCONFIRMED", file=sys.stderr)
        return 1
    print("NETCONSOLE_V2_SSH_RELAY_CONFIGURATION_SAVED" if written else "NETCONSOLE_V2_SSH_RELAY_CONFIGURATION_CANCELLED")
    return 0


def packaged_main() -> int:
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return 1
    return main(sys.argv[2:], packaged=True)


if __name__ == "__main__":
    raise SystemExit(main())
