# Phase 5.6 设备任务故障矩阵

状态：**PARTIAL / NOT VERIFIED**。

| 场景 | 状态 | 证据 |
| --- | --- | --- |
| 本机受管 HTTPS TLS 1.3、SAN、fingerprint | PASS | `test-data/NetConsole/phase55-local-https-get-head-final/https-result.json` |
| 合成文件 GET/HEAD、长度与响应体 | PASS | 同上 |
| HTTPS 服务 UI stop 与监听释放 | PASS | 专项代理记录；未修改系统证书信任存储 |
| HTTPS 验收 harness 收尾 | FAIL | bytes 不能 JSON 序列化；独立 TLS 结果已落盘 |
| SSH TCP/握手/密钥协商/认证/命令超时/取消/备用地址 | NOT RUN | 本轮未连接真实设备，未收到可确认的隔离 SSH 故障夹具结果 |
| Telnet 登录提示/密码错误/断开/取消 | NOT RUN | 未验证 |
| COM 端口异常/拔出/波特率/读取超时/取消 | NOT RUN | 未验证 |
| 重试仅失败设备与成功设备不重复执行 | NOT VERIFIED | Phase 5.5 历史证据不能替代本轮矩阵 |

HTTPS 文件服务不是设备管理任务，也不覆盖 SSH/Telnet/COM 生命周期。不能据此提升完整设备矩阵状态。
