# Phase 5.7 历史 Electron 关停调查

## 历史故障身份

Phase 5.5 记录的 Electron Main build identity 为 `c0e4dde5aeea6970237953d56b5cfe7a95281732`，早于固定验收提交 `2fa73e2add049c36364f47469e0ae5c366e434fe`。日志显示 Electron 收到 Backend shutdown acknowledgement 后等待约 30 秒，未收到 shutdown complete，之后 Backend 被终止。Electron 总退出约 30.03 秒。

Renderer build identity、Backend 独立 commit、历史 `.asar`/安装包 SHA-256 和运行参数没有在可用 Phase 5.5 报告与日志中形成完整清单。原始 `.asar`、安装包、Portable 制品和 Main bundle 哈希清单未找到，历史 bundle **NOT REPRODUCIBLE**。

## 新旧源码差异

审查 `c0e4dde5` 到 `2fa73e2a` 的源码提交差异，变更涉及 SFTP 资源释放、相关测试和文档，没有 Electron Main 或 Backend shutdown 链路代码变化。故旧 bundle 身份过期是已经确认的验收配置问题，但不足以解释故障，不能认定为唯一根因。

## 结论

- 已确认：历史运行使用较早的 Electron Main bundle；Backend ACK 后清退阶段达到 30 秒期限。
- 高可信推断：日志只能把阻塞范围定位到 Backend 收到 ACK 后的清退过程。
- 未确认：阻塞的具体组件、历史 Renderer/Backend 构建身份、环境参数及旧制品上的故障行为。
- 新代码修复：Phase 5.6 保留 Backend 所有权并将 shutdown failure 暴露给用户，提供重试；增加 Uvicorn、ASGI task、FastAPI lifespan 和 Electron component trace。
- 当前代码观察：Phase 5.6 固定源码 Electron 的 60 分钟隔离 Ground 混合测试退出约 4.81 秒，Backend/Electron 均正常完成。该结果不能替代 Phase 5.7 当前提交的回归。
- 本轮当前链路回归：`NOT RUN`。

历史阻塞组件仍为 `NOT VERIFIED`。原始历史制品缺失后，停止尝试构造近似制品冒充历史复测。
