from __future__ import annotations

from netconsole.services.file_management_service import (
    run_file_management_download,
    run_file_management_mesh_import,
)

HANDLERS = {
    "file_management_download": run_file_management_download,
    "file_management_mesh_import": run_file_management_mesh_import,
}
