# D07｜MR/MESH 关系与字段字典

**本轮 20261231-165032；复用首轮20261231-162451资产清单、已提取隔离库及少量目标副本，无全盘复扫。**

## 1. 实际关系图（逻辑关系，非所有物理FK声明）
```mermaid
flowchart LR
  P[MR profile] -->|mr_id| C[Offline catalog]
  C -->|source_file_id| F[Source fingerprint / source_files]
  F -->|source_file_id| S[Offline samples]
  S -->|sample_id| L[Offline mesh_links]
  L -->|session_id| LS[Link session]
  L -->|link_id| AP[Active points]
  F -->|optional source_file_id| SW[Switch events]
  OS[Online sessions] -->|session_id| O[Online snapshots]
  O -->|snapshot_id| OL[Online links]
  OS -->|session_id| PE[Train pass events]
  OL -.->|historical identity / Radio absent| ID[AP identity projection]
  G[Ground run] -->|run_id| W[WMESH events]
  W -->|raw_file_id| RF[Raw catalog]
  RF -->|SHA256 + manifest| RAW[NDJSON or ZIP/GZIP]
  W -->|raw_line_number| RAW
  ID -.->|event-time evidence required| W
```

## 2. 在线会话链
| 来源 | 在线会话 | 无快照会话 | 链路行 | 链路无快照 | 会话错配 | 快照link_count不一致 | unresolved | 身份键缺 | train缺 | radio缺 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E09-directory | 32 | 7 | 751 | 0 | 0 | 0 | 751 | 751 | 748 | 751 |
| E09-archive | 1514 | 164 | 32242 | 0 | 0 | 0 | 32242 | 32242 | 30343 | 32242 |
| E10-directory | 263 | 0 | 109501 | 0 | 0 | 0 | 109501 | 109501 | 104238 | 109501 |
| E10-archive | 263 | 0 | 109501 | 0 | 0 | 0 | 109501 | 109501 | 104238 | 109501 |

杭9目录7、现场包164个无快照会话均标记失败；25/1350已完成有快照，杭10 263已完成。链接、快照、会话、过车事件引用无非空孤儿，快照link_count与实际子链路行数一致。

两现场包共141,743在线链路全部identity_status=unresolved，identity_entity_id、matched_radio_id、matched_section全部缺失；matched_station为非空字符但不证实事件时点AP位置。train_id缺30,343/104,238条。不能用当前AP投影填过去或把未知当掉线。实际历史位置与Radio关联需进一步核证。

## 3. 离线文件粒度、诊断与来源
| 源 | 解析DB | source_files | samples | mesh_links | mesh_sessions | switch_events | issues | INFO | WARNING |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E09-archive | 5 | 5 | 29910 | 82282 | 1409 | 872 | 119218 | 119218 | 0 |
| E10-archive | 19 | 18 | 396318 | 1084055 | 14796 | 13010 | 22431 | 7802 | 14629 |

杭9 5索引complete/ready，杭10 18索引5 complete、13 partial，17 ready、1 unreadable，MR档案与源指纹关联无未匹配。杭10 19个每文件解析DB但source_files=18，额外库不计完整文件。按单文件解析库统计，避免与聚合mesh.sqlite重复加总。杭9 119,218 INFO、209,327 skipped；杭10 14,629 WARNING、0 ERROR。INFO/skipped不等于丢包或解析失败率；须按诊断语义和行证据核证。

| 源 | 关联 | 子行 | 空键 | 非空未匹配 |
| --- | --- | --- | --- | --- |
| E09-archive | samples.source_file_id -> source_files.id | 29910 | 0 | 0 |
| E09-archive | mesh_links.sample_id -> samples.id | 82282 | 0 | 0 |
| E09-archive | mesh_links.source_file_id -> source_files.id | 82282 | 0 | 0 |
| E09-archive | mesh_links.session_id -> mesh_sessions.session_id | 82282 | 0 | 0 |
| E09-archive | active_points.link_id -> mesh_links.id | 29988 | 0 | 0 |
| E09-archive | parse_issues.source_file_id -> source_files.id | 119218 | 0 | 0 |
| E09-archive | switch_events.source_file_id -> source_files.id | 872 | 6 | 0 |
| E10-archive | samples.source_file_id -> source_files.id | 396318 | 0 | 0 |
| E10-archive | mesh_links.sample_id -> samples.id | 1084055 | 0 | 0 |
| E10-archive | mesh_links.source_file_id -> source_files.id | 1084055 | 0 | 0 |
| E10-archive | mesh_links.session_id -> mesh_sessions.session_id | 1084055 | 0 | 0 |
| E10-archive | active_points.link_id -> mesh_links.id | 396318 | 0 | 0 |
| E10-archive | parse_issues.source_file_id -> source_files.id | 22431 | 0 | 0 |
| E10-archive | switch_events.source_file_id -> source_files.id | 13010 | 70 | 0 |

离线mesh_links共1,166,337行，raw_line及raw_offset齐全，起止无反转，非空文件/样本/会话键均匹配。switch_events杭9 6条、杭10 70条源文件键空；跨文件派生事件需要说明证据来源，不直接删除，不宣称这些记录已具有直接Raw证明。未校验每个离线偏移与原始字节。

## 4. 无人值守 Raw链路实证
| 现场包 | 引用文件 | SHA匹配 | 行数匹配 | NDJSON事件定位 | 接收时间一致 | 原文墙钟一致 |
| --- | --- | --- | --- | --- | --- | --- |
| E09-archive | 23 | 23 | 23 | 8684 | 8684 | 8684 |
| E10-archive | 5 | 5 | 5 | 1009 | 1009 | 1009 |

两包全部28个逻辑文件、9693条WMESH原文指针已按真实字节和NDJSON行核验。RAW容器形式不同不等于丢原文。时间/关系证据不能替代V2实际owner→Raw→Facts→History调用链验收。

## 5. 字段字典
| 表 | 实核字段 | 语义/粒度及限制 |
| --- | --- | --- |
| mr_profiles | mr_id; linked_device_id; linked_device_uuid; earliest_sample_time; latest_sample_time | 历史MR档案 |
| mesh_session_index | session_id; mr_id; source_file_id; first_sample_time; last_sample_time; link_record_count; data_integrity; parsed_status | 按源文件的索引窗口与质量 |
| mesh_source_fingerprints | source_file_id; content_sha256; raw_sha256 | 源内容/原始字节校验 |
| source_files | id; raw_sha256; content_sha256; parser_version; encoding; lines_read; records_parsed; records_skipped; issue_count | 单文件源/解析计数 |
| samples | id; source_file_id; radio; sample_time; device_time; raw_line_start; raw_line_end; raw_offset_start; raw_offset_end | 单次采样及原始定位 |
| mesh_links | id; sample_id; source_file_id; session_id; radio; peer_mac_normalized; peer_radio_id; local_rssi_db; peer_rssi_db; local_tx_busy; peer_tx_busy; raw_line_start; raw_offset_start | 每样本多链路，Radio双向量 |
| mesh_sessions | session_id; first_sample_time; last_sample_time; sample_count; active_sample_count; standby_sample_count | 链路时段，非源文件数 |
| switch_events | id; event_time; radio; previous_sample_time; current_sample_time; source_file_id; raw_line_start; raw_line_end | 派生切换，来源可空 |
| parse_issues | id; source_file_id; line_number; severity; issue_type; field_name; raw_line_start; raw_line_end | 诊断，不等于失败样本 |
| vehicle_mr_online_sessions | session_id; ac_device_id; started_at; stopped_at; status; sample_interval_seconds | 轮询会话 |
| vehicle_mr_online_snapshots | id; session_id; sample_index; ac_time; local_time; link_count; parse_status; identity_revision | 单次采集快照 |
| vehicle_mr_online_links | id; session_id; snapshot_id; ac_time; peer_mac; local_mac; rssi; train_id; matched_station; identity_entity_id; identity_revision; identity_status; matched_radio_id | 链路关联，历史身份不得用当前投影 |
| vehicle_mr_train_pass_events | id; session_id; train_id; car_end; event_time; event_type; station; ap_name | 派生过车 |
| ground_unattended_raw_files | file_id; run_id; data_type; relative_path; record_count; sha256; compressed_path; gzip_path | Raw归档定位 |
| ground_unattended_wmesh_events | id; run_id; device_id; train_id; mr_role; event_type; device_time; receive_time; event_time; event_time_source; receive_delay_ms; clock_offset_ms; raw_file_id; raw_line_number; dedup_key; duplicate_count | 事件与时钟/Raw指针 |
| ground_unattended_events | id; run_id; ts; event_type; train_id; mr_id; dedup_key | 通用无人值守事件 |
| ap_identity_entities | entity_id; ac_ap_uuid; effective_ap_mac_key; effective_serial_number; effective_station; effective_point_code; effective_location; effective_direction | 历史身份投影/位置 |
| ap_identity_radio_evidence | ap_uuid; rid; bbssid; collected_at | Radio时点证据 |

完整字段、PK标志、NOT NULL和源DB SHA见本机corrected evidence JSON。只有脱敏说明可中转，不传原始数据。

## 可复核证据（本机VLAB，禁止上传原始资产）
- DOT-SECOND-ROUND-EVIDENCE-CORRECTED-20261231-165032.json SHA-256 3fb6f74d1cece38f0b6be63e3289778996933313ec207ed16ea090e2f6dfadf0
- DOT-SECOND-ROUND-RAW-RESOLVED-20261231-165032.json SHA-256 c14c4a56bb69d104207e10f17ca34451bf73a9223cec9360c26705d7ab6616e6
- DOT-SECOND-ROUND-RAW-IP-VERIFY-20261231-165032.json SHA-256 07bc03964339ce94123fa038a4cc8cdf56cc801c907ded56a3eaf159f91fc338
- DOT-SECOND-ROUND-TIME-HEADER-20261231-165032.json SHA-256 e7e962da60358504bf68b242523dfd7ad6c2aa2a82c1ccd4fed5e04cf3215c64
- DOT-SECOND-ROUND-CLOCK-SIGN-20261231-165032.json SHA-256 7ad9e8a7288f53b16407337d3e9efa3b7e9dcfc602845dc881444695e5119ad4

所有源保持只读；仅聚合、字段结构、匿名记录哈希。尚未执行V2重放/四库验收。
