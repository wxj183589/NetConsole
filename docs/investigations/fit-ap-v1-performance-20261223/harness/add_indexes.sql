CREATE INDEX IF NOT EXISTS ncbench_optical_current_uuid ON optical_current(ap_uuid);
CREATE INDEX IF NOT EXISTS ncbench_optical_current_identity ON optical_current(ap_identity);
CREATE INDEX IF NOT EXISTS ncbench_lldp_device ON device_lldp_neighbors(device_uuid);
CREATE INDEX IF NOT EXISTS ncbench_lldp_mac ON device_lldp_neighbors(lower(replace(replace(replace(neighbor_mac, ':', ''), '-', ''), '.', ''))) WHERE neighbor_present=1;
CREATE INDEX IF NOT EXISTS ncbench_optical_modules ON device_optical_modules(device_uuid, interface_name);
CREATE INDEX IF NOT EXISTS ncbench_entities_acap ON ap_identity_entities(ac_ap_uuid);
CREATE INDEX IF NOT EXISTS ncbench_devices_macnorm ON devices(lower(replace(replace(replace(replace(COALESCE(mac_address, ''), ':', ''), '-', ''), '.', ''), ' ', '')));
CREATE INDEX IF NOT EXISTS ncbench_device_interfaces_macnorm ON device_interfaces(lower(replace(replace(replace(replace(COALESCE(mac_address, ''), ':', ''), '-', ''), '.', ''), ' ', '')));
CREATE INDEX IF NOT EXISTS ncbench_device_facts_macnorm ON device_facts(lower(replace(replace(replace(replace(COALESCE(mac_address, ''), ':', ''), '-', ''), '.', ''), ' ', '')));
