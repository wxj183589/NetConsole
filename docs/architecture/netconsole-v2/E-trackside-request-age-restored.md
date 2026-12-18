# V2-E：轨旁 AP 请求年龄候选（恢复验证）

本实现从 `6702ed01` 恢复，以下是本次独立复验，不沿用不可读取的旧提交或旧测速。没有恢复、读取或下载两条现场数据源。

现有轨旁在线统计 GET 返回时，可按已选定的 `fit_ap_collected_at` 与受信任的当前时钟计算年龄。仅通过应用工厂私有的 `trackside_online_age_clock` 显式注入才有效；强制 TEST、独立 canonical 测试根、禁旧采集和禁生产写。默认关闭，不新增网络能力或客户参数。仅对响应 DTO 副本修改年龄，保证底层缓存、采集时间、业务修订、生成时间、快照分类和告警不变。空或无效时间继续返回 null，未来时间保持 0；原无时区解析规则不变。相对来源时序分类不等于绝对新鲜度。未移除任一层缓存、单飞或更改导出。

## 复现

```sh
PYTHONPATH=src:. python -m pytest -q tests/test_v2e_trackside_request_age_restore.py
for arm in control candidate; do
  NETCONSOLE_E_RESTORED_PROBE=$arm PYTHONPATH=src:. python -m pytest -q -s \
    tests/test_v2e_trackside_request_age_restore.py -k actual_api_age
done
```

真实 FastAPI 路由、合成 SQLite、in-process HTTP TestClient/ASGI（非真实 TCP、浏览器、Windows 或现场验收）。两臂以同一配方建立 2 个合成站点、站点 A 的 10 个已发布工程与 120 条 FIT-AP 资源；每臂自动释放临时副本。HTTP 200 时将受信任请求时钟推进一小时，保留同一源观测和修订：默认外层/内层仍 60 秒，候选两条路径均 3,660 秒。FIT-AP 精确来源时间和资源行 SHA-256 及正文业务字段均不变。实际 A→B→A、另一站未来时间与空资源分型通过。清除第一层只用于测试时验证第二层，不是修复操作。

[本次 A/B 数据](../../testing/v2e-trackside-request-age-restored-ab.json)记录 SQL/快照指标及 wall/CPU；样本小，仅用于同输入回归，不宣称提速或生产安全切换。原代码中两个完成态缓存与 in-flight 任务协调保持原样。部署、整体验收和真正退役缓存均未批准或完成。
