# 九局点核心数据库 Schema 和 SQL 入口清单

从九个最终候选 devices.db 的 sqlite_master 读取。表 DDL 保留字段默认值、约束和外键；索引列及 SQL 包括唯一约束自动索引。各站同名对象已逐一比较。SQL 入口来自 src/netconsole 下函数内的静态字符串，含维护及迁移入口。动态表名、外部调用频率与保留期限需要额外证据。清单只含 Schema 和代码位置。

## ac_ap_summary

局点覆盖 全部九站。

```sql
CREATE TABLE ac_ap_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL UNIQUE,
    total_aps INTEGER,
    online_aps INTEGER,
    offline_aps INTEGER,
    total_ap_licenses INTEGER,
    local_ap_licenses INTEGER,
    remaining_local_ap_licenses INTEGER,
    cpu_usage TEXT,
    cpu_5s INTEGER,
    cpu_1m INTEGER,
    cpu_5m INTEGER,
    memory_usage TEXT,
    memory_total INTEGER,
    memory_used INTEGER,
    memory_free INTEGER,
    memory_free_ratio REAL,
    model TEXT,
    serial_number TEXT,
    software_version TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_ac_ap_summary_1 UNIQUE (ac_device_uuid)
```

写入：`src/netconsole/repositories/ac_repository.py:719 upsert_ac_ap_summary`、`src/netconsole/repositories/ac_repository.py:737 upsert_ac_ap_dynamic_summary`、`src/netconsole/repositories/ac_repository.py:759 upsert_ac_ap_static_summary`

读取：`src/netconsole/repositories/ac_repository.py:781 get_ac_ap_summary`、`src/netconsole/repositories/ac_repository.py:786 list_ac_ap_summaries`、`src/netconsole/services/ac/query_service.py:1986 _ac_rows`、`src/netconsole/services/ac/query_service.py:2079 _snapshot_row`、`src/netconsole/services/ac/query_service.py:259 get_operation_summary`、`src/netconsole/services/ac/query_service.py:925 list_config_snapshots`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_fit_ap_details

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_details (
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_group_name TEXT,
    backup_type TEXT,
    ready_for_switchover TEXT,
    system_uptime TEXT,
    region_code TEXT,
    region_code_lock TEXT,
    hardware_version TEXT,
    software_version TEXT,
    boot_version TEXT,
    map_file TEXT,
    forwarding_mode TEXT,
    power_level TEXT,
    power_info TEXT,
    capwap_data_tunnel_status TEXT,
    discovery_type TEXT,
    last_reboot_reason TEXT,
    latest_ip_address TEXT,
    current_ac_ip TEXT,
    tunnel_down_reason TEXT,
    connection_count TEXT,
    control_tunnel_encryption_state TEXT,
    data_tunnel_encryption_state TEXT,
    remote_configuration TEXT,
    energy_saving_level TEXT,
    ap_type TEXT,
    extra_fields_json TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(ac_device_uuid, ap_uuid)
)
```

索引

```sql
CREATE INDEX idx_ac_fit_ap_details_ac ON ac_fit_ap_details(ac_device_uuid, updated_at DESC)
-- sqlite_autoindex_ac_fit_ap_details_1 UNIQUE (ac_device_uuid, ap_uuid)
```

写入：`src/netconsole/repositories/ac_repository.py:2756 upsert_fit_ap_detail`

读取：`src/netconsole/repositories/ac_repository.py:2785 get_fit_ap_detail`、`src/netconsole/repositories/ac_repository.py:2803 list_fit_ap_details`、`src/netconsole/repositories/ac_repository.py:2811 list_fit_ap_details_for_macs`、`src/netconsole/repositories/ac_repository.py:2921 list_fit_ap_details_for_keys`、`src/netconsole/services/ac/query_service.py:1248 _list_all_fit_ap_details`、`src/netconsole/services/ac/query_service.py:677 list_all_ap_details`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:2946 delete_fit_aps`

## ac_fit_ap_lldp_history

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_lldp_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_mac TEXT,
    source TEXT,
    local_interface TEXT,
    local_interface_normalized TEXT,
    lldp_neighbor TEXT,
    neighbor_interface TEXT,
    neighbor_mac TEXT,
    neighbor_mac_normalized TEXT,
    neighbor_device_name TEXT,
    neighbor_name TEXT,
    session_id TEXT,
    is_changed INTEGER DEFAULT 1,
    conflict_flag INTEGER DEFAULT 0,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
)
```

索引

```sql
CREATE INDEX idx_fit_ap_lldp_history_ap_time
    ON ac_fit_ap_lldp_history(ap_uuid, collected_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_fit_ap_optical

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_optical (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL,
    ap_mac TEXT,
    ap_ip TEXT,
    site TEXT,
    lldp_neighbor TEXT,
    lldp_source TEXT,
    lldp_confidence INTEGER,
    lldp_collected_at TEXT,
    lldp_local_interface TEXT,
    lldp_local_interface_normalized TEXT,
    lldp_neighbor_name TEXT,
    lldp_neighbor_mac TEXT,
    lldp_neighbor_mac_normalized TEXT,
    lldp_neighbor_interface TEXT,
    lldp_match_status TEXT,
    neighbor_interface TEXT,
    neighbor_mac TEXT,
    neighbor_device_name TEXT,
    optical_interface TEXT,
    optical_interface_normalized TEXT,
    link_match_status TEXT,
    source TEXT,
    neighbor_name TEXT,
    neighbor_rx_power TEXT,
    interface_name TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    tx_power TEXT,
    rx_power TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    optical_alarm_status TEXT,
    status TEXT,
    error_message TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT
)
```

索引

```sql
CREATE INDEX idx_ac_fit_ap_optical_mac_lookup
    ON ac_fit_ap_optical(
        replace(replace(replace(lower(COALESCE(ap_mac, '')), ':', ''), '-', ''), ' ', '')
    )
```

写入：`src/netconsole/repositories/ac_repository.py:1905 replace_fit_ap_optical`、`src/netconsole/repositories/ac_repository.py:2025 repair_invalid_fit_ap_association_projection`

读取：`src/netconsole/repositories/ac_repository.py:1905 replace_fit_ap_optical`、`src/netconsole/repositories/ac_repository.py:2017 list_fit_ap_optical`、`src/netconsole/repositories/ac_repository.py:2025 repair_invalid_fit_ap_association_projection`、`src/netconsole/repositories/ac_repository.py:2125 list_all_fit_ap_optical`、`src/netconsole/repositories/ac_repository.py:2132 list_fit_ap_optical_for_macs`、`src/netconsole/repositories/ac_repository.py:2159 get_fit_ap_optical_by_uuid`、`src/netconsole/repositories/ac_repository.py:2167 get_fit_ap_optical_by_ap`、`src/netconsole/repositories/ap_identity_repository.py:149 has_source_rows`、`src/netconsole/services/vehicle_mr_online.py:1837 backfill_fit_ap_resource_station_from_optical`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:2946 delete_fit_aps`

## ac_fit_ap_optical_history

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_optical_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_mac TEXT,
    ap_ip TEXT,
    site TEXT,
    lldp_neighbor TEXT,
    lldp_local_interface TEXT,
    lldp_local_interface_normalized TEXT,
    lldp_neighbor_name TEXT,
    lldp_neighbor_mac TEXT,
    lldp_neighbor_mac_normalized TEXT,
    lldp_neighbor_interface TEXT,
    link_match_status TEXT,
    source TEXT,
    session_id TEXT,
    neighbor_interface TEXT,
    neighbor_mac TEXT,
    neighbor_device_name TEXT,
    neighbor_rx_power TEXT,
    interface_name TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    tx_power TEXT,
    rx_power TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    optical_alarm_status TEXT,
    status TEXT,
    error_message TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
)
```

索引

```sql
CREATE INDEX idx_fit_ap_optical_history_ap_time
    ON ac_fit_ap_optical_history(ap_uuid, collected_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_fit_ap_radio_details

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_radio_details (
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    radio_id INTEGER NOT NULL,
    base_bssid TEXT,
    state TEXT,
    radio_type TEXT,
    antenna_type TEXT,
    channel_bandwidth TEXT,
    operating_bandwidth TEXT,
    secondary_channel_mode TEXT,
    mimo TEXT,
    channel TEXT,
    channel_mode TEXT,
    channel_usage TEXT,
    max_power TEXT,
    noise_floor TEXT,
    distance TEXT,
    beacon_interval TEXT,
    protection_mode TEXT,
    twt_negotiation TEXT,
    radar_detect TEXT,
    extra_fields_json TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(ac_device_uuid, ap_uuid, radio_id)
)
```

索引

```sql
CREATE INDEX idx_ac_fit_ap_radio_details_ap ON ac_fit_ap_radio_details(ac_device_uuid, ap_uuid, radio_id)
-- sqlite_autoindex_ac_fit_ap_radio_details_1 UNIQUE (ac_device_uuid, ap_uuid, radio_id)
```

写入：`src/netconsole/repositories/ac_repository.py:2841 replace_fit_ap_radio_details`

读取：`src/netconsole/repositories/ac_repository.py:2870 list_fit_ap_radio_details`、`src/netconsole/repositories/ac_repository.py:2888 list_fit_ap_radio_details_for_keys`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:2841 replace_fit_ap_radio_details`、`src/netconsole/repositories/ac_repository.py:2946 delete_fit_aps`

## ac_fit_ap_radio_history

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_radio_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    rid INTEGER,
    status TEXT,
    mode TEXT,
    band TEXT,
    channel TEXT,
    bandwidth TEXT,
    usage TEXT,
    tx_power TEXT,
    clients INTEGER,
    bbssid TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
)
```

索引

```sql
CREATE INDEX idx_fit_ap_radio_history_ap_time
    ON ac_fit_ap_radio_history(ap_uuid, collected_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/database.py:4634 _backfill_ap_identity_radio_evidence`、`src/netconsole/repositories/ap_identity_repository.py:452 _load_ac_rows`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_fit_ap_resource_history

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_resource_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    ap_mac TEXT,
    ap_ip TEXT,
    serial_number TEXT,
    state_raw TEXT,
    state_display TEXT,
    site_name TEXT,
    collected_at TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    created_at TEXT
)
```

索引

```sql
CREATE INDEX idx_fit_ap_resource_history_ac_time
    ON ac_fit_ap_resource_history(ac_device_uuid, collected_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_fit_ap_resources

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_resources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT,
    apid TEXT,
    ap_ip TEXT,
    ap_mac TEXT,
    model TEXT,
    serial_number TEXT,
    serial_identity_key TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    group_name TEXT,
    online_time TEXT,
    connection_ip TEXT,
    connection_state TEXT,
    connection_time TEXT,
    site_key TEXT,
    connection_record_raw_time TEXT,
    connection_record_resolved_time TEXT,
    connection_record_collected_at TEXT,
    site TEXT,
    rid1_status TEXT,
    rid1_mode TEXT,
    rid1_band TEXT,
    rid1_channel TEXT,
    rid1_bandwidth TEXT,
    rid1_usage TEXT,
    rid1_tx_power TEXT,
    rid1_clients INTEGER,
    rid2_status TEXT,
    rid2_mode TEXT,
    rid2_band TEXT,
    rid2_channel TEXT,
    rid2_bandwidth TEXT,
    rid2_usage TEXT,
    rid2_tx_power TEXT,
    rid2_clients INTEGER,
    rid3_status TEXT,
    rid3_mode TEXT,
    rid3_band TEXT,
    rid3_channel TEXT,
    rid3_bandwidth TEXT,
    rid3_usage TEXT,
    rid3_tx_power TEXT,
    rid3_clients INTEGER,
    rid1_bbssid TEXT,
    rid2_bbssid TEXT,
    rid3_bbssid TEXT,
    lldp_neighbor TEXT,
    lldp_source TEXT,
    lldp_confidence INTEGER,
    lldp_collected_at TEXT,
    lldp_local_interface TEXT,
    lldp_local_interface_normalized TEXT,
    lldp_neighbor_name TEXT,
    lldp_neighbor_mac TEXT,
    lldp_neighbor_mac_normalized TEXT,
    lldp_neighbor_interface TEXT,
    lldp_match_status TEXT,
    optical_interface TEXT,
    optical_interface_normalized TEXT,
    optical_rx_power REAL,
    optical_tx_power REAL,
    optical_collected_at TEXT,
    optical_match_status TEXT,
    ap_optical_power TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(ac_device_uuid, ap_uuid)
)
```

索引

```sql
CREATE INDEX idx_ac_fit_ap_resources_mac_lookup
                    ON ac_fit_ap_resources(
                        replace(replace(replace(lower(COALESCE(ap_mac, '')), ':', ''), '-', ''), ' ', '')
                    )

CREATE UNIQUE INDEX idx_ac_fit_ap_resources_serial_identity_ac
            ON ac_fit_ap_resources(ac_device_uuid, serial_identity_key)
            WHERE serial_identity_key IS NOT NULL
              AND serial_identity_key <> ''

-- sqlite_autoindex_ac_fit_ap_resources_1 UNIQUE (ac_device_uuid, ap_uuid)
```

写入：`src/netconsole/core/database.py:3748 _apply_fit_ap_serial_unique_migration`、`src/netconsole/core/database.py:3907 _apply_fit_ap_serial_identity_objects`、`src/netconsole/repositories/ac_repository.py:1376 apply_fit_ap_connection_records`、`src/netconsole/repositories/ac_repository.py:2025 repair_invalid_fit_ap_association_projection`、`src/netconsole/repositories/ac_repository.py:3249 _update_fit_ap_resource_link_info`、`src/netconsole/repositories/ac_repository.py:881 _upsert_fit_ap_resource`、`src/netconsole/services/vehicle_mr_online.py:1837 backfill_fit_ap_resource_station_from_optical`

读取：`src/netconsole/core/database.py:2280 _ap_identity_source_revision_schema`、`src/netconsole/core/database.py:2950 _prepare_legacy_schema_compatibility`、`src/netconsole/core/database.py:3799 _validate_fit_ap_serial_identity_scope`、`src/netconsole/core/database.py:3868 _backfill_fit_ap_entity_serial_numbers_from_resources`、`src/netconsole/core/database.py:4040 _rebuild_fit_ap_current_table`、`src/netconsole/repositories/ac_repository.py:1033 list_fit_ap_resources_with_metadata_for_macs`、`src/netconsole/repositories/ac_repository.py:1211 list_ap_entities`、`src/netconsole/repositories/ac_repository.py:1244 list_offline_ap_entities`、`src/netconsole/repositories/ac_repository.py:1268 list_ap_extension_points`、`src/netconsole/repositories/ac_repository.py:1345 list_fit_ap_online_scope_rows`、`src/netconsole/repositories/ac_repository.py:1376 apply_fit_ap_connection_records`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ac_repository.py:2400 list_current_fit_ap_lldp_by_ap`、`src/netconsole/repositories/ac_repository.py:2670 upsert_fit_ap_metadata`、`src/netconsole/repositories/ac_repository.py:2700 get_fit_ap_resource_by_name_any_ac`、`src/netconsole/repositories/ac_repository.py:2811 list_fit_ap_details_for_macs`、`src/netconsole/repositories/ac_repository.py:2970 get_fit_ap_resource_by_uuid_any_ac`、`src/netconsole/repositories/ac_repository.py:3200 _resolve_ap_uuid`、`src/netconsole/repositories/ac_repository.py:3214 _replace_rows`、`src/netconsole/repositories/ac_repository.py:3249 _update_fit_ap_resource_link_info`、`src/netconsole/repositories/ac_repository.py:3800 _resolve_fit_ap_resource_continuity_uuid`、`src/netconsole/repositories/ac_repository.py:3885 _merge_fit_ap_resource_identity`、`src/netconsole/repositories/ac_repository.py:4208 _resource_for_payload`、`src/netconsole/repositories/ac_repository.py:4260 _list_fit_ap_resources`、`src/netconsole/repositories/ac_repository.py:791 replace_fit_ap_resources`、`src/netconsole/repositories/ac_repository.py:881 _upsert_fit_ap_resource`、`src/netconsole/repositories/ac_repository.py:999 list_all_fit_ap_resources_with_metadata`、`src/netconsole/repositories/ap_design_repository.py:698 published_points`、`src/netconsole/repositories/ap_design_repository.py:780 _change_association`、`src/netconsole/repositories/ap_identity_repository.py:149 has_source_rows`、`src/netconsole/repositories/ap_identity_repository.py:332 identity_key_rows`、`src/netconsole/repositories/ap_identity_repository.py:452 _load_ac_rows`、`src/netconsole/repositories/rail_ap_engineering_repository.py:48 save`、`src/netconsole/repositories/rail_relationship_repository.py:231 fit_ap_overview`、`src/netconsole/services/vehicle_mr_online.py:1837 backfill_fit_ap_resource_station_from_optical`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:2946 delete_fit_aps`、`src/netconsole/repositories/ac_repository.py:791 replace_fit_ap_resources`

## ac_fit_ap_unauthenticated

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_unauthenticated (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_name TEXT,
    apid TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    model TEXT,
    serial_number TEXT,
    dev_type TEXT,
    work_mode TEXT,
    ap_mac TEXT,
    site_key TEXT,
    inferred_ap_mac TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    collected_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_ac_fit_ap_unauth_ac
    ON ac_fit_ap_unauthenticated(ac_device_uuid)
CREATE INDEX idx_ac_fit_ap_unauth_mac
    ON ac_fit_ap_unauthenticated(inferred_ap_mac)
CREATE INDEX idx_ac_fit_ap_unauth_name
    ON ac_fit_ap_unauthenticated(ap_name)
CREATE INDEX idx_ac_fit_ap_unauth_serial
    ON ac_fit_ap_unauthenticated(serial_number)
CREATE INDEX idx_ac_fit_ap_unauth_site_mac ON ac_fit_ap_unauthenticated(site_key, ap_mac)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/repositories/ac_repository.py:1083 replace_fit_ap_unauthenticated`、`src/netconsole/repositories/ac_repository.py:1151 list_fit_ap_unauthenticated`、`src/netconsole/repositories/ac_repository.py:1164 list_all_fit_ap_unauthenticated`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:1083 replace_fit_ap_unauthenticated`

## ac_fit_ap_unauthenticated_history

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_unauthenticated_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_name TEXT,
    apid TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    model TEXT,
    serial_number TEXT,
    dev_type TEXT,
    work_mode TEXT,
    ap_mac TEXT,
    site_key TEXT,
    inferred_ap_mac TEXT,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    collected_at TEXT NOT NULL,
    updated_at TEXT,
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_ac_fit_ap_unauth_history_ac
    ON ac_fit_ap_unauthenticated_history(ac_device_uuid, collected_at)
CREATE INDEX idx_ac_fit_ap_unauth_history_mac
    ON ac_fit_ap_unauthenticated_history(inferred_ap_mac)
CREATE INDEX idx_ac_fit_ap_unauth_history_serial
    ON ac_fit_ap_unauthenticated_history(serial_number)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_fit_ap_unauthenticated_summary

局点覆盖 全部九站。

```sql
CREATE TABLE ac_fit_ap_unauthenticated_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL UNIQUE,
    total_aps INTEGER,
    connected_aps INTEGER,
    connected_manual_aps INTEGER,
    connected_auto_aps INTEGER,
    connected_common_aps INTEGER,
    connected_wtus INTEGER,
    inside_aps INTEGER,
    maximum_supported_aps INTEGER,
    remaining_aps INTEGER,
    total_ap_licenses INTEGER,
    local_ap_licenses INTEGER,
    server_ap_licenses INTEGER,
    remaining_local_ap_licenses INTEGER,
    sync_ap_licenses INTEGER,
    snapshot_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    collected_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_ac_fit_ap_unauthenticated_summary_1 UNIQUE (ac_device_uuid)
```

写入：`src/netconsole/repositories/ac_repository.py:1083 replace_fit_ap_unauthenticated`

读取：`src/netconsole/repositories/ac_repository.py:1182 get_fit_ap_unauthenticated_summary`、`src/netconsole/repositories/ac_repository.py:1190 list_fit_ap_unauthenticated_summaries`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_station_ap_capacity

局点覆盖 全部九站。

```sql
CREATE TABLE ac_station_ap_capacity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_name TEXT NOT NULL UNIQUE,
    ap_total INTEGER NOT NULL,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
)
```

索引

```sql
-- sqlite_autoindex_ac_station_ap_capacity_1 UNIQUE (site_name)
```

写入：`src/netconsole/repositories/ac_repository.py:2979 upsert_station_ap_capacity`、`src/netconsole/repositories/ac_repository.py:3002 upsert_station_ap_remark`

读取：`src/netconsole/repositories/ac_repository.py:2997 list_station_ap_capacities`、`src/netconsole/repositories/ac_repository.py:3002 upsert_station_ap_remark`、`src/netconsole/repositories/ac_repository.py:3022 list_station_ap_capacity_details`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_station_online_summary_history

局点覆盖 全部九站。

```sql
CREATE TABLE ac_station_online_summary_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_name TEXT NOT NULL,
    ap_total INTEGER NOT NULL,
    online_count INTEGER NOT NULL,
    offline_count INTEGER NOT NULL,
    online_rate TEXT,
    remark TEXT,
    collected_at TEXT NOT NULL,
    created_at TEXT NOT NULL
)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ac_trackside_ap_plan

局点覆盖 全部九站。

```sql
CREATE TABLE ac_trackside_ap_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    station_id TEXT NOT NULL DEFAULT '',
    sequence_no INTEGER NOT NULL DEFAULT 0,
    planning_order INTEGER,
    station_name TEXT NOT NULL,
    ap_count INTEGER NOT NULL DEFAULT 0,
    ap_start_address TEXT,
    subnet_mask TEXT NOT NULL DEFAULT '',
    mask_length INTEGER,
    ap_gateway TEXT,
    management_vlan INTEGER,
    ap_management_vlans TEXT NOT NULL,
    remark TEXT,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(mode, station_name),
    CHECK (sequence_no >= 0),
    CHECK (management_vlan IS NULL OR management_vlan BETWEEN 1 AND 4094)
)
```

索引

```sql
CREATE UNIQUE INDEX idx_trackside_plan_sequence
                ON ac_trackside_ap_plan(mode, sequence_no)
                WHERE mode = 'unified' AND sequence_no > 0

CREATE UNIQUE INDEX idx_trackside_plan_station_id
                ON ac_trackside_ap_plan(mode, station_id)
                WHERE mode = 'unified' AND station_id != ''

-- sqlite_autoindex_ac_trackside_ap_plan_1 UNIQUE (mode, station_name)
```

写入：`src/netconsole/core/database.py:3070 _apply_additive_schema_updates`、`src/netconsole/repositories/ac_repository.py:3076 replace_trackside_ap_plan_rows`、`src/netconsole/repositories/ac_repository.py:3099 upsert_trackside_ap_plan_row`、`src/netconsole/repositories/ap_management_vlan_repository.py:430 _replace_legacy_projection`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1690 _replace_trackside_ap_plan`、`src/netconsole/repositories/rail_transit_base_data_repository.py:978 _migrate_station_name_references`

读取：`src/netconsole/core/database.py:3070 _apply_additive_schema_updates`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ac_repository.py:3050 list_trackside_ap_plan`、`src/netconsole/repositories/ac_repository.py:4642 _list_trackside_ap_plan_by_mode`、`src/netconsole/repositories/ap_management_vlan_repository.py:318 list_export_rows`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1690 _replace_trackside_ap_plan`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1955 _station_reference_summary`、`src/netconsole/repositories/rail_transit_base_data_repository.py:978 _migrate_station_name_references`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:3076 replace_trackside_ap_plan_rows`、`src/netconsole/repositories/ac_repository.py:3117 delete_trackside_ap_plan_rows`、`src/netconsole/repositories/ap_management_vlan_repository.py:430 _replace_legacy_projection`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1235 _delete_station_and_unlink_references`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1690 _replace_trackside_ap_plan`、`src/netconsole/repositories/rail_transit_base_data_repository.py:405 clear_station_section_base_data`、`src/netconsole/repositories/rail_transit_base_data_repository.py:761 _apply_station_change`、`src/netconsole/repositories/rail_transit_base_data_repository.py:978 _migrate_station_name_references`

## ac_trackside_ap_plan_settings

局点覆盖 全部九站。

```sql
CREATE TABLE ac_trackside_ap_plan_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_ac_trackside_ap_plan_settings_1 UNIQUE (key)
```

写入：`src/netconsole/repositories/ac_repository.py:3036 set_trackside_ap_plan_mode`

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_entities

局点覆盖 全部九站。

```sql
CREATE TABLE ap_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ap_uuid TEXT NOT NULL UNIQUE,
    site_id TEXT,
    site_key TEXT,
    ac_device_uuid TEXT,
    ap_name TEXT,
    ap_mac TEXT,
    ap_id TEXT,
    ap_ip TEXT,
    serial_number TEXT,
    serial_identity_key TEXT,
    model TEXT,
    group_name TEXT,
    mode TEXT,
    state TEXT,
    state_raw TEXT,
    state_display TEXT,
    station TEXT,
    first_seen_at TEXT,
    last_seen_at TEXT,
    last_online_at TEXT,
    last_resource_update_at TEXT,
    connection_state TEXT,
    connection_record_raw_time TEXT,
    connection_record_resolved_time TEXT,
    connection_record_collected_at TEXT,
    last_online_time TEXT,
    offline_time TEXT,
    last_state_change_at TEXT,
    last_connection_record_seen_at TEXT,
    connection_reonline_count INTEGER NOT NULL DEFAULT 0,
    is_offline INTEGER DEFAULT 0,
    source TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
CREATE UNIQUE INDEX idx_ap_entities_serial_identity_global
            ON ap_entities(serial_identity_key)
            WHERE serial_identity_key IS NOT NULL
              AND serial_identity_key <> ''

CREATE INDEX idx_ap_entities_site_ac_apid_lookup
    ON ap_entities(site_id, ac_device_uuid, ap_id)
CREATE INDEX idx_ap_entities_site_ac_name_lookup
    ON ap_entities(site_id, ac_device_uuid, ap_name)
CREATE INDEX idx_ap_entities_site_connection_state ON ap_entities(site_id, connection_state)
CREATE UNIQUE INDEX idx_ap_entities_site_mac
    ON ap_entities(site_id, ap_mac)
    WHERE ap_mac IS NOT NULL AND trim(ap_mac) != ''
-- sqlite_autoindex_ap_entities_1 UNIQUE (ap_uuid)
```

写入：`src/netconsole/core/database.py:3748 _apply_fit_ap_serial_unique_migration`、`src/netconsole/core/database.py:3868 _backfill_fit_ap_entity_serial_numbers_from_resources`、`src/netconsole/core/database.py:3907 _apply_fit_ap_serial_identity_objects`、`src/netconsole/repositories/ac_repository.py:3936 _upsert_ap_entity`

读取：`src/netconsole/repositories/ac_repository.py:1033 list_fit_ap_resources_with_metadata_for_macs`、`src/netconsole/repositories/ac_repository.py:1211 list_ap_entities`、`src/netconsole/repositories/ac_repository.py:1244 list_offline_ap_entities`、`src/netconsole/repositories/ac_repository.py:1345 list_fit_ap_online_scope_rows`、`src/netconsole/repositories/ac_repository.py:1376 apply_fit_ap_connection_records`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ac_repository.py:1888 update_ap_entity_extension_by_mac`、`src/netconsole/repositories/ac_repository.py:3885 _merge_fit_ap_resource_identity`、`src/netconsole/repositories/ac_repository.py:3936 _upsert_ap_entity`、`src/netconsole/repositories/ac_repository.py:4208 _resource_for_payload`、`src/netconsole/repositories/ac_repository.py:999 list_all_fit_ap_resources_with_metadata`、`src/netconsole/repositories/ap_design_repository.py:780 _change_association`、`src/netconsole/repositories/ap_identity_repository.py:149 has_source_rows`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_extension_import_batches

局点覆盖 全部九站。

```sql
CREATE TABLE ap_extension_import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT,
    source_file TEXT,
    template_type TEXT,
    system_type TEXT,
    network_domain TEXT,
    import_time TEXT NOT NULL,
    total_rows INTEGER DEFAULT 0,
    success_rows INTEGER DEFAULT 0,
    updated_rows INTEGER DEFAULT 0,
    skipped_rows INTEGER DEFAULT 0,
    error_rows INTEGER DEFAULT 0,
    operator TEXT,
    remark TEXT
)
```

写入：`src/netconsole/repositories/ac_repository.py:1818 import_ap_extension_points`

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_extension_points

局点覆盖 全部九站。

```sql
CREATE TABLE ap_extension_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT,
    line_name TEXT,
    system_type TEXT,
    network_domain TEXT,
    belong_type TEXT,
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT,
    section_id TEXT NOT NULL DEFAULT '',
    section_name TEXT,
    section_start_station TEXT,
    section_end_station TEXT,
    yard_name TEXT,
    area_name TEXT,
    line_side TEXT,
    direction TEXT,
    location_class TEXT NOT NULL DEFAULT 'MAINLINE',
    participates_in_mainline INTEGER NOT NULL DEFAULT 1,
    location_class_source TEXT NOT NULL DEFAULT 'DEFAULT_MAINLINE',
    mileage_text TEXT,
    mileage_m REAL,
    distance_to_prev_m REAL,
    ap_point_code TEXT,
    ap_name TEXT,
    ap_vendor TEXT,
    ap_mac_norm TEXT,
    ap_mac_display TEXT,
    curve_radius_m REAL,
    curve_start_text TEXT,
    curve_start_m REAL,
    curve_end_text TEXT,
    curve_end_m REAL,
    curve_flag INTEGER DEFAULT 0,
    curve_impact_level TEXT,
    interval_risk_level TEXT,
    interval_risk_reason TEXT,
    install_scene TEXT,
    power_station TEXT,
    power_distribution TEXT,
    fiber_access_station TEXT,
    fiber_distribution TEXT,
    uplink_switch TEXT,
    uplink_port TEXT,
    optical_port TEXT,
    location_desc TEXT,
    remark TEXT,
    source_file TEXT,
    source_sheet TEXT,
    source_row INTEGER,
    import_batch_id TEXT,
    raw_payload_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_ap_extension_points_mac
    ON ap_extension_points(ap_mac_norm)
CREATE INDEX idx_ap_extension_points_name
    ON ap_extension_points(ap_name)
CREATE INDEX idx_ap_extension_points_section
    ON ap_extension_points(section_name)
CREATE INDEX idx_ap_extension_points_section_id ON ap_extension_points(section_id)
CREATE INDEX idx_ap_extension_points_station
    ON ap_extension_points(station_name, line_side, mileage_m)
CREATE INDEX idx_ap_extension_points_station_id ON ap_extension_points(station_id)
CREATE UNIQUE INDEX idx_base_section_id_unique ON ap_extension_points(section_id) WHERE belong_type = '__base_section__' AND section_id != ''
CREATE UNIQUE INDEX idx_base_station_id_unique ON ap_extension_points(station_id) WHERE belong_type = '__base_station__' AND station_id != ''
```

写入：`src/netconsole/core/database.py:4800 _backfill_rail_base_master_ids`、`src/netconsole/core/database.py:4896 _migrate_trackside_ap_locations`、`src/netconsole/repositories/ac_repository.py:1771 upsert_ap_extension_point`、`src/netconsole/repositories/ac_repository.py:1818 import_ap_extension_points`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1092 _migrate_section_node_uids`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1160 _apply_section_change`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1235 _delete_station_and_unlink_references`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1314 _delete_section_and_unlink_references`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1366 _replace_metadata_row`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1486 _apply_ap_change`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1835 _resolve_plan_station`、`src/netconsole/repositories/rail_transit_base_data_repository.py:405 clear_station_section_base_data`、`src/netconsole/repositories/rail_transit_base_data_repository.py:685 rollback_changes`、`src/netconsole/repositories/rail_transit_base_data_repository.py:725 _apply_operation`、`src/netconsole/repositories/rail_transit_base_data_repository.py:978 _migrate_station_name_references`

读取：`src/netconsole/application/rail_transit/ap_engineering_service.py:92 start_fit_ap_metadata_save`、`src/netconsole/core/database.py:3070 _apply_additive_schema_updates`、`src/netconsole/core/database.py:4740 _requires_trackside_ap_location_migration`、`src/netconsole/core/database.py:4769 _requires_rail_base_identity_migration`、`src/netconsole/core/database.py:4800 _backfill_rail_base_master_ids`、`src/netconsole/core/database.py:4845 _validate_rail_base_identity_migration`、`src/netconsole/core/database.py:4896 _migrate_trackside_ap_locations`、`src/netconsole/core/database.py:4969 _validate_trackside_ap_location_migration`、`src/netconsole/repositories/ac_repository.py:1268 list_ap_extension_points`、`src/netconsole/repositories/ac_repository.py:1329 list_trackside_ap_scope_reference_rows`、`src/netconsole/repositories/ac_repository.py:1502 list_trackside_ap_runtime_station_evidence_rows`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ac_repository.py:1766 get_ap_extension_point`、`src/netconsole/repositories/ac_repository.py:1818 import_ap_extension_points`、`src/netconsole/repositories/ac_repository.py:4376 _find_ap_extension_existing_id`、`src/netconsole/repositories/ac_repository.py:4658 _trackside_ap_plan_station_rows`、`src/netconsole/repositories/ap_identity_repository.py:149 has_source_rows`、`src/netconsole/repositories/ap_identity_repository.py:439 _load_base_rows`、`src/netconsole/repositories/ap_identity_repository.py:576 _load_lldp_station_evidence`、`src/netconsole/repositories/rail_device_engineering_repository.py:26 save_device_engineering`、`src/netconsole/repositories/rail_infrastructure_repository.py:287 station_device_affiliations`、`src/netconsole/repositories/rail_infrastructure_repository.py:878 _organization_node_identity`、`src/netconsole/repositories/rail_relationship_repository.py:683 _maintenance_context`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1092 _migrate_section_node_uids`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1134 _assert_no_section_self_loops`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1235 _delete_station_and_unlink_references`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1314 _delete_section_and_unlink_references`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1366 _replace_metadata_row`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1486 _apply_ap_change`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1554 _replace_device_station_bindings`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1690 _replace_trackside_ap_plan`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1835 _resolve_plan_station`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1918 _ensure_engineering_unreferenced`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1955 _station_reference_summary`、`src/netconsole/repositories/rail_transit_base_data_repository.py:2081 _clear_impact_counts`、`src/netconsole/repositories/rail_transit_base_data_repository.py:2121 _section_reference_count`、`src/netconsole/repositories/rail_transit_base_data_repository.py:227 list_ap_records`、`src/netconsole/repositories/rail_transit_base_data_repository.py:405 clear_station_section_base_data`、`src/netconsole/repositories/rail_transit_base_data_repository.py:685 rollback_changes`、`src/netconsole/repositories/rail_transit_base_data_repository.py:725 _apply_operation`、`src/netconsole/repositories/rail_transit_base_data_repository.py:761 _apply_station_change`、`src/netconsole/services/ac/mesh_link_query_service.py:1046 _static_ap_index`、`src/netconsole/services/ac/query_service.py:1957 _station_reference_context`、`src/netconsole/services/device_management_web_service.py:1060 get_maintenance_options`、`src/netconsole/services/rail_transit/base_data_query_service.py:1076 _with_lldp_station_suggestions`、`src/netconsole/services/rail_transit/base_data_query_service.py:1205 _issues_for_page`、`src/netconsole/services/rail_transit/base_data_query_service.py:722 _list_aps_sql_first`、`src/netconsole/services/rail_transit/base_data_query_service.py:960 _points_from_rows`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:1802 delete_ap_extension_points`、`src/netconsole/repositories/ac_repository.py:1812 clear_ap_extension_points`、`src/netconsole/repositories/rail_infrastructure_repository.py:1320 _delete_base_station`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1235 _delete_station_and_unlink_references`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1314 _delete_section_and_unlink_references`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1486 _apply_ap_change`、`src/netconsole/repositories/rail_transit_base_data_repository.py:405 clear_station_section_base_data`、`src/netconsole/repositories/rail_transit_base_data_repository.py:685 rollback_changes`、`src/netconsole/repositories/rail_transit_base_data_repository.py:761 _apply_station_change`

## ap_identity_conflicts

局点覆盖 全部九站。

```sql
CREATE TABLE ap_identity_conflicts (
    conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL DEFAULT 'current',
    entity_id TEXT NOT NULL,
    conflict_type TEXT NOT NULL,
    ac_value TEXT,
    base_value TEXT,
    effective_source TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    resolved_at TEXT,
    details_json TEXT,
    FOREIGN KEY(entity_id) REFERENCES ap_identity_entities(entity_id) ON DELETE CASCADE,
    UNIQUE(site_id, entity_id, conflict_type)
)
```

索引

```sql
CREATE INDEX idx_ap_identity_conflicts_site_active
    ON ap_identity_conflicts(site_id, resolved_at, conflict_type)
-- sqlite_autoindex_ap_identity_conflicts_1 UNIQUE (site_id, entity_id, conflict_type)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/repositories/ap_identity_repository.py:415 conflict_rows`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_identity_entities

局点覆盖 全部九站。

```sql
CREATE TABLE ap_identity_entities (
    entity_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL DEFAULT 'current',
    effective_ap_name TEXT,
    effective_ap_mac_key TEXT,
    effective_ap_mac_display TEXT,
    effective_station TEXT,
    effective_section TEXT,
    effective_point_code TEXT,
    effective_serial_number TEXT,
    effective_location TEXT,
    effective_mileage TEXT,
    effective_direction TEXT,
    effective_belong_type TEXT,
    station_source TEXT NOT NULL DEFAULT 'unresolved',
    section_source TEXT NOT NULL DEFAULT 'unresolved',
    location_source TEXT NOT NULL DEFAULT 'unresolved',
    mileage_source TEXT NOT NULL DEFAULT 'unresolved',
    direction_source TEXT NOT NULL DEFAULT 'unresolved',
    belong_type_source TEXT NOT NULL DEFAULT 'unresolved',
    topology_warning TEXT,
    ac_ap_uuid TEXT,
    ac_device_uuid TEXT,
    ac_ap_name TEXT,
    ac_ap_mac_key TEXT,
    ac_station TEXT,
    ac_section TEXT,
    ac_updated_at TEXT,
    base_record_id TEXT,
    base_ap_name TEXT,
    base_ap_mac_key TEXT,
    base_station TEXT,
    base_section TEXT,
    base_updated_at TEXT,
    effective_source TEXT NOT NULL,
    identity_status TEXT NOT NULL,
    data_quality_warning TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_ap_identity_entities_site_mac
    ON ap_identity_entities(site_id, effective_ap_mac_key)
CREATE INDEX idx_ap_identity_entities_site_name
    ON ap_identity_entities(site_id, effective_ap_name)
CREATE INDEX idx_ap_identity_entities_site_station
    ON ap_identity_entities(site_id, effective_station)
-- sqlite_autoindex_ap_identity_entities_1 UNIQUE (entity_id)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/database.py:4634 _backfill_ap_identity_radio_evidence`、`src/netconsole/repositories/ap_identity_repository.py:168 exact_alias_rows`、`src/netconsole/repositories/ap_identity_repository.py:189 list_alias_entity_rows`、`src/netconsole/repositories/ap_identity_repository.py:219 exact_alias_snapshot`、`src/netconsole/repositories/ap_identity_repository.py:262 prefix_rows`、`src/netconsole/repositories/ap_identity_repository.py:288 exact_name_rows`、`src/netconsole/repositories/ap_identity_repository.py:315 entity_row`、`src/netconsole/repositories/ap_identity_repository.py:332 identity_key_rows`、`src/netconsole/repositories/ap_identity_repository.py:368 list_entity_rows`、`src/netconsole/repositories/ap_identity_repository.py:385 search_entity_rows`、`src/netconsole/repositories/ap_identity_repository.py:415 conflict_rows`、`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`、`src/netconsole/services/ac/mesh_link_query_service.py:236 current_link_summaries_for_ap_macs`、`src/netconsole/services/ap_identity/runtime_context.py:193 load_site_contexts`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_identity_h3c_prefixes

局点覆盖 全部九站。

```sql
CREATE TABLE ap_identity_h3c_prefixes (
    prefix_id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL DEFAULT 'current',
    entity_id TEXT NOT NULL,
    base_mac_key TEXT NOT NULL,
    prefix_key TEXT NOT NULL,
    prefix_bits INTEGER NOT NULL DEFAULT 36,
    derivation_rule TEXT NOT NULL,
    source TEXT NOT NULL,
    match_priority INTEGER NOT NULL,
    confidence INTEGER NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(entity_id) REFERENCES ap_identity_entities(entity_id) ON DELETE CASCADE,
    UNIQUE(site_id, entity_id, base_mac_key, prefix_bits, source)
)
```

索引

```sql
CREATE INDEX idx_ap_identity_h3c_prefix_lookup
    ON ap_identity_h3c_prefixes(
        site_id,
        prefix_bits,
        prefix_key,
        is_active,
        match_priority DESC
    )
-- sqlite_autoindex_ap_identity_h3c_prefixes_1 UNIQUE (site_id, entity_id, base_mac_key, prefix_bits, source)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/repositories/ap_identity_repository.py:262 prefix_rows`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_identity_index_state

局点覆盖 全部九站。

```sql
CREATE TABLE ap_identity_index_state (
    site_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 0,
    source_revision INTEGER NOT NULL DEFAULT -1,
    base_record_count INTEGER NOT NULL DEFAULT 0,
    ac_record_count INTEGER NOT NULL DEFAULT 0,
    entity_count INTEGER NOT NULL DEFAULT 0,
    alias_count INTEGER NOT NULL DEFAULT 0,
    prefix_count INTEGER NOT NULL DEFAULT 0,
    conflict_count INTEGER NOT NULL DEFAULT 0,
    actual_radio_alias_count INTEGER NOT NULL DEFAULT 0,
    actual_bssid_alias_count INTEGER NOT NULL DEFAULT 0,
    actual_bbssid_alias_count INTEGER NOT NULL DEFAULT 0,
    derived_alias_count INTEGER NOT NULL DEFAULT 0,
    ambiguous_alias_count INTEGER NOT NULL DEFAULT 0,
    build_duration_ms REAL NOT NULL DEFAULT 0,
    diagnostics_json TEXT,
    build_reason TEXT,
    built_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_ap_identity_index_state_1 UNIQUE (site_id)
```

写入：`src/netconsole/repositories/ap_identity_repository.py:663 _replace_index`

读取：`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ap_identity_repository.py:112 index_state`、`src/netconsole/repositories/ap_identity_repository.py:124 index_health`、`src/netconsole/repositories/ap_identity_repository.py:219 exact_alias_snapshot`、`src/netconsole/repositories/ap_identity_repository.py:332 identity_key_rows`、`src/netconsole/repositories/ap_identity_repository.py:38 rebuild_index`、`src/netconsole/services/rail_transit/mesh_analysis_query_service.py:574 _current_identity_revision`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_identity_mac_aliases

局点覆盖 全部九站。

```sql
CREATE TABLE ap_identity_mac_aliases (
    alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL DEFAULT 'current',
    entity_id TEXT NOT NULL,
    mac_key TEXT NOT NULL,
    mac_display TEXT NOT NULL,
    alias_type TEXT NOT NULL,
    source TEXT NOT NULL,
    match_priority INTEGER NOT NULL,
    confidence INTEGER NOT NULL,
    radio_id INTEGER,
    derivation_rule TEXT,
    is_exact INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(entity_id) REFERENCES ap_identity_entities(entity_id) ON DELETE CASCADE,
    UNIQUE(site_id, entity_id, mac_key, alias_type, source)
)
```

索引

```sql
CREATE INDEX idx_ap_identity_mac_alias_lookup
    ON ap_identity_mac_aliases(site_id, mac_key, is_active, match_priority DESC)
-- sqlite_autoindex_ap_identity_mac_aliases_1 UNIQUE (site_id, entity_id, mac_key, alias_type, source)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/database.py:4634 _backfill_ap_identity_radio_evidence`、`src/netconsole/repositories/ap_identity_repository.py:168 exact_alias_rows`、`src/netconsole/repositories/ap_identity_repository.py:189 list_alias_entity_rows`、`src/netconsole/repositories/ap_identity_repository.py:219 exact_alias_snapshot`、`src/netconsole/services/ac/mesh_link_query_service.py:236 current_link_summaries_for_ap_macs`、`src/netconsole/services/rail_transit/base_data_query_service.py:1076 _with_lldp_station_suggestions`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_identity_radio_evidence

局点覆盖 全部九站。

```sql
CREATE TABLE ap_identity_radio_evidence (
    ap_uuid TEXT NOT NULL,
    rid INTEGER NOT NULL,
    bbssid TEXT NOT NULL,
    collected_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(ap_uuid, rid)
)
```

索引

```sql
-- sqlite_autoindex_ap_identity_radio_evidence_1 UNIQUE (ap_uuid, rid)
```

写入：`src/netconsole/core/database.py:4634 _backfill_ap_identity_radio_evidence`、`src/netconsole/repositories/ac_repository.py:3309 _append_radio_history`

读取：`src/netconsole/repositories/ac_repository.py:3309 _append_radio_history`、`src/netconsole/repositories/ap_identity_repository.py:452 _load_ac_rows`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_identity_source_state

局点覆盖 全部九站。

```sql
CREATE TABLE ap_identity_source_state (
    site_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_ap_identity_source_state_1 UNIQUE (site_id)
```

写入：`src/netconsole/core/database.py:2280 _ap_identity_source_revision_schema`、`src/netconsole/core/database.py:4723 _restore_ap_identity_source_state`

读取：`src/netconsole/core/database.py:4634 _backfill_ap_identity_radio_evidence`、`src/netconsole/repositories/ap_identity_repository.py:138 _source_revision`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_lldp_history

局点覆盖 全部九站。

```sql
CREATE TABLE ap_lldp_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    history_uuid TEXT NOT NULL UNIQUE,
    ap_uuid TEXT NOT NULL,
    ap_mac TEXT,
    ap_name TEXT,
    serial_number TEXT,
    neighbor_switch_uuid TEXT,
    neighbor_switch_name TEXT,
    neighbor_switch_sysname TEXT,
    neighbor_switch_ip TEXT,
    neighbor_interface TEXT,
    collected_at TEXT,
    source_device_uuid TEXT,
    is_latest INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_ap_lldp_history_latest
    ON ap_lldp_history(ap_uuid, is_latest, collected_at)
-- sqlite_autoindex_ap_lldp_history_1 UNIQUE (history_uuid)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_optical_history

局点覆盖 全部九站。

```sql
CREATE TABLE ap_optical_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    history_uuid TEXT NOT NULL UNIQUE,
    ap_uuid TEXT NOT NULL,
    side TEXT,
    device_uuid TEXT,
    interface_name TEXT,
    rx_power TEXT,
    tx_power TEXT,
    alarm_status TEXT,
    collected_at TEXT,
    data_source TEXT,
    is_latest INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_ap_optical_history_latest
    ON ap_optical_history(ap_uuid, side, is_latest, collected_at)
-- sqlite_autoindex_ap_optical_history_1 UNIQUE (history_uuid)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_optical_treatment

局点覆盖 全部九站。

```sql
CREATE TABLE ap_optical_treatment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    ap_id TEXT NOT NULL DEFAULT '',
    section_name TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    first_detected_at TEXT NOT NULL DEFAULT '',
    last_abnormal_at TEXT NOT NULL DEFAULT '',
    first_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    first_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    current_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    current_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    current_ap_tx_dbm TEXT NOT NULL DEFAULT '',
    current_switch_tx_dbm TEXT NOT NULL DEFAULT '',
    recovered_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    first_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    current_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    current_ap_status TEXT NOT NULL DEFAULT 'unknown',
    current_switch_status TEXT NOT NULL DEFAULT 'unknown',
    current_status TEXT NOT NULL DEFAULT 'ABNORMAL',
    treatment_status TEXT NOT NULL DEFAULT 'PENDING',
    first_resolved_at TEXT NOT NULL DEFAULT '',
    last_resolved_at TEXT NOT NULL DEFAULT '',
    recurrence_count INTEGER NOT NULL DEFAULT 0,
    last_collected_at TEXT NOT NULL DEFAULT '',
    remark TEXT NOT NULL DEFAULT '',
    source_revision TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(site_id, ap_identity)
)
```

索引

```sql
CREATE INDEX idx_ap_optical_treatment_status
    ON ap_optical_treatment(site_id, current_status, treatment_status)
-- sqlite_autoindex_ap_optical_treatment_1 UNIQUE (site_id, ap_identity)
```

写入：`src/netconsole/core/database.py:4378 _backfill_ap_optical_treatment_serial_numbers`、`src/netconsole/core/storage/optical_retention.py:607 update_ap_optical_treatment`

读取：`src/netconsole/core/database.py:4378 _backfill_ap_optical_treatment_serial_numbers`、`src/netconsole/core/storage/optical_retention.py:607 update_ap_optical_treatment`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ac_repository.py:2225 list_ap_optical_treatments`、`src/netconsole/repositories/ac_repository.py:2253 list_current_optical_problem_counts_by_station`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:2025 repair_invalid_fit_ap_association_projection`

## ap_optical_treatment_events

局点覆盖 全部九站。

```sql
CREATE TABLE ap_optical_treatment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_uuid TEXT NOT NULL UNIQUE,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    ap_id TEXT NOT NULL DEFAULT '',
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    section_name TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    first_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    worst_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    last_abnormal_side TEXT NOT NULL DEFAULT 'UNKNOWN',
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    issue_type TEXT NOT NULL DEFAULT '',
    initial_severity TEXT NOT NULL DEFAULT '',
    worst_severity TEXT NOT NULL DEFAULT '',
    first_detected_at TEXT NOT NULL DEFAULT '',
    last_abnormal_at TEXT NOT NULL DEFAULT '',
    resolved_at TEXT NOT NULL DEFAULT '',
    first_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    worst_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_ap_rx_dbm TEXT NOT NULL DEFAULT '',
    first_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    worst_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_switch_rx_dbm TEXT NOT NULL DEFAULT '',
    first_rx_dbm TEXT NOT NULL DEFAULT '',
    worst_rx_dbm TEXT NOT NULL DEFAULT '',
    recovered_rx_dbm TEXT NOT NULL DEFAULT '',
    event_status TEXT NOT NULL DEFAULT 'OPEN'
        CHECK (event_status IN ('OPEN', 'RESOLVED')),
    treatment_status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (treatment_status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'IGNORED')),
    remark TEXT NOT NULL DEFAULT '',
    source_revision_first TEXT NOT NULL DEFAULT '',
    source_revision_last TEXT NOT NULL DEFAULT '',
    backfill_key TEXT NOT NULL DEFAULT '',
    backfill_source TEXT NOT NULL DEFAULT '',
    evidence_quality TEXT NOT NULL DEFAULT 'RUNTIME',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    last_observation_fingerprint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
)
```

索引

```sql
CREATE INDEX idx_ap_optical_treatment_events_ap_uuid
    ON ap_optical_treatment_events(ap_uuid)
CREATE UNIQUE INDEX idx_ap_optical_treatment_events_backfill_key
    ON ap_optical_treatment_events(site_id, backfill_key)
    WHERE trim(backfill_key) <> ''
CREATE INDEX idx_ap_optical_treatment_events_identity_time
    ON ap_optical_treatment_events(site_id, ap_identity, first_detected_at, id)
CREATE UNIQUE INDEX idx_ap_optical_treatment_events_one_open
    ON ap_optical_treatment_events(site_id, ap_identity)
    WHERE event_status = 'OPEN'
CREATE INDEX idx_ap_optical_treatment_events_serial
    ON ap_optical_treatment_events(serial_number)
CREATE INDEX idx_ap_optical_treatment_events_status
    ON ap_optical_treatment_events(site_id, event_status)
CREATE INDEX idx_ap_optical_treatment_events_switch
    ON ap_optical_treatment_events(switch_device_id, switch_interface)
CREATE INDEX idx_ap_optical_treatment_events_treatment
    ON ap_optical_treatment_events(site_id, treatment_status)
-- sqlite_autoindex_ap_optical_treatment_events_1 UNIQUE (event_uuid)
```

写入：`src/netconsole/core/storage/optical_retention.py:422 _record_ap_optical_treatment_event`、`src/netconsole/services/rail_transit/trackside_ap_issues.py:69 apply_trackside_issue_action`

读取：`src/netconsole/core/storage/optical_retention.py:404 _event_count`、`src/netconsole/core/storage/optical_retention.py:413 _event_summary_seed`、`src/netconsole/core/storage/optical_retention.py:422 _record_ap_optical_treatment_event`、`src/netconsole/repositories/ac_repository.py:2235 list_ap_optical_treatment_events`、`src/netconsole/services/rail_transit/trackside_ap_issues.py:55 list_trackside_issues`、`src/netconsole/services/rail_transit/trackside_ap_issues.py:69 apply_trackside_issue_action`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## ap_resource_snapshots

局点覆盖 全部九站。

```sql
CREATE TABLE ap_resource_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_uuid TEXT NOT NULL UNIQUE,
    ap_uuid TEXT NOT NULL,
    ac_device_uuid TEXT,
    collected_at TEXT,
    ap_name TEXT,
    ap_mac TEXT,
    ap_id TEXT,
    ap_ip TEXT,
    serial_number TEXT,
    model TEXT,
    group_name TEXT,
    state TEXT,
    state_raw TEXT,
    online_time TEXT,
    clients TEXT,
    mode TEXT,
    station TEXT,
    raw_source_type TEXT,
    created_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_ap_resource_snapshots_1 UNIQUE (snapshot_uuid)
```

写入：`src/netconsole/repositories/ac_repository.py:4060 _append_ap_resource_snapshot`

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## collect_runs

局点覆盖 全部九站。

```sql
CREATE TABLE collect_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collect_run_uuid TEXT NOT NULL UNIQUE,
    collect_type TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    raw_log_dir TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_collect_runs_1 UNIQUE (collect_run_uuid)
```

写入：`src/netconsole/repositories/device_fact_repository.py:1175 create_collect_run`、`src/netconsole/repositories/device_fact_repository.py:1223 update_collect_run_status`、`src/netconsole/repositories/device_fact_repository.py:1243 recover_orphaned_collect_runs`

读取：`src/netconsole/repositories/device_fact_repository.py:1191 get_collect_run`、`src/netconsole/repositories/device_fact_repository.py:1199 get_collect_runs`、`src/netconsole/repositories/device_fact_repository.py:1243 recover_orphaned_collect_runs`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## config_snapshots

局点覆盖 全部九站。

```sql
CREATE TABLE config_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER,
    device_uuid TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    type TEXT NOT NULL,
    file_path TEXT NOT NULL UNIQUE,
    hash TEXT NOT NULL,
    raw_log_path TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_config_snapshots_device_time
ON config_snapshots(device_uuid, timestamp DESC, id DESC, type)
-- sqlite_autoindex_config_snapshots_1 UNIQUE (file_path)
```

写入：`src/netconsole/repositories/config_snapshot_repository.py:35 create`

读取：`src/netconsole/repositories/config_snapshot_repository.py:124 raw_log_reference_count`、`src/netconsole/repositories/config_snapshot_repository.py:60 get`、`src/netconsole/repositories/config_snapshot_repository.py:67 list_for_device`、`src/netconsole/repositories/config_snapshot_repository.py:76 list_for_device_page`、`src/netconsole/repositories/config_snapshot_repository.py:93 count_for_device`、`src/netconsole/services/ac/query_service.py:2079 _snapshot_row`、`src/netconsole/services/ac/query_service.py:2142 _config_pair`、`src/netconsole/services/ac/query_service.py:925 list_config_snapshots`

删除及保留策略入口：`src/netconsole/repositories/config_snapshot_repository.py:117 delete`

## device_credential_states

局点覆盖 全部九站。

```sql
CREATE TABLE device_credential_states (
    device_uuid TEXT NOT NULL,
    credential_field TEXT NOT NULL,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    error_code TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (device_uuid, credential_field),
    FOREIGN KEY (device_uuid) REFERENCES devices(device_uuid) ON DELETE CASCADE
)
```

索引

```sql
-- sqlite_autoindex_device_credential_states_1 UNIQUE (device_uuid, credential_field)
```

写入：`src/netconsole/core/device_credential_store.py:137 replace_device_credential_state`

读取：`src/netconsole/core/database.py:3016 _requires_device_credential_state_repair`、`src/netconsole/core/device_credential_store.py:107 read_device_credential_states`、`src/netconsole/core/device_credential_store.py:251 credential_reentry_count`

删除及保留策略入口：`src/netconsole/core/device_credential_store.py:137 replace_device_credential_state`、`src/netconsole/core/device_credential_store.py:173 sanitize_device_credentials_for_package`

## device_deletion_audit

局点覆盖 全部九站。

```sql
CREATE TABLE device_deletion_audit (
    audit_id TEXT PRIMARY KEY NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    device_uuid TEXT NOT NULL,
    device_name TEXT NOT NULL DEFAULT '',
    primary_address TEXT NOT NULL DEFAULT '',
    device_vendor TEXT NOT NULL DEFAULT '',
    device_model TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    snapshot_json TEXT NOT NULL,
    relationship_snapshot_json TEXT NOT NULL DEFAULT '{}',
    history_counts_json TEXT NOT NULL DEFAULT '{}',
    base_revision TEXT NOT NULL DEFAULT '',
    deleted_by TEXT NOT NULL DEFAULT '',
    deleted_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX ix_device_deletion_audit_device_time
    ON device_deletion_audit(device_uuid, deleted_at DESC)
-- sqlite_autoindex_device_deletion_audit_1 UNIQUE (audit_id)
```

写入：`src/netconsole/repositories/device_repository.py:1049 _write_deletion_audit`

读取：`src/netconsole/repositories/device_repository.py:867 _history_counts`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_fact_recent

局点覆盖 全部九站。

```sql
CREATE TABLE device_fact_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_device_fact_recent_key_time
    ON device_fact_recent(device_uuid, changed_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/current_history_retention.py:237 list_device_fact_recent`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_fact_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE device_fact_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_device_fact_retention_meta_1 UNIQUE (key)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_facts

局点覆盖 全部九站。

```sql
CREATE TABLE device_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL UNIQUE,
    sysname TEXT,
    model TEXT,
    serial_number TEXT,
    mac_address TEXT,
    software_version TEXT,
    bootrom_version TEXT,
    vendor TEXT,
    uptime TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_device_facts_1 UNIQUE (device_uuid)
```

写入：`src/netconsole/repositories/device_fact_repository.py:290 upsert_device_fact`、`src/netconsole/repositories/device_fact_repository.py:328 update_latest_raw_log_path`、`src/netconsole/repositories/device_fact_repository.py:341 mark_device_collection_attempt`

读取：`src/netconsole/repositories/ac_repository.py:1461 list_trackside_switch_identity_rows`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ap_identity_repository.py:452 _load_ac_rows`、`src/netconsole/repositories/device_fact_repository.py:290 upsert_device_fact`、`src/netconsole/repositories/device_fact_repository.py:318 get_device_fact`、`src/netconsole/repositories/device_fact_repository.py:366 list_device_facts`、`src/netconsole/repositories/device_fact_repository.py:371 list_device_facts_for_uuids`、`src/netconsole/repositories/device_fact_repository.py:386 append_fact_history`、`src/netconsole/repositories/device_repository.py:832 _load_deletion_targets`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:484 _organization_assets`、`src/netconsole/services/device_compatibility/service.py:455 _read_local_fingerprint_rows`、`src/netconsole/services/neighbor_matcher.py:349 match_neighbor_device`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_facts_history

局点覆盖 全部九站。

```sql
CREATE TABLE device_facts_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    sysname TEXT,
    model TEXT,
    serial_number TEXT,
    mac_address TEXT,
    software_version TEXT,
    bootrom_version TEXT,
    vendor TEXT,
    uptime TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL
)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_groups

局点覆盖 全部九站。

```sql
CREATE TABLE device_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    name TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(site_id, name)
)
```

索引

```sql
-- sqlite_autoindex_device_groups_1 UNIQUE (site_id, name)
```

写入：`src/netconsole/repositories/device_group_repository.py:100 create`、`src/netconsole/repositories/device_group_repository.py:113 rename`、`src/netconsole/services/device_bulk_import.py:627 _resolve_group`、`src/netconsole/services/device_import_export.py:252 import_csv_atomic`、`src/netconsole/services/site_storage.py:3495 _rebind_device_group_scope`

读取：`src/netconsole/backend/api/main.py:2111 _validate_startup_database`、`src/netconsole/repositories/ac_repository.py:1502 list_trackside_ap_runtime_station_evidence_rows`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/device_group_repository.py:113 rename`、`src/netconsole/repositories/device_group_repository.py:154 exists_name`、`src/netconsole/repositories/device_group_repository.py:160 find_by_name`、`src/netconsole/repositories/device_group_repository.py:51 _list_rows`、`src/netconsole/repositories/device_group_repository.py:68 current_groups_by_device_uuid`、`src/netconsole/repositories/device_group_repository.py:93 get`、`src/netconsole/repositories/device_repository.py:1213 list`、`src/netconsole/repositories/device_repository.py:596 _normalize_maintenance_patch`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`、`src/netconsole/repositories/rail_infrastructure_repository.py:484 _organization_assets`、`src/netconsole/repositories/rail_relationship_repository.py:326 catalog`、`src/netconsole/repositories/rail_relationship_repository.py:683 _maintenance_context`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1605 _apply_mr_change`、`src/netconsole/services/device_bulk_import.py:180 _build_plan`、`src/netconsole/services/device_bulk_import.py:627 _resolve_group`、`src/netconsole/services/device_import_export.py:252 import_csv_atomic`、`src/netconsole/services/device_management_web_service.py:439 _migrate_vehicle_mr_device_types`、`src/netconsole/services/lightweight_site_database.py:444 build_site_migration_database`、`src/netconsole/services/site_lifecycle.py:203 _has_custom_device_groups`、`src/netconsole/services/site_storage.py:3422 _device_group_contract_from_connection`

删除及保留策略入口：`src/netconsole/repositories/device_group_repository.py:130 delete`

## device_interface_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE device_interface_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_device_interface_retention_meta_1 UNIQUE (key)
```

写入：`src/netconsole/core/storage/interface_retention.py:184 upsert_interface_current_and_history`

读取：`src/netconsole/core/storage/interface_retention.py:123 interface_retention_authority_enabled`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_interfaces

局点覆盖 全部九站。

```sql
CREATE TABLE device_interfaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    link_status TEXT,
    admin_status TEXT,
    physical_status TEXT,
    protocol_status TEXT,
    media_attribute TEXT,
    media_type TEXT,
    category TEXT,
    speed TEXT,
    duplex TEXT,
    interface_type TEXT,
    port_status TEXT,
    port_mode TEXT,
    pvid TEXT,
    native_vlan TEXT,
    tagged_vlans TEXT,
    untagged_vlans TEXT,
    pvid_source TEXT,
    pvid_verified INTEGER,
    vlan_config_status TEXT,
    vlan_config_collected_at TEXT,
    vlan_warnings TEXT,
    description TEXT,
    ip_address TEXT,
    mac_address TEXT,
    vlan TEXT,
    last_change TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    UNIQUE(device_uuid, interface_name)
)
```

索引

```sql
-- sqlite_autoindex_device_interfaces_1 UNIQUE (device_uuid, interface_name)
```

写入：`src/netconsole/core/storage/interface_retention.py:133 _insert_current`、`src/netconsole/core/storage/interface_retention.py:184 upsert_interface_current_and_history`

读取：`src/netconsole/core/storage/interface_retention.py:184 upsert_interface_current_and_history`、`src/netconsole/repositories/ac_repository.py:1461 list_trackside_switch_identity_rows`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/device_fact_repository.py:437 list_device_interfaces`、`src/netconsole/services/ac/query_service.py:1712 _switch_context`、`src/netconsole/services/neighbor_matcher.py:349 match_neighbor_device`

删除及保留策略入口：`src/netconsole/repositories/device_fact_repository.py:402 replace_device_interfaces`

## device_interfaces_history

局点覆盖 全部九站。

```sql
CREATE TABLE device_interfaces_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    link_status TEXT,
    admin_status TEXT,
    physical_status TEXT,
    protocol_status TEXT,
    media_attribute TEXT,
    media_type TEXT,
    category TEXT,
    speed TEXT,
    duplex TEXT,
    interface_type TEXT,
    port_status TEXT,
    port_mode TEXT,
    pvid TEXT,
    native_vlan TEXT,
    tagged_vlans TEXT,
    untagged_vlans TEXT,
    pvid_source TEXT,
    pvid_verified INTEGER,
    vlan_config_status TEXT,
    vlan_config_collected_at TEXT,
    vlan_warnings TEXT,
    description TEXT,
    ip_address TEXT,
    mac_address TEXT,
    vlan TEXT,
    last_change TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change'
, first_seen_at TEXT NOT NULL DEFAULT '', last_seen_at TEXT NOT NULL DEFAULT '')
```

索引

```sql
CREATE INDEX idx_device_interfaces_bounded_history_key_time ON device_interfaces_history(site_id, device_uuid, interface_name, changed_at DESC, id DESC)
CREATE INDEX idx_device_interfaces_history_device_interface_time
    ON device_interfaces_history(device_uuid, interface_name, collected_at DESC, id DESC)
```

写入：`src/netconsole/core/storage/interface_retention.py:154 _insert_history`

读取：`src/netconsole/core/storage/interface_retention.py:184 upsert_interface_current_and_history`、`src/netconsole/repositories/device_fact_repository.py:947 list_interface_history`

删除及保留策略入口：`src/netconsole/core/storage/interface_retention.py:184 upsert_interface_current_and_history`

## device_lldp_neighbors

局点覆盖 全部九站。

```sql
CREATE TABLE device_lldp_neighbors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    local_interface TEXT NOT NULL,
    scope TEXT,
    chassis_type TEXT,
    chassis_id TEXT,
    neighbor_sysname TEXT,
    neighbor_mac TEXT,
    port_id_type TEXT,
    neighbor_interface TEXT,
    neighbor_ip TEXT,
    holdtime INTEGER,
    ttl INTEGER,
    port_description TEXT,
    system_description TEXT,
    system_capabilities TEXT,
    pvid INTEGER,
    operational_mau TEXT,
    max_frame_size INTEGER,
    neighbor_device_uuid TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT ''
)
```

写入：`src/netconsole/core/storage/device_state_retention.py:134 upsert_device_lldp_current_and_history`、`src/netconsole/repositories/device_repository.py:1084 _remove_current_device_state`

读取：`src/netconsole/core/storage/device_state_retention.py:134 upsert_device_lldp_current_and_history`、`src/netconsole/repositories/ac_repository.py:1502 list_trackside_ap_runtime_station_evidence_rows`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ap_identity_repository.py:576 _load_lldp_station_evidence`、`src/netconsole/repositories/device_fact_repository.py:719 replace_lldp_neighbors`、`src/netconsole/repositories/device_fact_repository.py:803 list_lldp_neighbors`、`src/netconsole/repositories/device_fact_repository.py:894 list_lldp_neighbors_for_interface`、`src/netconsole/services/ap_identity/runtime_context.py:193 load_site_contexts`、`src/netconsole/services/neighbor_matcher.py:422 match_ap_from_device_lldp`、`src/netconsole/services/rail_transit/base_data_query_service.py:1076 _with_lldp_station_suggestions`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_lldp_neighbors_history

局点覆盖 全部九站。

```sql
CREATE TABLE device_lldp_neighbors_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    local_interface TEXT NOT NULL,
    scope TEXT,
    chassis_type TEXT,
    chassis_id TEXT,
    neighbor_sysname TEXT,
    neighbor_mac TEXT,
    port_id_type TEXT,
    neighbor_interface TEXT,
    neighbor_ip TEXT,
    holdtime INTEGER,
    ttl INTEGER,
    port_description TEXT,
    system_description TEXT,
    system_capabilities TEXT,
    pvid INTEGER,
    operational_mau TEXT,
    max_frame_size INTEGER,
    neighbor_device_uuid TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change'
, first_seen_at TEXT NOT NULL DEFAULT '', last_seen_at TEXT NOT NULL DEFAULT '')
```

索引

```sql
CREATE INDEX idx_device_lldp_bounded_history_key_time ON device_lldp_neighbors_history(site_id, device_uuid, local_interface, changed_at DESC, id DESC)
CREATE INDEX idx_device_lldp_history_device_interface_time
    ON device_lldp_neighbors_history(device_uuid, local_interface, collected_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/device_state_retention.py:134 upsert_device_lldp_current_and_history`、`src/netconsole/repositories/device_fact_repository.py:977 list_lldp_history`

删除及保留策略入口：`src/netconsole/core/storage/device_state_retention.py:134 upsert_device_lldp_current_and_history`

## device_lldp_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE device_lldp_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_device_lldp_retention_meta_1 UNIQUE (key)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_maintenance_audit

局点覆盖 全部九站。

```sql
CREATE TABLE device_maintenance_audit (
    audit_id TEXT PRIMARY KEY NOT NULL,
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    device_uuid TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    attempted_fields_json TEXT NOT NULL DEFAULT '{}',
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL,
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    attempt INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX ix_device_maintenance_audit_batch_device
    ON device_maintenance_audit(batch_id, device_uuid, attempt)
-- sqlite_autoindex_device_maintenance_audit_1 UNIQUE (audit_id)
```

写入：`src/netconsole/repositories/device_repository.py:685 _insert_maintenance_audit`

读取：`src/netconsole/repositories/device_repository.py:440 successful_maintenance_devices`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_maintenance_batch

局点覆盖 全部九站。

```sql
CREATE TABLE device_maintenance_batch (
    batch_id TEXT PRIMARY KEY NOT NULL,
    site_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    request_json TEXT NOT NULL,
    patch_json TEXT NOT NULL DEFAULT '{}',
    relationship_json TEXT NOT NULL DEFAULT '{}',
    items_json TEXT NOT NULL DEFAULT '[]',
    base_revision TEXT NOT NULL,
    current_revision TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('preview', 'running', 'completed', 'partial', 'failed')),
    actor TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (site_id, idempotency_key)
)
```

索引

```sql
CREATE INDEX ix_device_maintenance_batch_site_time
    ON device_maintenance_batch(site_id, created_at DESC)
-- sqlite_autoindex_device_maintenance_batch_1 UNIQUE (batch_id)
-- sqlite_autoindex_device_maintenance_batch_2 UNIQUE (site_id, idempotency_key)
```

写入：`src/netconsole/repositories/device_repository.py:353 create_maintenance_batch`、`src/netconsole/repositories/device_repository.py:414 update_maintenance_batch`

读取：`src/netconsole/repositories/device_repository.py:353 create_maintenance_batch`、`src/netconsole/repositories/device_repository.py:405 get_maintenance_batch`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## device_optical_modules

局点覆盖 全部九站。

```sql
CREATE TABLE device_optical_modules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    rx_power TEXT,
    tx_power TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    device_vendor TEXT,
    device_reported_status TEXT,
    threshold_source TEXT,
    transceiver_mode TEXT,
    vendor_part_number TEXT,
    vendor_revision TEXT,
    vendor_serial_number TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    status TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT ''
)
```

写入：`src/netconsole/core/storage/device_state_retention.py:226 upsert_device_optical_current_and_history`

读取：`src/netconsole/core/storage/device_state_retention.py:226 upsert_device_optical_current_and_history`、`src/netconsole/repositories/device_fact_repository.py:556 load`、`src/netconsole/repositories/device_fact_repository.py:638 list_optical_modules_all`、`src/netconsole/repositories/device_fact_repository.py:659 list_optical_modules_bounded`、`src/netconsole/services/ac/query_service.py:1712 _switch_context`、`src/netconsole/services/neighbor_matcher.py:472 find_neighbor_optical_module`

删除及保留策略入口：`src/netconsole/repositories/device_fact_repository.py:524 replace_optical_modules`

## device_optical_modules_history

局点覆盖 全部九站。

```sql
CREATE TABLE device_optical_modules_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL,
    interface_name TEXT NOT NULL,
    rx_power TEXT,
    tx_power TEXT,
    temperature TEXT,
    voltage TEXT,
    bias_current TEXT,
    module_model TEXT,
    module_serial_number TEXT,
    module_vendor TEXT,
    wavelength TEXT,
    transmission_distance TEXT,
    connector_type TEXT,
    device_vendor TEXT,
    device_reported_status TEXT,
    threshold_source TEXT,
    transceiver_mode TEXT,
    vendor_part_number TEXT,
    vendor_revision TEXT,
    vendor_serial_number TEXT,
    rx_low_alarm TEXT,
    rx_high_alarm TEXT,
    tx_low_alarm TEXT,
    tx_high_alarm TEXT,
    rx_low_warning TEXT,
    rx_high_warning TEXT,
    tx_low_warning TEXT,
    tx_high_warning TEXT,
    status TEXT,
    collected_at TEXT NOT NULL,
    collect_run_uuid TEXT,
    raw_log_path TEXT,
    updated_at TEXT,
    created_at TEXT NOT NULL,
    site_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change'
, first_seen_at TEXT NOT NULL DEFAULT '', last_seen_at TEXT NOT NULL DEFAULT '')
```

索引

```sql
CREATE INDEX idx_device_optical_bounded_history_key_time ON device_optical_modules_history(site_id, device_uuid, interface_name, changed_at DESC, id DESC)
CREATE INDEX idx_device_optical_history_device_interface_time
    ON device_optical_modules_history(device_uuid, interface_name, collected_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/device_state_retention.py:226 upsert_device_optical_current_and_history`、`src/netconsole/repositories/device_fact_repository.py:586 list_optical_history_for_uuids`、`src/netconsole/repositories/device_fact_repository.py:962 list_optical_history`

删除及保留策略入口：`src/netconsole/core/storage/device_state_retention.py:226 upsert_device_optical_current_and_history`

## device_optical_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE device_optical_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_device_optical_retention_meta_1 UNIQUE (key)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## devices

局点覆盖 全部九站。

```sql
CREATE TABLE devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_uuid TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    system_name TEXT,
    mac_address TEXT,
    location TEXT,
    group_id INTEGER,
    device_vendor TEXT NOT NULL DEFAULT 'H3C',
    device_type TEXT,
    work_scope_status TEXT NOT NULL DEFAULT 'included'
        CHECK(work_scope_status IN ('included', 'excluded')),
    work_scope_reason TEXT,
    work_scope_updated_at TEXT,
    work_scope_updated_by TEXT,
    primary_address TEXT NOT NULL,
    normalized_primary_address TEXT,
    backup_address TEXT,
    protocol TEXT DEFAULT 'SSH',
    port INTEGER DEFAULT 22,
    username TEXT,
    password TEXT,
    ssh_enabled INTEGER DEFAULT 1,
    ssh_port INTEGER DEFAULT 22,
    telnet_enabled INTEGER DEFAULT 0,
    telnet_port INTEGER DEFAULT 23,
    ssh_username TEXT,
    ssh_password TEXT,
    telnet_username TEXT,
    telnet_password TEXT,
    snmp_enabled INTEGER DEFAULT 1,
    snmp_v1_enabled INTEGER DEFAULT 0,
    snmp_v2c_enabled INTEGER DEFAULT 1,
    snmp_port INTEGER DEFAULT 161,
    snmp_ro_community TEXT,
    snmp_timeout_ms INTEGER DEFAULT 2000,
    snmp_retries INTEGER DEFAULT 1,
    https_port INTEGER,
    tunnel_enabled INTEGER DEFAULT 0,
    tunnel1_enabled INTEGER DEFAULT 0,
    tunnel1_host TEXT,
    tunnel1_port INTEGER DEFAULT 22,
    tunnel1_username TEXT,
    tunnel1_password TEXT,
    tunnel1_local_port_mode TEXT DEFAULT 'auto',
    tunnel1_local_port INTEGER,
    tunnel2_enabled INTEGER DEFAULT 0,
    tunnel2_host TEXT,
    tunnel2_port INTEGER DEFAULT 22,
    tunnel2_username TEXT,
    tunnel2_password TEXT,
    tunnel2_local_port_mode TEXT DEFAULT 'auto',
    tunnel2_local_port INTEGER,
    remark TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_devices_work_scope_status ON devices(work_scope_status)
-- sqlite_autoindex_devices_1 UNIQUE (device_uuid)
CREATE UNIQUE INDEX uq_devices_normalized_primary_address
    ON devices(normalized_primary_address)
    WHERE normalized_primary_address IS NOT NULL
      AND normalized_primary_address <> ''
```

写入：`src/netconsole/core/database.py:3070 _apply_additive_schema_updates`、`src/netconsole/core/database.py:4479 _apply_device_address_migration`、`src/netconsole/core/device_credential_store.py:173 sanitize_device_credentials_for_package`、`src/netconsole/repositories/device_group_repository.py:130 delete`、`src/netconsole/repositories/device_repository.py:106 create`、`src/netconsole/repositories/device_repository.py:1323 update_classification_many`、`src/netconsole/repositories/device_repository.py:1389 update_device_classification_batch`、`src/netconsole/repositories/device_repository.py:1506 update_group`、`src/netconsole/repositories/device_repository.py:1515 update_https_port`、`src/netconsole/repositories/device_repository.py:1526 update_system_name_by_uuid`、`src/netconsole/repositories/device_repository.py:1541 update_mac_address_by_uuid`、`src/netconsole/repositories/device_repository.py:223 update`、`src/netconsole/repositories/device_repository.py:501 apply_maintenance_patch`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1605 _apply_mr_change`、`src/netconsole/services/device_bulk_import.py:657 _insert_device`、`src/netconsole/services/device_bulk_import.py:686 _update_device`、`src/netconsole/services/device_bulk_import.py:94 apply_csv_atomic`、`src/netconsole/services/device_import_export.py:252 import_csv_atomic`、`src/netconsole/services/device_management_web_service.py:439 _migrate_vehicle_mr_device_types`

读取：`src/netconsole/core/database.py:3016 _requires_device_credential_state_repair`、`src/netconsole/core/database.py:4479 _apply_device_address_migration`、`src/netconsole/core/database.py:4549 _requires_device_address_migration`、`src/netconsole/core/database.py:4583 _requires_device_classification_migration`、`src/netconsole/core/database.py:4999 _validate_device_classification_migration`、`src/netconsole/core/database.py:5050 _validate_legacy_operation_status_values`、`src/netconsole/core/database.py:5073 _legacy_operation_status_counts`、`src/netconsole/core/database.py:5146 _device_migration_fingerprint`、`src/netconsole/core/device_credential_store.py:173 sanitize_device_credentials_for_package`、`src/netconsole/core/device_credential_store.py:274 repair_device_credential_states`、`src/netconsole/repositories/ac_repository.py:1610 trackside_online_status_revision`、`src/netconsole/repositories/ap_identity_repository.py:452 _load_ac_rows`、`src/netconsole/repositories/asset_reference_repository.py:36 device`、`src/netconsole/repositories/device_group_repository.py:136 count_devices`、`src/netconsole/repositories/device_group_repository.py:141 device_totals`、`src/netconsole/repositories/device_group_repository.py:149 counts`、`src/netconsole/repositories/device_group_repository.py:68 current_groups_by_device_uuid`、`src/netconsole/repositories/device_repository.py:1170 exists_by_uuid`、`src/netconsole/repositories/device_repository.py:1323 update_classification_many`、`src/netconsole/repositories/device_repository.py:1389 update_device_classification_batch`、`src/netconsole/repositories/device_repository.py:596 _normalize_maintenance_patch`、`src/netconsole/repositories/rail_device_engineering_repository.py:10 device_engineering_read_source`、`src/netconsole/repositories/rail_device_engineering_repository.py:26 save_device_engineering`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`、`src/netconsole/repositories/rail_infrastructure_repository.py:951 _organization_node_preflight`、`src/netconsole/repositories/rail_relationship_repository.py:326 catalog`、`src/netconsole/repositories/rail_relationship_repository.py:683 _maintenance_context`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1554 _replace_device_station_bindings`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1605 _apply_mr_change`、`src/netconsole/services/ac/mesh_link_query_service.py:1194 _device_rows`、`src/netconsole/services/ac/mesh_link_refresh_service.py:793 load_mesh_link_controller`、`src/netconsole/services/ac/query_service.py:2079 _snapshot_row`、`src/netconsole/services/ac/query_service.py:2142 _config_pair`、`src/netconsole/services/ac/query_service.py:259 get_operation_summary`、`src/netconsole/services/ac/query_service.py:925 list_config_snapshots`、`src/netconsole/services/ap_identity/runtime_context.py:193 load_site_contexts`、`src/netconsole/services/device_bulk_import.py:180 _build_plan`、`src/netconsole/services/device_compatibility/service.py:455 _read_local_fingerprint_rows`、`src/netconsole/services/device_import_export.py:252 import_csv_atomic`、`src/netconsole/services/device_management_web_service.py:439 _migrate_vehicle_mr_device_types`、`src/netconsole/services/job_center/handlers/legacy_tasks.py:1655 _device_by_uuid`、`src/netconsole/services/job_center/handlers/legacy_tasks.py:2170 _trackside_device_detail_resolve`、`src/netconsole/services/lightweight_site_database.py:444 build_site_migration_database`、`src/netconsole/services/site_lifecycle.py:660 _looks_like_legacy_demo`、`src/netconsole/services/site_storage.py:3422 _device_group_contract_from_connection`

删除及保留策略入口：`src/netconsole/repositories/device_repository.py:720 delete_many_by_uuid`

## fit_ap_lldp_current

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_lldp_current (
    resource_key TEXT NOT NULL,
    ac_device_uuid TEXT NOT NULL DEFAULT '',
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    lldp_confidence INTEGER NOT NULL DEFAULT 0,
    local_interface TEXT NOT NULL DEFAULT '',
    local_interface_normalized TEXT NOT NULL DEFAULT '',
    lldp_neighbor TEXT NOT NULL DEFAULT '',
    neighbor_interface TEXT NOT NULL DEFAULT '',
    neighbor_interface_normalized TEXT NOT NULL DEFAULT '',
    neighbor_mac TEXT NOT NULL DEFAULT '',
    neighbor_mac_normalized TEXT NOT NULL DEFAULT '',
    neighbor_device_name TEXT NOT NULL DEFAULT '',
    neighbor_name TEXT NOT NULL DEFAULT '',
    lldp_match_status TEXT NOT NULL DEFAULT '',
    conflict_flag INTEGER NOT NULL DEFAULT 0,
    collected_at TEXT NOT NULL DEFAULT '',
    collect_run_uuid TEXT NOT NULL DEFAULT '',
    raw_log_path TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    source_revision TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(ac_device_uuid, ap_uuid)
)
```

索引

```sql
CREATE INDEX idx_fit_ap_lldp_current_interface
    ON fit_ap_lldp_current(local_interface_normalized)
CREATE INDEX idx_fit_ap_lldp_current_mac
    ON fit_ap_lldp_current(ap_mac_normalized)
-- sqlite_autoindex_fit_ap_lldp_current_1 UNIQUE (ac_device_uuid, ap_uuid)
```

写入：`src/netconsole/core/storage/lldp_retention.py:246 upsert_lldp_current_and_history`

读取：`src/netconsole/core/storage/lldp_retention.py:246 upsert_lldp_current_and_history`、`src/netconsole/repositories/ac_repository.py:2375 list_current_ap_lldp_states`、`src/netconsole/repositories/ac_repository.py:2400 list_current_fit_ap_lldp_by_ap`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## fit_ap_lldp_history

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_lldp_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_key TEXT NOT NULL,
    ac_device_uuid TEXT NOT NULL DEFAULT '',
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    lldp_confidence INTEGER NOT NULL DEFAULT 0,
    local_interface TEXT NOT NULL DEFAULT '',
    local_interface_normalized TEXT NOT NULL DEFAULT '',
    lldp_neighbor TEXT NOT NULL DEFAULT '',
    neighbor_interface TEXT NOT NULL DEFAULT '',
    neighbor_interface_normalized TEXT NOT NULL DEFAULT '',
    neighbor_mac TEXT NOT NULL DEFAULT '',
    neighbor_mac_normalized TEXT NOT NULL DEFAULT '',
    neighbor_device_name TEXT NOT NULL DEFAULT '',
    neighbor_name TEXT NOT NULL DEFAULT '',
    lldp_match_status TEXT NOT NULL DEFAULT '',
    conflict_flag INTEGER NOT NULL DEFAULT 0,
    collected_at TEXT NOT NULL DEFAULT '',
    collect_run_uuid TEXT NOT NULL DEFAULT '',
    raw_log_path TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL DEFAULT '',
    source_revision TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL DEFAULT ''
)
```

索引

```sql
CREATE INDEX idx_fit_ap_lldp_history_ac_resource_time
    ON fit_ap_lldp_history(ac_device_uuid, resource_key, changed_at DESC, id DESC)
CREATE INDEX idx_fit_ap_lldp_history_resource_time
    ON fit_ap_lldp_history(resource_key, changed_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/lldp_retention.py:246 upsert_lldp_current_and_history`、`src/netconsole/repositories/ac_repository.py:2298 list_fit_ap_lldp_history_by_ap`、`src/netconsole/repositories/ac_repository.py:2576 get_fit_ap_recent_change_counts`、`src/netconsole/repositories/ac_repository.py:2603 get_previous_ap_lldp_history`、`src/netconsole/repositories/ac_repository.py:2648 list_all_ap_lldp_history`

删除及保留策略入口：`src/netconsole/core/storage/lldp_retention.py:246 upsert_lldp_current_and_history`

## fit_ap_lldp_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_lldp_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_fit_ap_lldp_retention_meta_1 UNIQUE (key)
```

写入：`src/netconsole/core/storage/lldp_retention.py:246 upsert_lldp_current_and_history`

读取：`src/netconsole/repositories/ac_repository.py:2329 _bounded_lldp_authority_enabled`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## fit_ap_radio_current

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_radio_current (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    radio_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT '',
    band TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    bandwidth TEXT NOT NULL DEFAULT '',
    usage TEXT NOT NULL DEFAULT '',
    tx_power TEXT NOT NULL DEFAULT '',
    clients INTEGER,
    bbssid TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(site_id, ap_identity, radio_id)
)
```

索引

```sql
CREATE INDEX idx_fit_ap_radio_current_ap
    ON fit_ap_radio_current(site_id, ap_identity, radio_id)
-- sqlite_autoindex_fit_ap_radio_current_1 UNIQUE (site_id, ap_identity, radio_id)
```

写入：`src/netconsole/core/storage/radio_retention.py:185 upsert_radio_current_and_history`

读取：`src/netconsole/core/storage/radio_retention.py:185 upsert_radio_current_and_history`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## fit_ap_radio_history

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_radio_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    radio_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT '',
    band TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    bandwidth TEXT NOT NULL DEFAULT '',
    usage TEXT NOT NULL DEFAULT '',
    tx_power TEXT NOT NULL DEFAULT '',
    clients INTEGER,
    bbssid TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL DEFAULT ''
)
```

索引

```sql
CREATE INDEX idx_fit_ap_radio_history_key_time
    ON fit_ap_radio_history(site_id, ap_identity, radio_id, changed_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/radio_retention.py:185 upsert_radio_current_and_history`、`src/netconsole/repositories/ac_repository.py:2278 list_fit_ap_radio_history_by_ap`、`src/netconsole/repositories/ac_repository.py:2576 get_fit_ap_recent_change_counts`

删除及保留策略入口：`src/netconsole/core/storage/radio_retention.py:185 upsert_radio_current_and_history`

## fit_ap_radio_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_radio_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_fit_ap_radio_retention_meta_1 UNIQUE (key)
```

写入：`src/netconsole/core/storage/radio_retention.py:185 upsert_radio_current_and_history`

读取：`src/netconsole/repositories/ac_repository.py:2349 _bounded_radio_authority_enabled`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## fit_ap_resource_recent

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_resource_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    ap_uuid TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_fit_ap_resource_recent_key_time
    ON fit_ap_resource_recent(ac_device_uuid, ap_uuid, changed_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/current_history_retention.py:266 list_fit_ap_resource_recent`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## fit_ap_resource_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_resource_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_fit_ap_resource_retention_meta_1 UNIQUE (key)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## fit_ap_unauthenticated_recent

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_unauthenticated_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ac_device_uuid TEXT NOT NULL,
    identity_key TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_fit_ap_unauth_recent_key_time
    ON fit_ap_unauthenticated_recent(ac_device_uuid, identity_key, changed_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/current_history_retention.py:317 list_fit_ap_unauthenticated_recent`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## fit_ap_unauthenticated_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE fit_ap_unauthenticated_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_fit_ap_unauthenticated_retention_meta_1 UNIQUE (key)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## history_outbox

局点覆盖 hzl10、宁波地铁10号线。

```sql
CREATE TABLE history_outbox (
    event_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    entity_key TEXT NOT NULL,
    event_type TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0
)
```

索引

```sql
CREATE INDEX idx_history_outbox_created
    ON history_outbox(created_at, event_id)
-- sqlite_autoindex_history_outbox_1 UNIQUE (event_id)
```

写入：`src/netconsole/repositories/history_store.py:526 record_event`、`src/netconsole/repositories/history_store.py:720 drain`

读取：`src/netconsole/repositories/history_store.py:2511 _pending_count_on`、`src/netconsole/repositories/history_store.py:668 _prune_outbox_entity`、`src/netconsole/repositories/history_store.py:685 pending_count`、`src/netconsole/repositories/history_store.py:694 outbox_diagnostics`、`src/netconsole/repositories/history_store.py:720 drain`

删除及保留策略入口：`src/netconsole/repositories/history_store.py:668 _prune_outbox_entity`、`src/netconsole/repositories/history_store.py:720 drain`

## history_state

局点覆盖 hzl10、宁波地铁10号线。

```sql
CREATE TABLE history_state (
    kind TEXT NOT NULL,
    entity_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    last_recorded_at TEXT NOT NULL,
    state_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(kind, entity_key)
)
```

索引

```sql
-- sqlite_autoindex_history_state_1 UNIQUE (kind, entity_key)
```

写入：`src/netconsole/repositories/history_store.py:526 record_event`

读取：`src/netconsole/repositories/history_store.py:526 record_event`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## optical_current

局点覆盖 全部九站。

```sql
CREATE TABLE optical_current (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    side TEXT NOT NULL,
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    rx_dbm TEXT NOT NULL DEFAULT '',
    tx_dbm TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unknown',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(site_id, ap_identity, side),
    CHECK (side IN ('AP', 'SWITCH'))
)
```

索引

```sql
CREATE INDEX idx_optical_current_ap
    ON optical_current(site_id, ap_identity, side)
CREATE INDEX idx_optical_current_status
    ON optical_current(site_id, status, side)
-- sqlite_autoindex_optical_current_1 UNIQUE (site_id, ap_identity, side)
```

写入：`src/netconsole/core/storage/optical_retention.py:174 _upsert_current`

读取：`src/netconsole/core/storage/optical_retention.py:196 upsert_optical_current_and_history`、`src/netconsole/core/storage/optical_retention.py:256 _current_side_rows`、`src/netconsole/repositories/ac_repository.py:2212 load`

删除及保留策略入口：`src/netconsole/repositories/ac_repository.py:2025 repair_invalid_fit_ap_association_projection`、`src/netconsole/repositories/device_repository.py:1084 _remove_current_device_state`

## optical_history

局点覆盖 全部九站。

```sql
CREATE TABLE optical_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    ap_identity TEXT NOT NULL,
    ap_uuid TEXT NOT NULL DEFAULT '',
    ap_name TEXT NOT NULL DEFAULT '',
    ap_mac TEXT NOT NULL DEFAULT '',
    ap_mac_normalized TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    side TEXT NOT NULL,
    switch_device_id TEXT NOT NULL DEFAULT '',
    switch_name TEXT NOT NULL DEFAULT '',
    switch_interface TEXT NOT NULL DEFAULT '',
    rx_dbm TEXT NOT NULL DEFAULT '',
    tx_dbm TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unknown',
    source TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source_revision TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL DEFAULT '',
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL DEFAULT '',
    CHECK (side IN ('AP', 'SWITCH'))
)
```

索引

```sql
CREATE INDEX idx_optical_history_resource_time
    ON optical_history(site_id, ap_identity, side, changed_at DESC, id DESC)
```

写入：`src/netconsole/core/storage/optical_retention.py:186 _insert_history`

读取：`src/netconsole/core/storage/optical_retention.py:196 upsert_optical_current_and_history`、`src/netconsole/repositories/ac_repository.py:2178 list_fit_ap_optical_history`、`src/netconsole/repositories/ac_repository.py:2576 get_fit_ap_recent_change_counts`

删除及保留策略入口：`src/netconsole/core/storage/optical_retention.py:196 upsert_optical_current_and_history`

## optical_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE optical_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_optical_retention_meta_1 UNIQUE (key)
```

写入：`src/netconsole/core/storage/optical_retention.py:196 upsert_optical_current_and_history`

读取：`src/netconsole/repositories/ac_repository.py:2339 _bounded_optical_authority_enabled`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_design_association

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_association (
        id TEXT PRIMARY KEY NOT NULL,
        point_id TEXT NOT NULL REFERENCES rail_ap_design_point_identity(id),
        version_id TEXT NOT NULL,
        ap_uuid TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'replaced', 'closed', 'unlinked')),
        review_required INTEGER NOT NULL DEFAULT 0 CHECK (review_required IN (0, 1)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (version_id, point_id) REFERENCES rail_ap_design_point(version_id, point_id)
    )
```

索引

```sql
-- sqlite_autoindex_rail_ap_design_association_1 UNIQUE (id)
CREATE UNIQUE INDEX uq_rail_ap_design_active_ap
        ON rail_ap_design_association(ap_uuid) WHERE status = 'active'
CREATE UNIQUE INDEX uq_rail_ap_design_active_point
        ON rail_ap_design_association(point_id) WHERE status = 'active'
```

写入：`src/netconsole/repositories/ap_design_repository.py:648 publish`、`src/netconsole/repositories/ap_design_repository.py:780 _change_association`、`src/netconsole/services/lightweight_site_database.py:126 merge_engineering`

读取：`src/netconsole/repositories/ap_design_repository.py:325 _active_association`、`src/netconsole/repositories/ap_design_repository.py:698 published_points`、`src/netconsole/repositories/ap_design_repository.py:780 _change_association`、`src/netconsole/services/ap_identity/runtime_context.py:174 _source_token`、`src/netconsole/services/ap_identity/runtime_context.py:193 load_site_contexts`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_design_association_history

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_association_history (
        id INTEGER PRIMARY KEY,
        ap_uuid TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('link', 'replace', 'close', 'unlink')),
        before_json TEXT,
        after_json TEXT,
        created_at TEXT NOT NULL
    )
```

索引

```sql
CREATE INDEX ix_rail_ap_design_association_history_ap
        ON rail_ap_design_association_history(ap_uuid, id)
```

写入：`src/netconsole/repositories/ap_design_repository.py:780 _change_association`

读取：`src/netconsole/repositories/ap_design_repository.py:332 _association_history`、`src/netconsole/repositories/ap_design_repository.py:698 published_points`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_design_audit

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_audit (
        id INTEGER PRIMARY KEY,
        version_id TEXT NOT NULL REFERENCES rail_ap_design_version(id),
        action TEXT NOT NULL CHECK (action IN ('create', 'fork', 'save', 'publish')),
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
```

写入：`src/netconsole/repositories/ap_design_repository.py:174 _audit`

读取：`src/netconsole/repositories/ap_design_repository.py:618 _saved_review`、`src/netconsole/repositories/ap_design_repository.py:648 publish`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_design_point

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_point (
        version_id TEXT NOT NULL,
        point_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        position INTEGER NOT NULL,
        data_json TEXT NOT NULL,
        PRIMARY KEY (version_id, point_id),
        FOREIGN KEY (version_id, project_id) REFERENCES rail_ap_design_version(id, project_id),
        FOREIGN KEY (point_id, project_id) REFERENCES rail_ap_design_point_identity(id, project_id)
    )
```

索引

```sql
-- sqlite_autoindex_rail_ap_design_point_1 UNIQUE (version_id, point_id)
```

写入：`src/netconsole/repositories/ap_design_repository.py:390 ingest_published_workbook`、`src/netconsole/repositories/ap_design_repository.py:537 create_version`、`src/netconsole/repositories/ap_design_repository.py:555 save`

读取：`src/netconsole/repositories/ap_design_repository.py:112 _points`、`src/netconsole/repositories/ap_design_repository.py:537 create_version`、`src/netconsole/repositories/ap_design_repository.py:780 _change_association`

删除及保留策略入口：`src/netconsole/repositories/ap_design_repository.py:555 save`

## rail_ap_design_point_identity

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_point_identity (
        id TEXT PRIMARY KEY NOT NULL,
        project_id TEXT NOT NULL REFERENCES rail_ap_design_project(id),
        UNIQUE (id, project_id)
    )
```

索引

```sql
-- sqlite_autoindex_rail_ap_design_point_identity_1 UNIQUE (id)
-- sqlite_autoindex_rail_ap_design_point_identity_2 UNIQUE (id, project_id)
```

写入：`src/netconsole/repositories/ap_design_repository.py:390 ingest_published_workbook`、`src/netconsole/repositories/ap_design_repository.py:555 save`

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_design_project

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_project (
        id TEXT PRIMARY KEY NOT NULL,
        name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
        published_version_id TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (published_version_id, id) REFERENCES rail_ap_design_version(id, project_id)
    )
```

索引

```sql
-- sqlite_autoindex_rail_ap_design_project_1 UNIQUE (id)
```

写入：`src/netconsole/repositories/ap_design_repository.py:376 create_project`、`src/netconsole/repositories/ap_design_repository.py:390 ingest_published_workbook`、`src/netconsole/repositories/ap_design_repository.py:648 publish`

读取：`src/netconsole/repositories/ap_design_repository.py:364 list_projects`、`src/netconsole/repositories/ap_design_repository.py:390 ingest_published_workbook`、`src/netconsole/repositories/ap_design_repository.py:472 backfill_workbook_geometry`、`src/netconsole/repositories/ap_design_repository.py:698 published_points`、`src/netconsole/repositories/ap_design_repository.py:780 _change_association`、`src/netconsole/repositories/ap_design_repository.py:91 _project`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_design_schema

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_schema (
        version INTEGER PRIMARY KEY CHECK (version > 0)
    )
```

写入：`src/netconsole/repositories/ap_design_repository.py:191 _ensure_design_schema`

读取：`src/netconsole/repositories/ap_design_repository.py:75 _connection_has_schema`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_design_version

局点覆盖 hzdt-09。

```sql
CREATE TABLE rail_ap_design_version (
        id TEXT PRIMARY KEY NOT NULL,
        project_id TEXT NOT NULL REFERENCES rail_ap_design_project(id),
        number INTEGER NOT NULL CHECK (number > 0),
        status TEXT NOT NULL CHECK (status IN ('draft', 'published', 'archived')),
        revision INTEGER NOT NULL CHECK (revision >= 0),
        data_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (project_id, number),
        UNIQUE (id, project_id)
    )
```

索引

```sql
-- sqlite_autoindex_rail_ap_design_version_1 UNIQUE (id)
-- sqlite_autoindex_rail_ap_design_version_2 UNIQUE (project_id, number)
-- sqlite_autoindex_rail_ap_design_version_3 UNIQUE (id, project_id)
CREATE UNIQUE INDEX uq_rail_ap_design_published
        ON rail_ap_design_version(project_id) WHERE status = 'published'
```

写入：`src/netconsole/repositories/ap_design_repository.py:181 _insert_version`、`src/netconsole/repositories/ap_design_repository.py:390 ingest_published_workbook`、`src/netconsole/repositories/ap_design_repository.py:472 backfill_workbook_geometry`、`src/netconsole/repositories/ap_design_repository.py:555 save`、`src/netconsole/repositories/ap_design_repository.py:648 publish`

读取：`src/netconsole/repositories/ap_design_repository.py:102 _version`、`src/netconsole/repositories/ap_design_repository.py:149 _workspace`、`src/netconsole/repositories/ap_design_repository.py:390 ingest_published_workbook`、`src/netconsole/repositories/ap_design_repository.py:472 backfill_workbook_geometry`、`src/netconsole/repositories/ap_design_repository.py:537 create_version`、`src/netconsole/repositories/ap_design_repository.py:698 published_points`、`src/netconsole/repositories/ap_design_repository.py:780 _change_association`、`src/netconsole/services/site_storage.py:3765 _lightweight_drawing_references`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_engineering

局点覆盖 全部九站。

```sql
CREATE TABLE rail_ap_engineering (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ap_uuid TEXT NOT NULL UNIQUE,
    ap_name TEXT,
    site_name TEXT,
    station_id TEXT NOT NULL DEFAULT '',
    station_override_enabled INTEGER NOT NULL DEFAULT 0,
    station_override_source TEXT NOT NULL DEFAULT '',
    belong_type TEXT,
    belong_section TEXT,
    section_start_station TEXT,
    section_end_station TEXT,
    yard_name TEXT,
    area_name TEXT,
    mileage TEXT,
    location_note TEXT,
    direction TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_rail_ap_engineering_1 UNIQUE (ap_uuid)
```

写入：`src/netconsole/repositories/rail_ap_engineering_repository.py:48 save`、`src/netconsole/services/site_sync.py:1108 _apply_database_plan`

读取：`src/netconsole/services/site_sync.py:1108 _apply_database_plan`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_vlan_allocations

局点覆盖 全部九站。

```sql
CREATE TABLE rail_ap_vlan_allocations (
    ap_id TEXT PRIMARY KEY,
    ap_name TEXT NOT NULL DEFAULT '',
    point_code TEXT NOT NULL DEFAULT '',
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    section_name TEXT NOT NULL DEFAULT '',
    group_id TEXT NOT NULL,
    planned_ip TEXT NOT NULL,
    allocation_order INTEGER NOT NULL,
    is_manual INTEGER NOT NULL DEFAULT 0,
    is_locked INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    group_source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (group_id) REFERENCES rail_ap_vlan_groups(group_id) ON DELETE CASCADE,
    CHECK (is_manual IN (0, 1)),
    CHECK (is_locked IN (0, 1))
)
```

索引

```sql
CREATE INDEX idx_rail_ap_vlan_allocations_group_order
    ON rail_ap_vlan_allocations(group_id, allocation_order)
-- sqlite_autoindex_rail_ap_vlan_allocations_1 UNIQUE (ap_id)
```

写入：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`

读取：`src/netconsole/core/database.py:5281 _migrate_trackside_ap_vlan_allocation_references`、`src/netconsole/repositories/ap_management_vlan_repository.py:27 get_draft_from_connection`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_vlan_assignments

局点覆盖 全部九站。

```sql
CREATE TABLE rail_ap_vlan_assignments (
    assignment_id TEXT PRIMARY KEY,
    assignment_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (group_id) REFERENCES rail_ap_vlan_groups(group_id) ON DELETE CASCADE,
    UNIQUE (assignment_type, target_id),
    CHECK (assignment_type IN ('section_default', 'interval_default', 'ap_override'))
)
```

索引

```sql
CREATE INDEX idx_rail_ap_vlan_assignments_target
    ON rail_ap_vlan_assignments(target_id)
-- sqlite_autoindex_rail_ap_vlan_assignments_1 UNIQUE (assignment_id)
-- sqlite_autoindex_rail_ap_vlan_assignments_2 UNIQUE (assignment_type, target_id)
```

写入：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`

读取：`src/netconsole/repositories/ap_management_vlan_repository.py:27 get_draft_from_connection`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_vlan_group_members

局点覆盖 全部九站。

```sql
CREATE TABLE rail_ap_vlan_group_members (
    group_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    station_name TEXT NOT NULL,
    station_sequence INTEGER NOT NULL,
    ap_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (group_id, station_id),
    FOREIGN KEY (group_id) REFERENCES rail_ap_vlan_groups(group_id) ON DELETE CASCADE,
    UNIQUE (station_id),
    CHECK (ap_count >= 0)
)
```

索引

```sql
CREATE INDEX idx_rail_ap_vlan_members_station_name
    ON rail_ap_vlan_group_members(station_name)
-- sqlite_autoindex_rail_ap_vlan_group_members_1 UNIQUE (group_id, station_id)
-- sqlite_autoindex_rail_ap_vlan_group_members_2 UNIQUE (station_id)
```

写入：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`

读取：`src/netconsole/repositories/ap_management_vlan_repository.py:27 get_draft_from_connection`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_ap_vlan_groups

局点覆盖 全部九站。

```sql
CREATE TABLE rail_ap_vlan_groups (
    group_id TEXT PRIMARY KEY,
    line_id TEXT NOT NULL,
    group_code TEXT NOT NULL,
    group_name TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    management_vlan INTEGER,
    legacy_management_vlans TEXT NOT NULL DEFAULT '',
    network_address TEXT NOT NULL DEFAULT '',
    prefix_length INTEGER,
    subnet_mask TEXT NOT NULL DEFAULT '',
    default_gateway TEXT NOT NULL DEFAULT '',
    ap_start_ip TEXT NOT NULL DEFAULT '',
    ap_end_ip TEXT NOT NULL DEFAULT '',
    address_allocation_strategy TEXT NOT NULL DEFAULT 'station_then_point',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (line_id) REFERENCES rail_ap_vlan_plans(line_id) ON DELETE CASCADE,
    UNIQUE (line_id, group_code),
    UNIQUE (line_id, sequence),
    CHECK (management_vlan IS NULL OR management_vlan BETWEEN 1 AND 4094),
    CHECK (prefix_length IS NULL OR prefix_length BETWEEN 0 AND 32)
)
```

索引

```sql
CREATE INDEX idx_rail_ap_vlan_groups_line_sequence
    ON rail_ap_vlan_groups(line_id, sequence)
-- sqlite_autoindex_rail_ap_vlan_groups_1 UNIQUE (group_id)
-- sqlite_autoindex_rail_ap_vlan_groups_2 UNIQUE (line_id, group_code)
-- sqlite_autoindex_rail_ap_vlan_groups_3 UNIQUE (line_id, sequence)
```

写入：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`

读取：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`、`src/netconsole/repositories/ap_management_vlan_repository.py:27 get_draft_from_connection`

删除及保留策略入口：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`

## rail_ap_vlan_plans

局点覆盖 全部九站。

```sql
CREATE TABLE rail_ap_vlan_plans (
    line_id TEXT PRIMARY KEY,
    planning_mode TEXT NOT NULL,
    auto_group_station_count INTEGER NOT NULL DEFAULT 1,
    address_allocation_strategy TEXT NOT NULL DEFAULT 'station_then_point',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (planning_mode IN ('line_single', 'station_independent', 'station_grouped')),
    CHECK (auto_group_station_count BETWEEN 1 AND 4),
    CHECK (revision >= 1)
)
```

索引

```sql
-- sqlite_autoindex_rail_ap_vlan_plans_1 UNIQUE (line_id)
```

写入：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`

读取：`src/netconsole/repositories/ap_management_vlan_repository.py:151 replace_with_connection`、`src/netconsole/repositories/ap_management_vlan_repository.py:27 get_draft_from_connection`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_device_engineering

局点覆盖 全部九站。

```sql
CREATE TABLE rail_device_engineering (
    device_uuid TEXT PRIMARY KEY NOT NULL REFERENCES devices(device_uuid) ON DELETE CASCADE,
    station_id TEXT NOT NULL DEFAULT '',
    station_name TEXT NOT NULL DEFAULT '',
    project_phase TEXT NOT NULL DEFAULT 'unspecified'
        CHECK(project_phase IN ('phase_1', 'phase_2', 'phase_3', 'other', 'unspecified')),
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_rail_device_engineering_1 UNIQUE (device_uuid)
```

写入：`src/netconsole/repositories/rail_device_engineering_repository.py:26 save_device_engineering`

读取：`src/netconsole/repositories/device_repository.py:223 update`、`src/netconsole/repositories/rail_device_engineering_repository.py:10 device_engineering_read_source`、`src/netconsole/repositories/rail_device_engineering_repository.py:26 save_device_engineering`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_infra_ac_service

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_ac_service (
    ac_device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    PRIMARY KEY (ac_device_uuid, node_uid)
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_ac_service_1 UNIQUE (ac_device_uuid, node_uid)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`

读取：`src/netconsole/repositories/device_repository.py:918 _relationship_snapshot`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:951 _organization_node_preflight`、`src/netconsole/repositories/rail_relationship_repository.py:231 fit_ap_overview`、`src/netconsole/services/device_management_web_service.py:789 get_device_edit_profile`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:1329 _delete_rail_node`

## rail_infra_ap_assignment

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_ap_assignment (
    ap_identity_entity_id TEXT PRIMARY KEY NOT NULL CHECK (length(trim(ap_identity_entity_id)) > 0),
    station_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    direction TEXT NOT NULL DEFAULT 'unspecified'
        CHECK (direction IN ('up', 'down', 'not_applicable', 'unspecified')),
    section_uid TEXT NOT NULL DEFAULT '',
    area_type TEXT NOT NULL DEFAULT 'unspecified'
        CHECK (area_type IN (
            'section', 'stabling', 'access_line', 'turnback_track', 'crossover',
            'tail_track', 'loop', 'siding', 'other', 'unspecified'
        )),
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX ix_rail_infra_ap_assignment_station
    ON rail_infra_ap_assignment(station_uid, area_type, direction, section_uid)
-- sqlite_autoindex_rail_infra_ap_assignment_1 UNIQUE (ap_identity_entity_id)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`

读取：`src/netconsole/repositories/rail_infrastructure_repository.py:546 ap_assignments`、`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`

## rail_infra_device_link

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_device_link (
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    engineering_role TEXT NOT NULL DEFAULT '',
    section_uid TEXT,
    PRIMARY KEY (node_uid, device_uuid)
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_device_link_1 UNIQUE (node_uid, device_uuid)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:1240 reassign_organization_devices`、`src/netconsole/repositories/rail_infrastructure_repository.py:1525 _write_organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`、`src/netconsole/repositories/rail_relationship_repository.py:728 _change`

读取：`src/netconsole/repositories/device_repository.py:918 _relationship_snapshot`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:287 station_device_affiliations`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`、`src/netconsole/repositories/rail_infrastructure_repository.py:484 _organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:951 _organization_node_preflight`、`src/netconsole/services/device_management_web_service.py:789 get_device_edit_profile`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:1240 reassign_organization_devices`、`src/netconsole/repositories/rail_infrastructure_repository.py:1329 _delete_rail_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:1525 _write_organization_assets`

## rail_infra_device_project

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_device_project (
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    project_id TEXT NOT NULL REFERENCES rail_infra_project(project_id) ON DELETE RESTRICT,
    commissioning_stage TEXT NOT NULL DEFAULT '',
    engineering_status TEXT NOT NULL DEFAULT '',
    collect_enabled INTEGER CHECK (collect_enabled IN (0, 1)),
    statistics_enabled INTEGER CHECK (statistics_enabled IN (0, 1)),
    PRIMARY KEY (device_uuid, project_id)
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_device_project_1 UNIQUE (device_uuid, project_id)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1525 _write_organization_assets`

读取：`src/netconsole/repositories/device_repository.py:918 _relationship_snapshot`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:484 _organization_assets`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:1525 _write_organization_assets`

## rail_infra_device_section

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_device_section (
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    section_uid TEXT NOT NULL,
    engineering_role TEXT NOT NULL DEFAULT '',
    installation_location TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (device_uuid, section_uid)
)
```

索引

```sql
CREATE INDEX ix_rail_infra_device_section_section
    ON rail_infra_device_section(section_uid)
-- sqlite_autoindex_rail_infra_device_section_1 UNIQUE (device_uuid, section_uid)
```

写入：`src/netconsole/repositories/rail_relationship_repository.py:728 _change`

读取：`src/netconsole/repositories/device_repository.py:918 _relationship_snapshot`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/services/device_management_web_service.py:789 get_device_edit_profile`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_infra_node

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_node (
    node_uid TEXT PRIMARY KEY NOT NULL CHECK (length(trim(node_uid)) > 0),
    node_type TEXT NOT NULL CHECK (node_type IN ('station', 'depot', 'parking_yard', 'cocc', 'bocc')),
    code TEXT NOT NULL DEFAULT '',
    official_name TEXT NOT NULL CHECK (length(trim(official_name)) > 0)
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_node_1 UNIQUE (node_uid)
CREATE UNIQUE INDEX uq_rail_infra_station_code
    ON rail_infra_node(code) WHERE node_type = 'station' AND code <> ''
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1312 _materialize_rail_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`、`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_relationship_repository.py:792 node`、`src/netconsole/repositories/rail_transit_base_data_repository.py:906 _sync_organization_station_identity`

读取：`src/netconsole/repositories/ap_design_repository.py:780 _change_association`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1414 change_organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:287 station_device_affiliations`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`、`src/netconsole/repositories/rail_infrastructure_repository.py:546 ap_assignments`、`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`、`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:878 _organization_node_identity`、`src/netconsole/repositories/rail_infrastructure_repository.py:951 _organization_node_preflight`、`src/netconsole/repositories/rail_relationship_repository.py:231 fit_ap_overview`、`src/netconsole/repositories/rail_relationship_repository.py:326 catalog`、`src/netconsole/repositories/rail_relationship_repository.py:683 _maintenance_context`、`src/netconsole/repositories/rail_transit_base_data_repository.py:906 _sync_organization_station_identity`、`src/netconsole/services/device_management_web_service.py:1060 get_maintenance_options`、`src/netconsole/services/device_management_web_service.py:789 get_device_edit_profile`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:1329 _delete_rail_node`

## rail_infra_node_layout

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_node_layout (
    node_uid TEXT PRIMARY KEY NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE CASCADE,
    parent_uid TEXT REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    display_name TEXT NOT NULL DEFAULT '',
    display_code TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    custom INTEGER NOT NULL DEFAULT 0 CHECK (custom IN (0, 1)),
    CHECK (parent_uid IS NULL OR parent_uid <> node_uid)
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_node_layout_1 UNIQUE (node_uid)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_transit_base_data_repository.py:906 _sync_organization_station_identity`

读取：`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:287 station_device_affiliations`、`src/netconsole/repositories/rail_infrastructure_repository.py:546 ap_assignments`、`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:878 _organization_node_identity`、`src/netconsole/repositories/rail_infrastructure_repository.py:951 _organization_node_preflight`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:1329 _delete_rail_node`

## rail_infra_node_name

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_node_name (
    name_id TEXT PRIMARY KEY NOT NULL,
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    name_type TEXT NOT NULL CHECK (name_type IN ('engineering', 'historical')),
    source TEXT NOT NULL,
    valid_from TEXT,
    valid_to TEXT,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from)
)
```

索引

```sql
CREATE INDEX ix_rail_infra_node_name ON rail_infra_node_name(node_uid)
-- sqlite_autoindex_rail_infra_node_name_1 UNIQUE (name_id)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_transit_base_data_repository.py:906 _sync_organization_station_identity`

读取：`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_transit_base_data_repository.py:906 _sync_organization_station_identity`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:1329 _delete_rail_node`

## rail_infra_node_project

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_node_project (
    node_uid TEXT NOT NULL REFERENCES rail_infra_node(node_uid) ON DELETE RESTRICT,
    project_id TEXT NOT NULL REFERENCES rail_infra_project(project_id) ON DELETE RESTRICT,
    PRIMARY KEY (node_uid, project_id)
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_node_project_1 UNIQUE (node_uid, project_id)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`

读取：`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:951 _organization_node_preflight`

删除及保留策略入口：`src/netconsole/repositories/rail_infrastructure_repository.py:1127 merge_organization_node`、`src/netconsole/repositories/rail_infrastructure_repository.py:1329 _delete_rail_node`

## rail_infra_project

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_project (
    project_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    stage TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_project_1 UNIQUE (project_id)
```

写入：`src/netconsole/repositories/rail_relationship_repository.py:1066 save_project`

读取：`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1414 change_organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:484 _organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:532 organization_catalog`、`src/netconsole/repositories/rail_infrastructure_repository.py:951 _organization_node_preflight`、`src/netconsole/repositories/rail_relationship_repository.py:1066 save_project`、`src/netconsole/repositories/rail_relationship_repository.py:326 catalog`、`src/netconsole/repositories/rail_relationship_repository.py:683 _maintenance_context`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_infra_relation_audit

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_relation_audit (
    audit_id TEXT PRIMARY KEY NOT NULL,
    event_id TEXT REFERENCES rail_infra_relation_history(event_id) ON DELETE RESTRICT,
    site_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    response_json TEXT NOT NULL DEFAULT '{}',
    request_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_relation_audit_1 UNIQUE (audit_id)
```

写入：`src/netconsole/repositories/rail_ap_engineering_repository.py:48 save`、`src/netconsole/repositories/rail_device_engineering_repository.py:26 save_device_engineering`、`src/netconsole/repositories/rail_infrastructure_repository.py:1340 _record_device_reassignment`、`src/netconsole/repositories/rail_infrastructure_repository.py:1384 _record_node_operation`、`src/netconsole/repositories/rail_infrastructure_repository.py:1525 _write_organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`、`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_relationship_repository.py:1066 save_project`、`src/netconsole/repositories/rail_relationship_repository.py:362 mutate`、`src/netconsole/repositories/rail_relationship_repository.py:505 apply_device_maintenance_relation`、`src/netconsole/services/lightweight_site_database.py:126 merge_engineering`、`src/netconsole/services/site_storage.py:2864 publish_assets`、`src/netconsole/services/site_sync.py:1108 _apply_database_plan`

读取：`src/netconsole/repositories/rail_relationship_repository.py:1066 save_project`、`src/netconsole/repositories/rail_relationship_repository.py:362 mutate`、`src/netconsole/services/site_package_staging.py:144 reconcile_lightweight_merge`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_infra_relation_history

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_relation_history (
    event_id TEXT PRIMARY KEY NOT NULL,
    relation_type TEXT NOT NULL,
    relation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('create', 'update', 'terminate', 'replace')),
    source_uid TEXT NOT NULL DEFAULT '',
    target_uid TEXT NOT NULL DEFAULT '',
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    effective_from TEXT,
    effective_to TEXT,
    reason TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL,
    revision TEXT NOT NULL DEFAULT ''
)
```

索引

```sql
CREATE INDEX ix_rail_infra_relation_history_lookup
    ON rail_infra_relation_history(relation_type, relation_id, changed_at DESC)
-- sqlite_autoindex_rail_infra_relation_history_1 UNIQUE (event_id)
```

写入：`src/netconsole/repositories/device_repository.py:720 delete_many_by_uuid`、`src/netconsole/repositories/device_repository.py:953 _append_relationship_termination_history`、`src/netconsole/repositories/rail_infrastructure_repository.py:1340 _record_device_reassignment`、`src/netconsole/repositories/rail_infrastructure_repository.py:1384 _record_node_operation`、`src/netconsole/repositories/rail_infrastructure_repository.py:1525 _write_organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`、`src/netconsole/repositories/rail_infrastructure_repository.py:736 save_organization_node`、`src/netconsole/repositories/rail_relationship_repository.py:1066 save_project`、`src/netconsole/repositories/rail_relationship_repository.py:362 mutate`、`src/netconsole/repositories/rail_relationship_repository.py:505 apply_device_maintenance_relation`、`src/netconsole/repositories/rail_relationship_repository.py:985 _record_event`

读取：`src/netconsole/repositories/device_repository.py:867 _history_counts`、`src/netconsole/repositories/rail_relationship_repository.py:1044 deletion_preflight`、`src/netconsole/repositories/rail_relationship_repository.py:167 list_current`、`src/netconsole/repositories/rail_relationship_repository.py:283 list_history`、`src/netconsole/repositories/rail_transit_base_data_repository.py:1918 _ensure_engineering_unreferenced`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_infra_relation_state

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_relation_state (
    relation_id TEXT PRIMARY KEY NOT NULL,
    relation_type TEXT NOT NULL,
    source_uid TEXT NOT NULL,
    target_uid TEXT NOT NULL,
    state_json TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_relation_state_1 UNIQUE (relation_id)
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1525 _write_organization_assets`、`src/netconsole/repositories/rail_infrastructure_repository.py:274 _write_node_state`、`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`、`src/netconsole/repositories/rail_relationship_repository.py:362 mutate`、`src/netconsole/repositories/rail_relationship_repository.py:505 apply_device_maintenance_relation`、`src/netconsole/repositories/rail_relationship_repository.py:985 _record_event`

读取：`src/netconsole/repositories/device_repository.py:918 _relationship_snapshot`、`src/netconsole/repositories/rail_infrastructure_repository.py:255 _organization_node_settings`、`src/netconsole/repositories/rail_relationship_repository.py:115 _records`

删除及保留策略入口：`src/netconsole/repositories/device_repository.py:1084 _remove_current_device_state`、`src/netconsole/repositories/rail_infrastructure_repository.py:577 change_ap_assignments`

## rail_infra_train

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_train (
    train_uid TEXT PRIMARY KEY NOT NULL,
    train_no TEXT NOT NULL UNIQUE CHECK (length(trim(train_no)) > 0),
    name TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_train_1 UNIQUE (train_uid)
-- sqlite_autoindex_rail_infra_train_2 UNIQUE (train_no)
```

写入：`src/netconsole/repositories/rail_relationship_repository.py:792 node`

读取：`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1683 mr_assignments`、`src/netconsole/repositories/rail_relationship_repository.py:326 catalog`、`src/netconsole/repositories/rail_relationship_repository.py:683 _maintenance_context`、`src/netconsole/repositories/rail_relationship_repository.py:792 node`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## rail_infra_train_mr

局点覆盖 全部九站。

```sql
CREATE TABLE rail_infra_train_mr (
    assignment_id TEXT PRIMARY KEY NOT NULL,
    train_uid TEXT NOT NULL REFERENCES rail_infra_train(train_uid) ON DELETE RESTRICT,
    device_uuid TEXT NOT NULL REFERENCES devices(device_uuid) ON DELETE RESTRICT,
    position TEXT NOT NULL CHECK (position IN ('CT', 'CW')),
    active_from TEXT NOT NULL,
    active_to TEXT,
    CHECK (active_to IS NULL OR active_to > active_from)
)
```

索引

```sql
-- sqlite_autoindex_rail_infra_train_mr_1 UNIQUE (assignment_id)
CREATE UNIQUE INDEX uq_rail_infra_active_mr
    ON rail_infra_train_mr(device_uuid) WHERE active_to IS NULL
CREATE UNIQUE INDEX uq_rail_infra_active_train_position
    ON rail_infra_train_mr(train_uid, position) WHERE active_to IS NULL
```

写入：`src/netconsole/repositories/rail_infrastructure_repository.py:1673 end_train_mr_assignment`、`src/netconsole/repositories/rail_relationship_repository.py:1027 _end`、`src/netconsole/repositories/rail_relationship_repository.py:728 _change`

读取：`src/netconsole/repositories/device_repository.py:918 _relationship_snapshot`、`src/netconsole/repositories/rail_infrastructure_repository.py:111 read`、`src/netconsole/repositories/rail_infrastructure_repository.py:1510 _validate_organization_move`、`src/netconsole/repositories/rail_infrastructure_repository.py:1683 mr_assignments`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`、`src/netconsole/repositories/rail_infrastructure_repository.py:484 _organization_assets`、`src/netconsole/repositories/rail_relationship_repository.py:167 list_current`、`src/netconsole/repositories/rail_relationship_repository.py:728 _change`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## schema_metadata

局点覆盖 全部九站。

```sql
CREATE TABLE schema_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_schema_metadata_1 UNIQUE (key)
```

写入：`src/netconsole/core/database.py:2618 initialize`、`src/netconsole/core/database.py:384 _trackside_ap_revision_schema`、`src/netconsole/core/database.py:4378 _backfill_ap_optical_treatment_serial_numbers`、`src/netconsole/core/database.py:5352 _write_schema_version`、`src/netconsole/repositories/history_store.py:428 ensure_outbox`、`src/netconsole/repositories/rail_infrastructure_repository.py:416 initialize_organization`

读取：`src/netconsole/core/database.py:2618 initialize`、`src/netconsole/core/database.py:2918 _schema_scripts_for_existing_database`、`src/netconsole/core/database.py:4578 _device_engineering_retired`、`src/netconsole/core/database.py:5367 _schema_version`、`src/netconsole/core/runtime_environment.py:356 _validate_existing_development_sites`、`src/netconsole/core/storage/optical_read_cache.py:17 committed_optical_rows`、`src/netconsole/repositories/device_repository.py:823 _base_revision`、`src/netconsole/repositories/rail_infrastructure_repository.py:249 _organization_initialized`、`src/netconsole/repositories/rail_infrastructure_repository.py:400 _require_current_schema`、`src/netconsole/repositories/rail_infrastructure_repository.py:410 _base_revision`、`src/netconsole/repositories/rail_relationship_repository.py:78 _revision`、`src/netconsole/repositories/rail_relationship_repository.py:98 _require_schema`、`src/netconsole/repositories/rail_transit_base_data_repository.py:143 _sqlite_database_hash`、`src/netconsole/repositories/rail_transit_base_data_repository.py:237 read_edit_snapshot`、`src/netconsole/repositories/rail_transit_base_data_repository.py:906 _sync_organization_station_identity`、`src/netconsole/services/ap_identity/runtime_context.py:174 _source_token`、`src/netconsole/services/device_management_web_service.py:4533 database_error_context`、`src/netconsole/services/rail_transit/trackside_ap_business_snapshot.py:277 _metadata_value`、`src/netconsole/services/site_storage.py:4221 _inspect_migrated_database`、`src/netconsole/services/site_sync.py:2023 _database_schema_version`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## station_online_summary_current

局点覆盖 全部九站。

```sql
CREATE TABLE station_online_summary_current (
    site_name TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    changed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_station_online_summary_current_1 UNIQUE (site_name)
```

写入：`src/netconsole/core/storage/current_history_retention.py:345 upsert_station_online_summary`

读取：`src/netconsole/core/storage/current_history_retention.py:345 upsert_station_online_summary`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## station_online_summary_recent

局点覆盖 全部九站。

```sql
CREATE TABLE station_online_summary_recent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_name TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    state_fingerprint TEXT NOT NULL DEFAULT '',
    previous_state_json TEXT NOT NULL DEFAULT '{}',
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL DEFAULT 'change',
    created_at TEXT NOT NULL
)
```

索引

```sql
CREATE INDEX idx_station_online_summary_recent_key_time
    ON station_online_summary_recent(site_name, changed_at DESC, id DESC)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/core/storage/current_history_retention.py:402 list_station_online_summary_recent`、`src/netconsole/core/storage/current_history_retention.py:419 count_station_online_summary_recent`

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## station_online_summary_retention_meta

局点覆盖 全部九站。

```sql
CREATE TABLE station_online_summary_retention_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

索引

```sql
-- sqlite_autoindex_station_online_summary_retention_meta_1 UNIQUE (key)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：未定位函数内直接 SQL；动态入口未确认。

删除及保留策略入口：未定位函数内直接 SQL；动态入口未确认。

## trackside_ap_view_cache

局点覆盖 全部九站。

```sql
CREATE TABLE trackside_ap_view_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_uuid TEXT NOT NULL UNIQUE,
    site_id TEXT,
    station TEXT,
    switch_uuid TEXT,
    switch_name TEXT,
    switch_sysname TEXT,
    interface_name TEXT,
    port_type TEXT,
    port_description TEXT,
    pvid TEXT,
    vlan_list TEXT,
    switch_rx_power TEXT,
    switch_alarm_status TEXT,
    ap_uuid TEXT,
    ap_name TEXT,
    ap_mac TEXT,
    ap_rx_power TEXT,
    ap_alarm_status TEXT,
    ap_state TEXT,
    last_collected_at TEXT,
    updated_at TEXT NOT NULL
)
```

索引

```sql
CREATE UNIQUE INDEX idx_trackside_ap_view_cache_interface
    ON trackside_ap_view_cache(site_id, switch_uuid, interface_name)
-- sqlite_autoindex_trackside_ap_view_cache_1 UNIQUE (cache_uuid)
```

写入：未定位函数内直接 SQL；动态入口未确认。

读取：`src/netconsole/repositories/ap_identity_repository.py:149 has_source_rows`

删除及保留策略入口：`src/netconsole/repositories/device_repository.py:1084 _remove_current_device_state`
