# E15 · Ground 归档摘要与路径判定去重

**净减 45 行手写生产代码。** 去掉真实调用的重复实现，不去掉任何协议分支、兼容入口、完整性检查或回退。

## 实际替换路径

- 7 个逐字节相同的文件 SHA-256 循环共用 `ground_unattended.byte_digest.file_sha256`：归档 reader、writer、raw lifecycle、Fleet/Heartbeat、Quick Ping、Syslog raw、启动配置证据。归档读写的 2 份 ZIP 解码成员 SHA-256 循环共用同模块 `zip_member_sha256`。仍是同一调用点、按原方式打开/关闭一次、只读、1 MiB 块至 EOF，ZIP 成员按解压后原字节做摘要，不以 CRC 或文件压缩值替代。调用点仍各自负责授权和可信路径检查、持久化与互斥、锁持有、源/目标复验，以及区分整文件、manifest、成员和 GZIP 摘要。已有 SHA 与 CRC 检查不降级，也没有将只看大小的轻量归档历史读取误改为整包散列；局部测试钩子 `archive_reader._sha256` 名称留用。
- 归档 reader、writer、raw query、raw lifecycle 的四个 junction 判定逐 AST 相同，且入口传原 `Path`，合为一处 fail-closed 谓词：缺少可调用接口保持 False，调用中 OSError 保持 True。各调用点仍做原来的目录边界、软链接、解析路径、白名单等验证；谓词不重开路径、不取得能力、不改同 FD 读取。Syslog 的 junction 实现会向上传播异常，目前明确不合；Online MR、MESH、E07 封包、D22c 的压缩验证与写入锁也未改。
- 实际服务 `GET /archives/{id}/detail`、`POST /archives/{id}/verify`、`GET /artifacts/{id}/download` 和既有归档写入、事件/采样源读链复用上述原语。Vue 请求和状态渲染未改。

## 验证

父提交 `d2fa8d1f4b0b62056cab2c3883d5deeb63dce151`。两棵源码工作树分别运行同一个合成 fixture。24 个真实 HTTP 结果逐项一致：普通/旧归档详情、强制验证、整包下载及 Range 下载、无登记 404，以及文件/大小/整包 SHA/manifest SHA/单成员 SHA 错误的实际 409。JSON 用完整字段和 HTTP 状态生成摘要；ZIP 响应对字节、字节数、原 `X-Content-SHA256`、文件名和 Content-Range 比较。不测通用 Server-Timing 等每请求动态非业务头。两边 6 个存在的独立归档文件 SHA 相同，每一边查询前后均未改变输入。

新测试原／现各 **14 通过**，其中独立检查 7 条调用引用的摘要、1 MiB read/right-scope close 异常、压缩成员解码字节、空文件、缺成员和旧 junction 错误差异。归档写入、保留策略、清理、轻量历史和 sealed 导出的相关 Python 回归 **60 通过，4 个旧 API 用例因 Linux/x86_64 的 iperf3 初始化而未运行到接口**。Vue API/历史回放/页面 **58 通过**；架构 **12/12**，Ruff PASS。没有真实归档、现场设备、Windows 或正式库验收。此项不报告 I/O 或时延提升。

## 同口径生产行数

| 提交树 | 手写生产物理行 | 与原产品差值 |
|---|---:|---:|
| 原产品 `997037d2` | 475,710 | 0 |
| E15 父提交 `d2fa8d1f` | 490,641 | +14,931 |
| E15 | 490,596 | +14,886 |

使用 `python scripts/quality/measure_v2_product_lines.py 997037d2 <commit>`；测试和报告不计入。此次只是实质净减重复，并不表示达到减半目标。

复现：在原和现源码根各放同一 `tests/test_v2e_ground_archive_byte_primitives.py`（基线只复制测试文件），运行 `PYTHONPATH="$PWD/src" python -m pytest -q -s tests/test_v2e_ground_archive_byte_primitives.py`，比对输出的 `E15`；同名 JSON 归档本次证据。
