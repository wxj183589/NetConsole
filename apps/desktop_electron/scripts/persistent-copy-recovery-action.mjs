/** Trusted Main-only recovery interaction. No filesystem write or new authority
 *  here: the backend preview and single-use confirmed run remain owners. */
export async function runCopyRecovery({ prepare, isCurrent, choose, confirm, report }) {
  const tell = async (status, message, detail) => {
    if (isCurrent()) await report({ type: status === 'saved' ? 'info' : 'warning', message, detail })
    return status
  }
  let prepared
  try {
    if (!isCurrent()) return 'cancelled'
    const directory = await choose('source')
    if (!directory || !isCurrent()) return 'cancelled'
    const manifest = await choose('manifest')
    if (!manifest || !isCurrent()) return 'cancelled'
    const parent = await choose('destination')
    if (!parent || !isCurrent()) return 'cancelled'
    prepared = await prepare(directory, manifest, parent)
    if (!isCurrent()) return 'cancelled'
  } catch {
    return tell('failed', '恢复预检未完成，未执行恢复。请重新核对备份来源和独立目标。')
  }
  if (prepared === 'exists') return tell('exists', '恢复目标或源清单已存在，不会覆盖。')
  if (prepared === 'unconfirmed') return tell('unconfirmed', '恢复预检未确认，未执行恢复。请先核对后端状态。')
  if (prepared === 'failed') return tell('failed', '备份来源或独立目标无效。未执行恢复。')

  let confirmed
  try { confirmed = await confirm(prepared) }
  catch { return tell('failed', '未完成恢复确认，未执行恢复。') }
  if (!confirmed || !isCurrent()) return 'cancelled'

  let result
  try { result = await prepared.run() }
  catch { result = 'unconfirmed' }
  const targetDetails = `恢复目标：${prepared.target}\n同级源清单：${prepared.target}.manifest.json`
  switch (result) {
    case 'saved':
      return tell('saved', '恢复副本已完整核验。可使用「独立打开整站副本（只读）」选择新目录与同级源清单。尚未打开副本，不恢复采集权限。', targetDetails)
    case 'exists':
      return tell('exists', '目标已存在，无覆盖。请核对目标后再操作。', targetDetails)
    case 'failed':
      return tell('failed', '恢复条件未通过。未确认恢复成功。', targetDetails)
    default:
      return tell('unconfirmed', '恢复结果未确认，可能已经产生目标文件。请保留目录和清单，先核对，不要重复执行。', targetDetails)
  }
}

/** Selected stopped-site backup: only the prepared native owner may stop and
 *  copy. A rejected preflight must not close a still-running product. */
export async function runSelectedStoppedCopy({
  prepare, isCurrent, isWindowAlive, choose, confirm, report, getBackendStatus, closeWindow,
}) {
  const tell = async (status, message, detail) => {
    if (isWindowAlive()) await report({ type: status === 'saved' ? 'info' : 'warning', message, detail })
    return status
  }
  let prepared
  try {
    if (!isCurrent()) return 'cancelled'
    const parent = await choose()
    if (!parent || !isCurrent()) return 'cancelled'
    prepared = await prepare(parent)
    if (!isCurrent()) return 'cancelled'
  } catch {
    return tell('failed', '整站复制预检未完成，未发出停止或复制指令。')
  }
  if (prepared === 'unconfirmed') return tell('unconfirmed', '整站复制预检未确认，未发出停止或复制指令。请检查后端状态。')
  if (prepared === 'failed') return tell('failed', '无法确认独立复制目录，可能已存在目标。未发出停止或复制指令。')

  let confirmed
  try { confirmed = await confirm(prepared) }
  catch { return tell('failed', '未完成复制确认，未发出停止或复制指令。') }
  if (!confirmed || !isCurrent()) return 'cancelled'

  let result
  try { result = await prepared.run() }
  catch { result = 'unconfirmed' }
  const detail = `Data 复制目标：${prepared.target}\n同级源清单：${prepared.target}.manifest.json`
  let keepOpen = false
  if (result === 'failed' && isWindowAlive()) {
    // A failed invocation can be rejected before the shutdown command when
    // another private action has become busy. Do not shut down separately.
    try { keepOpen = (await getBackendStatus()).state === 'ready' }
    catch { /* No proof of a ready owner; keep the ordinary close flow. */ }
  }
  const messages = {
    saved: '整站复制及源清单已核验。请将以下完整 Data 文件夹与同级源清单一起复制至目标电脑。',
    exists: '目标或证据已有文件，没有覆盖。请核对目标。',
    failed: keepOpen
      ? '复制条件未通过，后端仍就绪。不会额外关闭当前窗口，请核对后再操作。'
      : '复制条件未通过，未确认复制成功。',
    unconfirmed: '复制结果尚未确认，可能已产生目标文件。请保留目标及清单，不要重复执行。关闭不会强制结束后端。',
  }
  if (!Object.hasOwn(messages,result)) result = 'unconfirmed'
  await tell(result, messages[result], detail)
  if (!keepOpen && isWindowAlive()) closeWindow()
  return result
}
