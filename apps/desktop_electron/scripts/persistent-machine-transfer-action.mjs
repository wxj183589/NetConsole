import { win32 } from 'node:path'

const isZip = value => typeof value === 'string'
  && /^[A-Za-z0-9_-][A-Za-z0-9_ -]{0,95}\.zip$/.test(value)
  && !/^(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.zip$/i.test(value)

export async function runMachineTransferExport({ owned, isCurrent, choose }) {
  const { machineTransferDirectory, exportMachineTransfer } = owned
  if (!machineTransferDirectory || !exportMachineTransfer || !isCurrent()) return 'unavailable'
  const suggested = win32.join(machineTransferDirectory, `NetConsole-V2-Machine-${owned.siteId}.zip`)
  const result = await choose(suggested)
  if (result.canceled || !result.filePath) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  if (!win32.isAbsolute(result.filePath)
      || win32.normalize(win32.dirname(result.filePath)).toLowerCase()
      !== win32.normalize(machineTransferDirectory).toLowerCase()
      || !isZip(win32.basename(result.filePath))) return 'outside'
  return exportMachineTransfer(win32.basename(result.filePath))
}

export async function runMachineReturnExport({ owned, isCurrent, choose, confirm, lldp = false, optical = false, heartbeat = false, quickPing = false, syslog = false, mrMesh = false, mrSwitchHistory=false, acMesh = false, runtimeLldp = false, runtimeOptical = false, runtimeBase = false }) {
  const { machineTransferDirectory } = owned
  if ([lldp,optical,heartbeat,quickPing,syslog,mrMesh,mrSwitchHistory,acMesh,runtimeLldp,runtimeOptical,runtimeBase].filter(Boolean).length > 1) return 'unavailable'
  const exportMachineReturn = runtimeBase ? owned.exportMachineRuntimeBaseReturn : runtimeOptical ? owned.exportMachineRuntimeOpticalReturn : runtimeLldp ? owned.exportMachineRuntimeLldpReturn : acMesh ? owned.exportMachineAcMeshReturn : mrSwitchHistory ? owned.exportMachineMrSwitchHistoryReturn : mrMesh ? owned.exportMachineMrMeshReturn : syslog ? owned.exportMachineSyslogReturn : quickPing ? owned.exportMachineQuickPingReturn : heartbeat ? owned.exportMachineHeartbeatReturn : optical ? owned.exportMachineOpticalReturn : lldp ? owned.exportMachineLldpReturn : owned.exportMachineReturn
  if (!machineTransferDirectory || !exportMachineReturn || !isCurrent()) return 'unavailable'
  if (!await confirm()) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  const suggested = win32.join(machineTransferDirectory, `NetConsole-V2-${runtimeBase ? 'AC-Switch-' : runtimeOptical ? 'Optical-' : runtimeLldp ? 'LLDP-' : acMesh ? 'AC-Mesh-' : mrSwitchHistory ? 'MR-Switch-History-' : mrMesh ? 'MR-Mesh-' : syslog ? 'Syslog-' : quickPing ? 'Quick-Ping-' : heartbeat ? 'Heartbeat-' : optical ? 'Optical-' : lldp ? 'LLDP-' : ''}Return-${owned.siteId}.zip`)
  const result = await choose(suggested)
  if (result.canceled || !result.filePath) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  if (!win32.isAbsolute(result.filePath)
      || win32.normalize(win32.dirname(result.filePath)).toLowerCase()
      !== win32.normalize(machineTransferDirectory).toLowerCase()
      || !isZip(win32.basename(result.filePath))) return 'outside'
  return exportMachineReturn(win32.basename(result.filePath))
}

export async function runMachineTransferImport({ owned, isCurrent, choose, confirm, heartbeat = false, quickPing = false, syslog = false, mrMesh = false, mrSwitchHistory=false, acMesh = false, runtimeLldp = false, runtimeOptical = false, runtimeBase = false }) {
  const { machineTransferDirectory } = owned
  if ([heartbeat,quickPing,syslog,mrMesh,mrSwitchHistory,acMesh,runtimeLldp,runtimeOptical,runtimeBase].filter(Boolean).length > 1) return 'unavailable'
  const importMachineTransfer = runtimeBase ? owned.importMachineRuntimeBaseReturn : runtimeOptical ? owned.importMachineRuntimeOpticalReturn : runtimeLldp ? owned.importMachineRuntimeLldpReturn : acMesh ? owned.importMachineAcMeshReturn : mrSwitchHistory ? owned.importMachineMrSwitchHistoryReturn : mrMesh ? owned.importMachineMrMeshReturn : syslog ? owned.importMachineSyslogReturn : quickPing ? owned.importMachineQuickPingReturn : heartbeat ? owned.importMachineHeartbeatReturn : owned.importMachineTransfer
  if (!machineTransferDirectory || !importMachineTransfer || ((heartbeat || quickPing || syslog || mrMesh || mrSwitchHistory || acMesh || runtimeLldp || runtimeOptical || runtimeBase) && typeof confirm !== 'function') || !isCurrent()) return 'unavailable'
  const result = await choose({
    defaultPath: machineTransferDirectory,
    filters: [{ name: 'NetConsole V2 从机回传包', extensions: ['zip'] }],
  })
  if (result.canceled || !result.filePaths?.length) return 'cancelled'
  if (result.filePaths.length !== 1) return 'outside'
  const selected = result.filePaths[0]
  if (!isCurrent()) return 'unavailable'
  if (!win32.isAbsolute(selected)
      || win32.normalize(win32.dirname(selected)).toLowerCase()
      !== win32.normalize(machineTransferDirectory).toLowerCase()
      || !isZip(win32.basename(selected))) return 'outside'
  if (confirm && !await confirm(win32.basename(selected))) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  return importMachineTransfer(win32.basename(selected))
}

// Presentation retains only the validated and explicitly confirmed basename
// for this single invocation. It does not inspect a package, change the owner
// or infer data counts from a status acknowledgement.
export async function runMachineTransferImportWithNotice(options) {
  let filename
  const status = await runMachineTransferImport({
    ...options,
    confirm: async selected => {
      if (!await options.confirm(selected)) return false
      filename = selected
      return true
    },
  }).catch(() => filename ? 'unconfirmed' : 'failed')
  if (!options.isCurrent() || status === 'cancelled' || status === 'unavailable') return undefined
  const messages = {
    imported: '所选回传包已通过后端核对并确认。已存在的记录不会重复写入。',
    metadata_upgrade_required: '当前局点尚未安全启用设备档案扩展。',
    metadata_conflict: '设备档案已存在不同确认值，不会自动覆盖。',
    outside: '仅可选择已登记交换目录中的一个回传文件。',
    failed: '后端未返回导入成功，请检查停止状态、来源登记、版本和身份冲突。',
    unconfirmed: '未收到确定的导入结果，不能认定成功或失败。',
  }
  const confirmed = status === 'imported'
  const detail = [
    `当前选定局点：${options.siteLabel}`,
    `所选导入入口：${options.operationLabel}`,
    ...(filename ? [`确认的文件：${filename}`] : []),
    ...(confirmed ? [
      '请在对应业务历史中选择本次数据的设备、管理地址和时间范围，读取其他电脑回传记录。设备身份映射可在设备档案中独立核对。',
      '此回执未区分首次导入与重复核对，也未报告记录数、完整时间范围或其他采集业务是否已回传。',
    ] : [
      status === 'metadata_upgrade_required' ? '先完成设备档案配置并确认后再选择原文件。' :
      status === 'outside' ? '没有提交导入。请重新选择单一原始文件。' :
      '请保留所选原始文件和现有检查点，确认当前局点已停止采集。若结果不明，请先核对对应历史和设备来源映射，不要换包、修改原文件、删除检查点或盲目重试。',
    ]),
  ].join('\n')
  return { type: confirmed ? 'info' : 'warning', title: 'V2 回传包导入结果',
    message: messages[status] ?? messages.unconfirmed, detail }
}
