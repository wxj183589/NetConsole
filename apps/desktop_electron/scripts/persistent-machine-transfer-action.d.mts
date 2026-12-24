import type { OwnedPersistentCatalog, MachineTransferExportResult, MachineTransferImportResult } from './persistent-catalog-launch.mjs'

export function runMachineTransferExport(options: {
  owned: OwnedPersistentCatalog
  isCurrent: () => boolean
  choose: (suggested: string) => Promise<{ canceled: boolean; filePath?: string }>
}): Promise<MachineTransferExportResult | 'unavailable' | 'cancelled' | 'outside'>

export function runMachineTransferImport(options: {
  owned: OwnedPersistentCatalog
  isCurrent: () => boolean
  choose: (options: { defaultPath: string; filters: Array<{ name: string; extensions: string[] }> }) => Promise<{ canceled: boolean; filePaths?: string[] }>
  confirm?: (filename: string) => Promise<boolean>
  heartbeat?: boolean
  quickPing?: boolean
  syslog?: boolean
  mrMesh?: boolean
  mrSwitchHistory?:boolean
  acMesh?: boolean
  runtimeLldp?: boolean
  runtimeOptical?: boolean
  runtimeBase?: boolean
}): Promise<MachineTransferImportResult | 'unavailable' | 'cancelled' | 'outside'>

export function runMachineReturnExport(options: {
  owned: OwnedPersistentCatalog
  isCurrent: () => boolean
  choose: (suggested: string) => Promise<{ canceled: boolean; filePath?: string }>
  confirm: () => Promise<boolean>
  lldp?: boolean
  optical?: boolean
  heartbeat?: boolean
  quickPing?: boolean
  syslog?: boolean
  mrMesh?: boolean
  mrSwitchHistory?:boolean
  acMesh?: boolean
  runtimeLldp?: boolean
  runtimeOptical?: boolean
  runtimeBase?: boolean
}): Promise<MachineTransferExportResult | 'cancelled' | 'unavailable' | 'outside'>


export function runMachineTransferImportWithNotice(options: Parameters<typeof runMachineTransferImport>[0] & {
  siteLabel: string
  operationLabel: string
  confirm: (filename: string) => Promise<boolean>
}): Promise<{ type: 'info' | 'warning'; title: string; message: string; detail: string } | undefined>
