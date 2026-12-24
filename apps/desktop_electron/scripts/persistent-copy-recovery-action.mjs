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
