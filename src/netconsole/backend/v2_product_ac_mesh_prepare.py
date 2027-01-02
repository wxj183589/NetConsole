"""Independent local operator preparation for one future native AC Mesh-Link command."""
from contextlib import contextmanager
import os
from sqlite3 import DatabaseError
import sys

from netconsole.backend import v2_product_ac_mesh_approval as approval
from netconsole.backend.v2_product_mr_mesh_prepare import (
    _confirm_fixed_mesh, _description, _scope_for_mesh,
)
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_intent import _console_id
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_persistent_ac_mesh_link import (
    IntegerAcMeshTarget, _qualify, current_ac_mesh_address,
)
from netconsole.storage.v2_catalog_operator_receipt import read_fixed_catalog_selection

_COMMAND = "--v2-ac-mesh-prepare"
_MODES = ("--preview-run", "--confirm-run")


@contextmanager
def _scope(operator, target):
    with _scope_for_mesh(operator, target, target_type=IntegerAcMeshTarget, module=approval,
                         qualify=_qualify, current_address=current_ac_mesh_address,
                         device_id=target.ac_id if type(target) is IntegerAcMeshTarget else None) as scope:
        yield scope


def preview_fixed_product_ac_mesh(operator, target):
    with _scope(operator, target) as (_control, _root, _site, _raw, record, _forbidden, _recheck):
        return _description(record, label="AC")


def confirm_fixed_product_ac_mesh(operator, target, *, review, confirm):
    return _confirm_fixed_mesh(operator, target, review=review, confirm=confirm, scope=_scope, module=approval,
                               label="AC", operation="AC_MESH_LINK", raw_domain="ac_mesh_link",
                               device_id=target.ac_id if type(target) is IntegerAcMeshTarget else None)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in _MODES or not _local_console(packaged=False):
        return 1
    try:
        operator = _windows_operator_directory()
        selected = read_fixed_catalog_selection(operator)
        target = IntegerAcMeshTarget(
            selected.site_id, SourceDeviceKey(
                _console_id("Existing source ID: "), _console_id("Current generation ID: "), _console_id("Source local device ID: "),
            ),
            _console_id("AC device ID: "), _console_id("AC management address ID: "), input("Address role (PRIMARY/BACKUP): ").strip(),
        )
        if args[0] == "--preview-run":
            print(preview_fixed_product_ac_mesh(operator, target))
        else:
            launch_id = confirm_fixed_product_ac_mesh(
                operator, target, review=print,
                confirm=lambda: input("Approve this exact finite AC Mesh-Link command? Type APPROVE AC MESH: ") == "APPROVE AC MESH",
            )
            print(f"NETCONSOLE_V2_AC_MESH_APPROVED launch={launch_id}; no collection started.")
    except (OSError, RuntimeError, TypeError, ValueError, DatabaseError, EOFError):
        print("NETCONSOLE_V2_AC_MESH_PREPARATION_UNCONFIRMED; preserve partial allocation.", file=sys.stderr)
        return 1
    return 0


def packaged_main():
    args = sys.argv[1:]
    if len(args) != 2 or args[0] != _COMMAND or args[1] not in _MODES or not _local_console(packaged=True):
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root
    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
