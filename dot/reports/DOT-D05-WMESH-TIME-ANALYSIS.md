# D05｜WMESH 三时钟与跨来源完整性

**本轮 20261231-165032；复用首轮20261231-162451资产清单、已提取隔离库及少量目标副本，无全盘复扫。**

## 1. 设备时间－接收时间（秒）
| 来源 | 行 | 最小 | P05 | P50 | P95 | 最大 | >30秒 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| E09-directory | 1290 | -23.903 | -2.944 | -0.626 | -0.064 | 0.052 | 0 |
| E09-archive | 8684 | -587.094 | -8.074 | -0.095 | 3.619 | 3.844 | 0 |
| E10-directory | 1009 | -783.69 | -307.767 | 41.395 | 41.953 | 42.115 | 827 |
| E10-archive | 1009 | -783.69 | -307.767 | 41.395 | 41.953 | 42.115 | 827 |

| 来源 | ≤-30 | (-30,0) | 0 | (0,1] | (1,30] | (30,60] | (60,300] | >300 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E09-directory | 0 | 1278 | 0 | 12 | 0 | 0 | 0 | 0 |
| E09-archive | 350 | 4296 | 1 | 234 | 3803 | 0 | 0 | 0 |
| E10-directory | 131 | 12 | 0 | 0 | 39 | 827 | 0 | 0 |
| E10-archive | 131 | 12 | 0 | 0 | 39 | 827 | 0 | 0 |

杭10两个来源1009条同一批，核验字段逐条一致，866条正差、827条>30秒，131条≤-30秒。P50=41.395秒，P05=-307.767秒，范围-783.690～42.115秒。杭9包4,037正差，最大3.844秒，350条≤-30秒。单侧正差不是全部异常口径。

## 2. 三时钟及时间格式
| 来源 | DEVICE_TIME | RECEIVE_TIME | 带偏移可比行 |
| --- | --- | --- | --- |
| E09-directory | 1255 | 35 | 1290 |
| E09-archive | 8159 | 525 | 8684 |
| E10-directory | 4 | 1005 | 1009 |
| E10-archive | 4 | 1005 | 1009 |

两包结构化device_time、receive_time、event_time均显式+08:00。原始JSON device_time为空，syslog文本头均为英文月份+日期+时间、无年份和显式偏移，9693条原文头与结构化设备墙钟一致到秒；V1补出的年份/时区不是硬件确认。event_time是V1选择的业务时钟，杭10 1005条RECEIVE_TIME，4条DEVICE_TIME；杭9包525/8159。绝对差>30秒杭9包350、杭10包958，全部择接收时间，阈值内亦有接收时间选择，不推断唯一规则。clock_offset_ms与receive_delay_ms在两包9693条逐条相等，均等于receive-time减device-time（毫秒，残差0）；不能当校准后的单程时延。

| 现场包 | 引用文件 | SHA匹配 | 行数匹配 | NDJSON事件定位 | 接收时间一致 | 原文墙钟一致 |
| --- | --- | --- | --- | --- | --- | --- |
| E09-archive | 23 | 23 | 23 | 8684 | 8684 | 8684 |
| E10-archive | 5 | 5 | 5 | 1009 | 1009 | 1009 |

杭9 23个逻辑文件归档在两个ZIP中，按外层精确上下文路径和内层manifest SHA-256唯一映射原始NDJSON；杭10三直接NDJSON、两gzip。初步把ZIP视作普通文本的未匹配已纠正。最终28/28原始字节SHA及行数匹配，9693条原始行定位成功，接收时间逐条相同。未输出Raw原文。

## 3. 跨来源关联与统计粒度
| 局点 | 表/粒度 | 目录 | 现场包 | 同ID选定字段相同 | 同ID差异 | 仅目录 | 仅包 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 09 | wmesh_id_payload | 1290 | 8684 | 1290 | 0 | 0 | 7394 |
| 09 | vehicle_mr_online_sessions | 32 | 1514 | 32 | 0 | 0 | 1482 |
| 09 | vehicle_mr_online_snapshots | 25 | 1350 | 25 | 0 | 0 | 1325 |
| 09 | vehicle_mr_online_links | 751 | 32242 | 751 | 0 | 0 | 31491 |
| 09 | ground_unattended_events | 34991 | 2393527 | 34872 | 119 | 0 | 2358536 |
| 10 | wmesh_id_payload | 1009 | 1009 | 1009 | 0 | 0 | 0 |
| 10 | vehicle_mr_online_sessions | 263 | 263 | 263 | 0 | 0 | 0 |
| 10 | vehicle_mr_online_snapshots | 263 | 263 | 263 | 0 | 0 | 0 |
| 10 | vehicle_mr_online_links | 109501 | 109501 | 109501 | 0 | 0 | 0 |
| 10 | ground_unattended_events | 20267 | 21861 | 19070 | 1197 | 0 | 1594 |

杭9目录在线会话/快照/链路/WMESH均为包的ID及选定字段子集；通用无人值守34,991行均匹配ID，119条选定字段不同。杭10在线三表/WMESH逐项一致，通用无人值守1,197公共ID字段不同、1,594仅包内。不宣称所有字段相等，不能仅按ID/数量删除记录。在线会话、快照、链路观测、WMESH事件和通用无人值守事件为不同粒度，不能相加或互用分母。

## 4. 代表记录
| 来源 | 匿名记录SHA-256 | 差值秒 | 历史选择 | Raw SHA-256 / 行号 |
| --- | --- | --- | --- | --- |
| E09-archive | fa7f2f74a81d91bb5e5233a324be531c249775c2ba93fe0bb8d2c4f5ba0df942 | 3.844 | DEVICE_TIME | 66351754f0ab71f681b0e5204bdbf3ff42ad162c0c9991cf333b1a75bf499348 / 11358 |
| E09-archive | efa7171fcd40cd80765dc39b676b7a6b6ba14cff7d637dcb2b3e572eea8a0098 | 3.844 | DEVICE_TIME | a9ac5e54831b15cc30ff7c5995f1ad0d92d01fbf2a04fc536df7e249c0148383 / 80 |
| E09-archive | ac64cb5ef50181439d3d5030a422f563ad9cc0e9e65fd125bde6381ff60c7201 | -587.094 | RECEIVE_TIME | f2460e7690f18c457c76761333ce9699293ce7d763b1a19061206f4ef9dc84ff / 1 |
| E09-archive | 8c20b55f4006701ab42495ad7d0a1bf1ede47dc8d42700971873a6b85fd9fdbc | -582.237 | RECEIVE_TIME | b9703db84fb630501b37822df26db8021cbc160750185eced3117c7773f04656 / 345 |
| E10-archive | 606335a004e2fc9a5b3a2c5684a8779f72d2729e03cea0dd7dece4ffdb4c4d7d | 42.115 | RECEIVE_TIME | 091f5ccb68647c8b1b6d8f71996c15d21df19c22e23e2d2e7e512ea7c4556ee7 / 266 |
| E10-archive | 6cb4b43e5f753125d9a9d84cd3dc73596baa9acb36b63a6975b09be31d2ecc92 | 42.087 | RECEIVE_TIME | 091f5ccb68647c8b1b6d8f71996c15d21df19c22e23e2d2e7e512ea7c4556ee7 / 207 |
| E10-archive | 7f3ce92a396909384e7902033def60fd3ae74bf6e6ddf532075fce9dbcfeeaa5 | -783.69 | RECEIVE_TIME | 091f5ccb68647c8b1b6d8f71996c15d21df19c22e23e2d2e7e512ea7c4556ee7 / 3 |
| E10-archive | 34a78a810579d0963804da3f48078b8dc45e2b255151ea3e518c29e66ee2f369 | -783.69 | RECEIVE_TIME | 091f5ccb68647c8b1b6d8f71996c15d21df19c22e23e2d2e7e512ea7c4556ee7 / 4 |

## 5. V2复验目标
真实Raw字节回放无年头、显式偏移、正负差、时钟选择/符号、跨日、查询与导出一致；不凭设备晚于接收判断错误。目前仅V1证据，未复现V2缺陷。

## 可复核证据（本机VLAB，禁止上传原始资产）
- DOT-SECOND-ROUND-EVIDENCE-CORRECTED-20261231-165032.json SHA-256 3fb6f74d1cece38f0b6be63e3289778996933313ec207ed16ea090e2f6dfadf0
- DOT-SECOND-ROUND-RAW-RESOLVED-20261231-165032.json SHA-256 c14c4a56bb69d104207e10f17ca34451bf73a9223cec9360c26705d7ab6616e6
- DOT-SECOND-ROUND-RAW-IP-VERIFY-20261231-165032.json SHA-256 07bc03964339ce94123fa038a4cc8cdf56cc801c907ded56a3eaf159f91fc338
- DOT-SECOND-ROUND-TIME-HEADER-20261231-165032.json SHA-256 e7e962da60358504bf68b242523dfd7ad6c2aa2a82c1ccd4fed5e04cf3215c64
- DOT-SECOND-ROUND-CLOCK-SIGN-20261231-165032.json SHA-256 7ad9e8a7288f53b16407337d3e9efa3b7e9dcfc602845dc881444695e5119ad4

所有源保持只读；仅聚合、字段结构、匿名记录哈希。尚未执行V2重放/四库验收。
