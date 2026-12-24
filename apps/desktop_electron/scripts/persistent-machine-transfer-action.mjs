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
  if (result.canceled || !result.filePaths?.[0]) return 'cancelled'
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
