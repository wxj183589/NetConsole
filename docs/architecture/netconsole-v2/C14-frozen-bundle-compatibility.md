# C14：V2 Raw 封段与冻结 8.6 Bundle 的兼容性

**结论**：V2 检查点 `d23c1db6` 能完成 TEST Raw 封段，但不能用 8.6 profile 导出该证据。固定 ZIP 结构检查可复用思路，不能当成 profile 读取成功。不得宣称现有 8.6 导入器能读取 V2 封段，也不能靠伪造站点或将进程输出标成 ICMP 获得通过。

## 冻结契约：`b8ae8de960804b4803470a5e04c9ada31eda036c`

| 8.6 调用边界 | 何时真正通过 | 不能用于 V2 的原因 |
|---|---|---|
| `collection_bundle.export_synthetic_ground_ping` → `verify_raw_run` → `_write_temporary` → `verify_bundle/read_verified_bundle_records` | 原 `CollectionRawSink` 有停止记录、固定站点、v1 Manifest、逐条规范记录、字节与摘要一致 | `collection_bundle_codec` 只读合成站点、`ground_ping/icmp`、固定合成设备、预留测试地址、受限 fping 数据行/指定 GAP；没有 V2 `source_id`、范围封段和进程诊断类型。 |
| `collection_heartbeat_bundle.export_synthetic_heartbeat` → `read_heartbeat_capture` → `_write_archive` → `verify_heartbeat_bundle` | 固定合成站点、类型及 provenance，按定义核对 stdout 帧、GAP、时钟及收据 | 不接受 V2 驻留分片 Source/roster 或一般 fping 混合输出的身份、解析前诊断与多格式回执；不是开放输出字节容器。 |
| `collection_legacy_bundle.verify_legacy_bundle` → `parse_legacy_line` | 显式类型 `quick_ping/syslog`、原归档结构化行及已声明站点 | 历史结构化记录不是进程输出字节或 CLI 响应；不能把封段回执重新包装成历史记录。 |
| `collection_multi_bundle_verify.verify_bundle` | 调用者选择固定可信 profile 并提供 whole-ZIP SHA；同句柄进入严格 profile 验证 | 注册表只接受列出的 AC/FIT-AP profiles，不让归档自选处理器。不会因命名 8.6 Raw 或提供自算摘要而接受其他类型。 |
| `collection_bundle._inspect_eocd/_inspect_members` | 两个固定名称及顺序、尺寸上界、ZIP_STORED、无额外数据、非 ZIP64、中央和本地头一致 | 可复用防护原则，但私有函数绑定字面成员名和旧上界，没有写入接口、V2 语义、封段清单或来源校验。不能只摘取结构检查就宣称复用旧 writer/verifier。 |

## 可复现的合成验证

在 V2 checkout 执行下列命令；`FROZEN` 指向干净的 8.6 冻结 checkout，使用已安装依赖的 Python。脚本只在 8.6 已存在的 canonical `test-data/NetConsole` 下创建并自动清理私有临时夹具；不联网、不调用采集工具、不读取现场或数据库。

```sh
test "$(git -C "$FROZEN" rev-parse HEAD)" = b8ae8de960804b4803470a5e04c9ada31eda036c
test -z "$(git -C "$FROZEN" status --porcelain)"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$FROZEN/src" python scripts/dev/check_v2_frozen_bundle_profiles.py
```

一次真实执行：8.6 ZIP 结构检查接受格式正确的诊断夹具；公开 Ground Ping 与 Heartbeat verifier、公开 typed registry、合法旧 envelope 下的 V2 行、旧 Ground Ping 行编码、两种 legacy 源行验证均拒绝。固定合成回归 `tests/test_collection_bundle.py tests/test_collection_bundle_codec.py` 在原 8.6 checkout **85 passed**。脚本中临时 ZIP 是故意不兼容的测试夹具，不是产品导出物。

## V2 正确落点

独立 V2 profile 可借用上述封装防护原则，但必须明示版本与 8.6 不兼容；需要精确封段身份、按序原始字节和 V2 回执、同句柄读取校验、体积预算、原子 NO-OVERWRITE、隔离 TEST 目录和独立接收方预期 SHA。封段本身仍表示本机原始证据的关闭与可验证，不证明跨机传输或导入成功。不从归档本身取得信任，不利用摘要或重新打包改变原收据类型。
