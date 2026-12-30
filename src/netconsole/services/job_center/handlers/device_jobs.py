from __future__ import annotations

from netconsole.services.device_management_web_service import (
    run_device_connection_test,
    run_device_csv_import,
    run_device_diagnostic_download,
    run_device_optical_refresh,
)
from netconsole.services.device_operation_service import run_device_inventory_refresh, run_device_sftp_enable
from netconsole.services.device_health_check_application_service import run_device_health_check
from netconsole.services.device_task_service import DEVICE_TASK_TYPE, run_device_maintenance_collection
from netconsole.services.device_mutation_job import run_device_mutation
from netconsole.services.job_center.job_context import JobContext

device_csv_import = run_device_csv_import


def device_mutation(context: JobContext) -> dict[str, object]:
    return run_device_mutation(
        context.params,
        context.progress_callback,
        context.should_cancel,
    )

HANDLERS = {
    "device_csv_import": device_csv_import,
    "device_mutation": device_mutation,
    "device_connection_test": run_device_connection_test,
    "device_detail_collect": run_device_inventory_refresh,
    "device_sftp_enable": run_device_sftp_enable,
    "device_optical_refresh": run_device_optical_refresh,
    "device_diagnostic_download": run_device_diagnostic_download,
    "device_health_check": run_device_health_check,
    DEVICE_TASK_TYPE: run_device_maintenance_collection,
}
