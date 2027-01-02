"""Frozen V2 backend entry and fixed native product commands."""
from __future__ import annotations

import sys


def dispatch_v2_product_command() -> int | None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-catalog-write-prepare":
        from netconsole.backend.v2_product_catalog_write_prepare import packaged_main

        return packaged_main()

    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-heartbeat-history-prepare":
        from netconsole.backend.v2_product_heartbeat_history_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-quick-ping-completion-stage":
        from netconsole.backend.v2_product_quick_ping_completion_stage import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-quick-ping-history-approve":
        from netconsole.backend.v2_product_quick_ping_history_approve import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-mr-mesh-prepare":
        from netconsole.backend.v2_product_mr_mesh_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-ac-mesh-prepare":
        from netconsole.backend.v2_product_ac_mesh_prepare import packaged_main

        return packaged_main()

    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-heartbeat-prepare":
        from netconsole.backend.v2_product_heartbeat_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-syslog-settings-prepare":
        from netconsole.backend.v2_product_syslog_settings_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-syslog-prepare":
        from netconsole.backend.v2_product_syslog_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-syslog-projection":
        from netconsole.backend.v2_product_syslog_projection import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-collector-source-prepare":
        from netconsole.backend.v2_product_collector_source_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-native-launch-prepare":
        from netconsole.backend.v2_product_native_launch_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-site-ssh-relay-prepare":
        from netconsole.backend.v2_product_site_ssh_relay_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-quick-ping-prepare":
        from netconsole.backend.v2_product_quick_ping_prepare import packaged_main

        return packaged_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-machine-return-prepare":
        from netconsole.backend.v2_product_machine_return_prepare import packaged_main

        return packaged_main()

    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-static-import-prepare":
        from netconsole.backend.v2_static_catalog_import_prepare import packaged_main

        return packaged_main()
    if sys.argv[1:] == ["--v2-product-first-run"]:
        from netconsole.backend.v2_product_first_run import main

        return main(packaged=True)

    if len(sys.argv) >= 2 and sys.argv[1] == "--v2-product-child":
        from netconsole.backend.v2_persistent_product_child import packaged_main

        return packaged_main()
    return None


def main() -> int:
    result = dispatch_v2_product_command()
    if result is not None:
        return result
    if sys.argv[1:2] == ["--fit-replay-xlsx-worker"]:
        from netconsole.backend.v2_fit_ap_replay_launcher import worker_main as run_fit_replay_worker

        return run_fit_replay_worker(sys.argv[2:])
    if sys.argv[1:2] == ["--export-worker"]:
        from netconsole.backend.v2_product_export_worker import main as run_export_worker

        return run_export_worker(sys.argv[2:])
    print("NETCONSOLE_V2_BACKEND_REQUIRES_PRODUCT_COMMAND", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
