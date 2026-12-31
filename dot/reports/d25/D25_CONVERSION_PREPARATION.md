# D25 real-data conversion preparation — PARTIAL / WAIT_SCHEMA_CANDIDATE

Baseline nc-v2: 09ed2b29bce626da5a249059bfe5f73dd9ff9c53.
D24 public evidence: 38fc2eccbba7df702fbe0ef779810274dd5a38af.
The tool reads the existing private D24 metadata manifest only. It does not reopen V1 DB, inspect Raw, copy V1 data, create a V2 Schema or write to formal V2. No business record has been converted.

## Actual batch and evidence

One reproducible batch (private local metadata, not published): D25-d842200812ea7f5db62bc310f85b21f96a9417edd46d2d900cb5db493dac9fba.
Manifest SHA-256: 749086b11b3ddc27fe5b61ed70f64242cc10ae864105797e96ccf315b37b2a25.
Batch SHA-256: 87d8bea2431a981d496ef51e8cbf6c4a6582f51aca026aef432c12fb0a30bef3.
23,458 opaque asset IDs preserved, deterministic re-run bytes match.

| Eligibility | Assets |
|---|---:|
| Schema-signature candidates |143|
| Unknown schema signature (safe-read, site-scoped) |11|
| SQLite WAL/SHM safe snapshot blocked |152|
| Unknown site or non-site source role |2|
| Sensitive/hash-excluded |3|
| Other non-SQLite, pending provenance |23,147|

Three sensitive-name files are excluded before use; two had earlier D24 read-only checks, not conversion candidates. Duplicate byte hashes are marked within site but never automatically merged: provenance and historical multiplicity must be verified. Source counts, bytes, and original timestamps are retained in D24, not reclassified as event counts here.

## Evidence-driven mapping preparation

The signatures below are subsets of actual D24 recorded column sets, not inferred from names or IPs. They identify 143 candidate files, not import-ready records. Three MR candidates also contain embedded ping signatures; those are not standalone Quick Ping assets.

| Source signature / count | Potential V2 business sink at pinned baseline | Required before transformation |
|---|---|---|
| Optical: device_name/device_ip/device_type/interface_name, rx_power/tx_power, collected_at/raw_log_path — 140 | v2_persistent_fit_ap_optical.py; v2_persistent_trackside_ap.py; fit_ap_optical_batch_origins | distinguish AP-side vs switch-side optics; approved site, typed subject/observation and port relation; Raw reference validated; units and observed vs received time; no guessed identity |
| MR link: session_id, collector_time/device_time, radio, peer_mac, link_state, identity_entity_id — 3 | v2_persistent_mr_mesh_link.py; v2_online_mr_sessions.py | preserve actual received/device time and peer/local; raw file/line provenance; matched/ambiguous/unresolved; event-time AP/Radio identity; typed Task/Session/Generation; no current-name or IP reconstruction |
| MR embedded probe: session_id, collector_time/local_time/device_aligned_time, target_ip, seq, success, latency_ms — 3 (overlap) | v2_integer_foundation.py quick_ping_facts is a comparison contract, not a target assignment | historical embedded MR probes are not native standalone Quick Ping; require scope, sequence/outcome/role, source identity, raw receipt, launch and run evidence; no fabricated missing probes or NULL latency substitution |
| Device/AC/FIT-AP/Radio/WLAN, Syslog, Heartbeat, LLDP, remaining historical data | new independent Static and typed four-store contracts; existing domain owners only after exact candidate review | field-level source evidence, site mapping, receipt and stable snapshot. No automatic import from file names, table shape alone, UUID or duplicate address. |

Source code references (paths in pinned baseline src/netconsole/repositories):
- v2_integer_foundation.py quick_ping_facts DDL requires positive site/task/source/generation/device/address integers, role, received_at, receipt/run SHA-256 and launch ID, explicit reply/no-reply and RTT checks. Its History ordering keeps original offset.
- v2_persistent_trackside_ap.py separates switch_rx_power and ap_rx_power/optical status in the projection.
- v2_persistent_fit_ap_optical.py, v2_fit_ap_optical_batch_origins.py, v2_persistent_mr_mesh_link.py and v2_online_mr_sessions.py are owner/reference candidates; actual mapping must use the final approved Schema/Repository and do not revive current mixed devices.kind='fit_ap'.
- Existing scripts/storage/inventory_v1_v2_history.py and build_v1_v2_history_import_plan.py are read-only planning references, pinned to schema version 3. They cannot serve as a final split-Schema importer. Do not run a second full inventory.

## Validation / handoff

8 assertions PASS on the actual metadata and refusal cases: reproducible byte identity, total & counts, no write authority/zero rows, sensitive excluded, no candidate for blocked rows, manifest hash mismatch rejected, duplicate asset ID rejected, no row paths/raw/identity fields in output. New batch output exclusive-create. No production state or database changes. D25_METADATA_PREPARATION_V1 is metadata evidence only, not import authorisation.

D26 gate: obtain exact official candidate SHA with devices/fit_ap_devices separate keys, AC parent, typed target/site reference, actual four-store initialization and importer contract. Before any isolated business import, provide approved stable raw/snapshot provenance and source-to-target field mapping, safe explicit identity binding, expected counts & exact receipt hashes; unknowns quarantined. Test duplicate batch ingestion, rollback/partial failure, orphan rejection and close/reopen on isolated DB. No G2, no V1 migration to production. D23 ready tooling should be reused. D25 status PARTIAL; metadata preparation complete, actual row conversion and product import BLOCKED pending Schema and approved semantics.
