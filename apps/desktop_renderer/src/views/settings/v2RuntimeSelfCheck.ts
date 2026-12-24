import { getIntegerRuntimeReady, integerQuickPingIdText, validStoppedCopyVerification } from '../../api/v2IntegerCatalog'
import { getIntegerUnattendedStatus, UNATTENDED_OWNERS, type IntegerUnattendedScope } from '../../api/v2IntegerUnattended'
import { getPlatformAdapter } from '../../platform/runtime'
import type { RuntimeSelfCheckItem, RuntimeSelfCheckSnapshot } from '../../types/systemSettings'

const mib = (bytes: number | null | undefined): string => typeof bytes === 'number' && Number.isFinite(bytes) && bytes >= 0
  ? `${(bytes / 1048576).toFixed(1)} MiB` : '未取得'
const count = (value: unknown): value is number => Number.isSafeInteger(value) && typeof value === 'number' && value >= 0
const check = (check_id: string, title: string, status: RuntimeSelfCheckItem['status'], message: string, suggestion = ''): RuntimeSelfCheckItem =>
  ({ check_id, title, status, message, suggestion })

/** Read only the existing scoped product owners. Not a database/field/longevity acceptance run. */
export async function readV2RuntimeSelfCheck(scope: IntegerUnattendedScope, signal: AbortSignal): Promise<RuntimeSelfCheckSnapshot> {
  const [app, readiness] = await Promise.allSettled([
    getPlatformAdapter().getAppInfo(),
    getIntegerRuntimeReady(signal),
  ])
  if (signal.aborted) throw new DOMException('自检已取消','AbortError')
  const items: RuntimeSelfCheckItem[] = []
  const appInfo = app.status === 'fulfilled' ? app.value : undefined
  items.push(appInfo && typeof appInfo.version === 'string' && appInfo.version
    ? check('electron_bridge','Electron 安全桥','normal',`版本 ${appInfo.version} · ${appInfo.platform} · ${appInfo.isPackaged ? '随包运行' : '开发运行'}`)
    : check('electron_bridge','Electron 安全桥','error','未取得实际应用版本和运行环境。'))
  const ready = readiness.status === 'fulfilled' ? readiness.value : undefined
  const bound = ready?.model === 'netconsole-v2-integer' && ready.schema_version === 1 &&
    ready.profile === 'persistent-readonly' && ready.status === 'ready' &&
    integerQuickPingIdText(ready.site_id) === String(scope.siteId) && ready.launch_id === scope.launchId
  if (ready?.stopped_copy_readonly === true) {
    items.push(bound
      ? check('copy_site','独立整站副本运行绑定','normal','当前窗口与已经独立打开的只读副本绑定一致。')
      : check('copy_site','独立整站副本运行绑定','error','副本运行绑定不一致，无法核实本次打开。','请核对当前局点与后端状态。'))
    items.push(bound&&validStoppedCopyVerification(ready.copy_verification)
      ? check('copy_manifest','副本源清单核验','normal','已取得本次打开时的真实源清单核验证据。','详细文件摘要见局点与数据管理。')
      : check('copy_manifest','副本源清单核验','error','未取得当前副本有效源清单核验证据，不认定核验成功。','请检查独立源清单和副本打开结果。'))
    items.push(check('copy_live_owners','原电脑实时采集及资源压力','not_applicable',
      '独立只读副本没有采集或停止权限；不连接原采集电脑，不读取原机实时状态、调度预算或排空状态。'))
    items.push(check('database_integrity','四库与业务事实对账','warning',
      '打开时完成的副本清单文件核验不等于四库逻辑一致性、Raw/Facts 业务完整性或源电脑备份恢复验收。','本次自检不重新扫描或写入副本。'))
    const status=items.some(item=>item.status==='error')?'error':'warning'
    return {status,checked_at:new Date().toISOString(),packaged:appInfo?.isPackaged===true,unicode_sample:'',items}
  }
  // Live owner queries are meaningful only for an exactly bound normal
  // product. No attempt to contact a live owner on a mismatched runtime.
  const aggregate = bound ? await getIntegerUnattendedStatus(scope, signal).catch(()=>undefined) : undefined
  if (signal.aborted) throw new DOMException('自检已取消','AbortError')
  items.push(bound
    ? check('native_site','V2 局点运行绑定','normal','已确认当前正式整数后端与窗口局点绑定一致。','仅表示运行入口可读，不替代数据库完整性校验。')
    : check('native_site','V2 局点运行绑定','error','未取得当前正式整数后端的有效绑定。','请核对局点切换及后端状态。'))
  const budget = bound ? ready?.collection_finite_budget : undefined
  const budgetValid = budget && count(budget.dispatched_slots) && count(budget.pending_tickets)
    && count(budget.max_active_slots) && count(budget.max_admitted_tickets)
    && count(budget.reserved_raw_bytes) && count(budget.raw_budget_bytes)
    && (budget.parked_native_slots === undefined || count(budget.parked_native_slots))
    && typeof budget.admission_closed === 'boolean'
  items.push(budgetValid
    ? check('finite_budget','统一采集资源预算',budget.admission_closed || budget.parked_native_slots === undefined || budget.parked_native_slots > 0 ? 'warning' : 'normal',
      `已调度槽 ${budget.dispatched_slots}/${budget.max_active_slots}，排队 ${budget.pending_tickets}，未释放槽 ${budget.parked_native_slots ?? '未取得'}，Raw 预留 ${mib(budget.reserved_raw_bytes)}/${mib(budget.raw_budget_bytes)}；${budget.admission_closed ? '不接受新任务' : '接受新任务'}。`,
      '预算槽为调度快照，不等同真实正在执行或已经写入的任务。')
    : check('finite_budget','统一采集资源预算','warning','当前窗口未取得有效调度预算。'))
  const resource = bound ? ready?.collection_disk_resources : undefined
  const action = resource?.action
  const validAction = action === 'NORMAL' || action === 'DEFER_ANALYSIS' || action === 'HOLD_NEW_CAPTURE' || action === 'STOP_CAPTURE'
  if (resource && validAction) {
    const cpu = typeof resource.host_cpu_percent === 'number' && Number.isFinite(resource.host_cpu_percent) &&
      resource.host_cpu_percent >= 0 && resource.host_cpu_percent <= 100 ? `${resource.host_cpu_percent.toFixed(1)}%` : '未取得'
    const labels = { NORMAL:'正常预算', DEFER_ANALYSIS:'暂缓派生分析', HOLD_NEW_CAPTURE:'暂缓新采集', STOP_CAPTURE:'停止采集' }
    items.push(check('capture_resources','当前数据卷与采集压力', action === 'STOP_CAPTURE' ? 'error' :
      action !== 'NORMAL' || !count(resource.free_bytes) || !count(resource.minimum_remaining_bytes) || cpu === '未取得' || !count(resource.backend_rss_bytes) ? 'warning' : 'normal',
      `${labels[action]}。可用磁盘 ${mib(resource.free_bytes)}，规定保留 ${mib(resource.minimum_remaining_bytes)}，主机 CPU ${cpu}，当前后端 RSS ${mib(resource.backend_rss_bytes)}。`,
      '单时刻后端观测；不代表完整进程树、长期稳定性或实际设备性能。'))
  } else items.push(check('capture_resources','当前数据卷与采集压力','warning','未取得有效资源压力证据。'))
  const status = bound ? aggregate : undefined
  if (status) {
    const configured = UNATTENDED_OWNERS.filter(name => status.owners[name].configured)
    const unconfirmed = configured.filter(name => ['UNCONFIRMED','FINALIZATION_FAILED'].includes(status.owners[name].drain)
      || ['DRAIN_UNCONFIRMED','FAILED','UNKNOWN','UNAVAILABLE','PARTIAL'].includes(status.owners[name].state))
    const drained = configured.filter(name => status.owners[name].drain === 'DRAINED').length
    const pending = configured.filter(name => status.owners[name].drain === 'NOT_PROBED').length
    items.push(check('collection_owners','正式采集所有者及排空状态',
      status.state === 'DRAIN_FAILED' ? 'error' : status.state === 'DRAIN_PENDING' || status.state === 'EMPTY' ||
      configured.length !== UNATTENDED_OWNERS.length || unconfirmed.length > 0 ? 'warning' : 'normal',
      `已配置 ${configured.length}/${UNATTENDED_OWNERS.length}，已确认排空 ${drained}，尚未探测排空 ${pending}，异常或未确认 ${unconfirmed.length}。`,
      '详情请在任务中心查看。未探测不等于已排空，本自检不会启动或停止任何任务。'))
  } else items.push(check('collection_owners','正式采集所有者及排空状态','error','未取得当前局点的有效采集状态。'))
  items.push(check('database_integrity','四库与文件完整性','warning',
    '本次只读运行自检未主动执行四库完整性、Raw/Facts 对账或备份恢复验证。',
    '如需独立检查，请使用局点与数据管理中的数据健康检查。'))
  const overall = items.some(item => item.status === 'error') ? 'error' : items.some(item => item.status === 'warning') ? 'warning' : 'normal'
  return {status:overall,checked_at:new Date().toISOString(),packaged:appInfo?.isPackaged === true,unicode_sample:'',items}
}
