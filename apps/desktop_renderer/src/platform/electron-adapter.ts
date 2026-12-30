import type {
  BackendStatus,
  DesktopRuntimeConfig,
  NetConsoleDesktopBridge,
  V2NativeCollectionScope,
  V2SwitchBatchRequest, V2MeshBatchRequest,
} from '../../../desktop_electron/src/shared/bridge'

import type { PlatformAdapter } from './types'
import { startBrowserTextDownload } from './browser-adapter'
import { requestTaskCenterOpen } from '../task-center/events'

const TOKEN_RE = /^[A-Za-z0-9_-]{32,256}$/

export function createElectronAdapter(bridge: NetConsoleDesktopBridge): PlatformAdapter {
  return {
    prepareSftpDrag: (requests) => { if (!bridge.prepareSftpDrag) throw new Error('原生拖出不可用'); return bridge.prepareSftpDrag(requests) },
    startSftpDrag: (id) => { if (!bridge.startSftpDrag) throw new Error('原生拖出不可用'); bridge.startSftpDrag(id) },
    hostType: 'electron',
    getAppInfo: () => bridge.getAppInfo(),
    getBackendStatus: async () => validateBackendStatus(await bridge.getBackendStatus()),
    getRuntimeConfig: async () => validateRuntimeConfig(await bridge.getRuntimeConfig()),
    recoverV2NativeCollection: async request => {
      if (!bridge.recoverV2NativeCollection) return {status:'unconfirmed'}
      return bridge.recoverV2NativeCollection(request)
    },
    startV2MeshCycle: async request=>{
      if(!bridge.startV2MeshCycle)throw new Error('当前 Electron 不支持正式 Mesh-Link 周期采集')
      return bridge.startV2MeshCycle(request)
    },
    startV2ConfigBatch: async targets => {
      if (!bridge.startV2ConfigBatch) throw new Error('当前 Electron 不支持配置批量采集')
      return bridge.startV2ConfigBatch(targets)
    },
    startV2ConfigSaveForce: async request => {
      if (!bridge.startV2ConfigSaveForce) throw new Error('当前 Electron 不支持配置保存确认')
      return bridge.startV2ConfigSaveForce(request)
    },
    startV2OpticalBatch: async targets => {
      if (!bridge.startV2OpticalBatch) throw new Error('当前 Electron 不支持正式 AP 批量采集')
      return bridge.startV2OpticalBatch(targets)
    },
    startV2AcResourceBatch: async targets => {
      if (!bridge.startV2AcResourceBatch) throw new Error('当前 Electron 不支持正式 AC/FIT-AP 批量采集')
      return bridge.startV2AcResourceBatch(targets)
    },
    startV2SwitchBatch: async (request: V2SwitchBatchRequest) => {
      if (!bridge.startV2SwitchBatch) throw new Error('当前 Electron 不支持正式交换机批量采集')
      return bridge.startV2SwitchBatch(request)
    },
    cancelV2SwitchBatch: async requestId => bridge.cancelV2SwitchBatch?.(requestId) ?? {status:'idle'},
    startV2MeshBatch: async (request: V2MeshBatchRequest) => {
      if (!bridge.startV2MeshBatch) throw new Error('当前 Electron 不支持正式 MESH 批量采集')
      return bridge.startV2MeshBatch(request)
    },
    cancelV2MeshBatch: async () => bridge.cancelV2MeshBatch?.() ?? { status: 'idle' },
    requestV2NativeCollection: async request => {
      if (!bridge.requestV2NativeCollection) throw new Error('V2 原生采集入口未加载，请完全退出 NetConsole 后重启')
      return bridge.requestV2NativeCollection(request)
    },
    startV2DeviceDiagnosticBatch: async request => {
      if (!bridge.startV2DeviceDiagnosticBatch) throw new Error('V2 设备诊断批量入口未加载')
      return bridge.startV2DeviceDiagnosticBatch(request)
    },
    configureV2Ssh: async request => {
      if (!bridge.configureV2Ssh) throw new Error('设备连接配置入口不可用')
      return bridge.configureV2Ssh(request)
    },
    requestV2NativeTerminal: async request => {
      if (!bridge.requestV2NativeTerminal) throw new Error("V2 原生终端未加载")
      return bridge.requestV2NativeTerminal(request)
    },
    exportV2ConfigSnapshot: async request => {
      if(!bridge.exportV2ConfigSnapshot)throw new Error('V2 配置导出不可用')
      return bridge.exportV2ConfigSnapshot(request)
    },
    saveV2PeerDescriptor: async request=>{if(!bridge.saveV2PeerDescriptor)throw new Error("V2 来源文件保存不可用");return bridge.saveV2PeerDescriptor(request)},
    saveV2NativeTerminalSnapshot: async request=>{if(!bridge.saveV2NativeTerminalSnapshot)throw new Error("V2 终端快照保存不可用");return bridge.saveV2NativeTerminalSnapshot(request)},
    mkdirV2NativeSftp: async request=>{if(!bridge.mkdirV2NativeSftp)throw new Error("V2 SFTP新建目录不可用");return bridge.mkdirV2NativeSftp(request)},
    renameV2NativeSftp: async request=>{if(!bridge.renameV2NativeSftp)throw new Error("V2 SFTP改名不可用");return bridge.renameV2NativeSftp(request)},
    deleteV2NativeSftp: async request=>{if(!bridge.deleteV2NativeSftp)throw new Error("V2 SFTP删除不可用");return bridge.deleteV2NativeSftp(request)},
    uploadV2NativeSftp: async request => {
      if (!bridge.uploadV2NativeSftp) throw new Error("V2 SFTP 上传不可用")
      return bridge.uploadV2NativeSftp(request)
    },
    revealV2NativeSftp:async request=>{if(!bridge.revealV2NativeSftp)throw new Error('V2 SFTP 保存目录不可用');return bridge.revealV2NativeSftp(request)},
    downloadV2NativeSftp: async request => {
      if (!bridge.downloadV2NativeSftp) throw new Error("V2 SFTP 下载不可用")
      return bridge.downloadV2NativeSftp(request)
    },
    selectFile: (options) => bridge.selectFile(options),
    selectDirectory: () => bridge.selectDirectory(),
    selectSettingsTool: (toolId) => bridge.selectSettingsTool(toolId),
    selectSettingsDirectory: (directoryId) => bridge.selectSettingsDirectory(directoryId),
    selectSettingsColor: () => bridge.selectSettingsColor(),
    executeSettingsAction: (actionId) => bridge.executeSettingsAction(actionId),
    selectDataRootDirectory: () => bridge.selectDataRootDirectory(),
    selectSitePackage: () => bridge.selectSitePackage(),
    selectSiteExportDestination: (suggestedName) => bridge.selectSiteExportDestination(suggestedName),
    restartBackend: (request) => bridge.restartBackend(request),
    restartApplication: () => bridge.restartApplication(),
    refreshSiteContext: async () => { await bridge.refreshSiteContext?.() },
    chooseSavePath: (options) => bridge.chooseSavePath(options),
    downloadBackendResource: (request) => bridge.downloadBackendResource(request),
    downloadTextFile: async (request) => startBrowserTextDownload(request),
    openTaskWindow: async (context) => {
      requestTaskCenterOpen(context)
      return { success: true }
    },
    showTaskNotification: (payload) => bridge.showTaskNotification(payload),
    setTaskTrayStatus: (status) => bridge.setTaskTrayStatus(status),
    onTaskCenterOpenRequested: (listener) => bridge.onTaskCenterOpenRequested?.(listener) ?? (() => undefined),
    openMeshAnalysisSessionLocation: (sessionId) => bridge.openMeshAnalysisSessionLocation?.(sessionId)
      ?? Promise.resolve({ success: false, error: 'Electron MESH 本地目录组件未加载，请重启 NetConsole' }),
    openPath: (capabilityId) => bridge.openPath(capabilityId),
    showItemInFolder: (capabilityId) => bridge.showItemInFolder(capabilityId),
    openExternalUrl: (url) => bridge.openExternalUrl(url),
    readClipboardText: () => bridge.readClipboardText?.()
      ?? Promise.resolve({ success: false, error: '当前桌面版本不支持读取剪贴板' }),
    writeClipboardText: (text) => bridge.writeClipboardText?.(text)
      ?? Promise.resolve({ success: false, error: 'Electron 剪贴板组件未加载，请重启 NetConsole' }),
    onBackendStatusChanged: (listener) => bridge.onBackendStatusChanged((status) => {
      listener(validateBackendStatus(status))
    }),
    onTraySiteSwitchRequested: (listener) => bridge.onTraySiteSwitchRequested?.((request) => {
      listener(request.siteId)
    }) ?? (() => undefined),
    reportSiteSwitchState: (switching) => bridge.reportSiteSwitchState?.(switching),
    reportRendererReady: (healthOk, phase = 'interactive', surface, siteId) => bridge.reportRendererReady({
      healthOk,
      phase,
      ...(surface ? { surface } : {}),
      ...(siteId ? { siteId } : {}),
    }),
  }
}

export function validateRuntimeConfig(value: DesktopRuntimeConfig): DesktopRuntimeConfig {
  let url: URL
  try {
    url = new URL(value.apiBaseUrl)
  } catch {
    throw new Error('Electron 返回了无效的本地 API 地址')
  }
  if (
    url.protocol !== 'http:'
    || url.hostname !== '127.0.0.1'
    || !url.port
    || url.username
    || url.password
    || url.pathname !== '/'
    || url.search
    || url.hash
  ) {
    throw new Error('Electron 本地 API 必须使用动态 127.0.0.1 回环端口')
  }
  if (!TOKEN_RE.test(value.apiToken)) throw new Error('Electron 返回了无效的临时 API 令牌')
  const persistent = value.integerPersistentReadOnly
  if (persistent !== undefined) {
    if (value.v2LocalSshConfiguration !== undefined && value.v2LocalSshConfiguration !== true) throw new Error('无效的 V2 SSH配置能力')
    if (value.v2RuntimeTerminal !== undefined && value.v2RuntimeTerminal !== true) throw new Error("Electron 返回无效终端能力")
    const nativeScopes = validateNativeCollectionScopes(value.v2NativeCollectionScopes)
    const runtimeOperations = value.v2RuntimeCollectionOperations
    if (value.v2MeshCycle !== undefined && (value.v2MeshCycle !== true || !value.v2LocalSshConfiguration || !Array.isArray(runtimeOperations) || !runtimeOperations.some(operation=>['mr-mesh-link','ac-mesh-link','mr-channel-busy','mr-radio-statistics'].includes(operation)))) throw new Error('无效的 V2 Mesh-Link 周期采集能力')
    if (value.v2ConfigBatch !== undefined && (value.v2ConfigBatch !== true || !value.v2LocalSshConfiguration || !runtimeOperations?.includes('config-snapshot'))) throw new Error('无效的 V2 配置批量能力')
    if (value.v2ConfigSaveForce !== undefined && (value.v2ConfigSaveForce !== true || !value.v2LocalSshConfiguration || !runtimeOperations?.includes('config-snapshot'))) throw new Error('无效的 V2 配置保存能力')
    if (value.v2OpticalBatch !== undefined && (value.v2OpticalBatch !== true || !value.v2LocalSshConfiguration || !runtimeOperations?.includes('fit-ap'))) throw new Error('无效的 V2 AP 批量能力')
    if (value.v2AcResourceBatch !== undefined && (value.v2AcResourceBatch !== true || !value.v2LocalSshConfiguration || !runtimeOperations?.includes('ac-fit-ap-resources'))) throw new Error('无效的 V2 AC/FIT-AP 批量能力')
    if (value.v2SwitchBatch !== undefined && (value.v2SwitchBatch !== true || !value.v2LocalSshConfiguration
      || !runtimeOperations?.includes('switch-lldp') || !runtimeOperations?.includes('switch-port-inventory'))) throw new Error('无效的 V2 交换机批量能力')
    if (runtimeOperations !== undefined && (!Array.isArray(runtimeOperations) || new Set(runtimeOperations).size !== runtimeOperations.length
      || runtimeOperations.some(operation => !['fit-ap','switch-lldp','switch-port-inventory','ac-fit-ap-resources','mr-mesh-link','mr-mesh-switch-history','mr-channel-busy','mr-radio-statistics','ac-mesh-link','config-snapshot','device-diagnostic'].includes(operation)))) {
      throw new Error('Electron 返回了无效的 V2 普通采集能力')
    }
    if (value.integerTest !== undefined || !persistent || typeof persistent.siteId !== 'string'
      || !/^[1-9][0-9]{0,18}$/.test(persistent.siteId) || BigInt(persistent.siteId) > 9_223_372_036_854_775_807n
      || typeof persistent.launchId !== 'string' || !/^[a-f0-9]{32}$/.test(persistent.launchId)) {
      throw new Error('Electron 返回了无效的 V2 只读局点范围')
    }
    return { apiBaseUrl: url.origin, apiToken: value.apiToken, integerPersistentReadOnly: {
      siteId: persistent.siteId, launchId: persistent.launchId,
    }, ...(value.v2MeshCycle ? {v2MeshCycle:true as const} : {}), ...(value.v2ConfigBatch ? {v2ConfigBatch:true as const} : {}), ...(value.v2ConfigSaveForce ? {v2ConfigSaveForce:true as const} : {}), ...(value.v2OpticalBatch ? {v2OpticalBatch:true as const} : {}), ...(value.v2AcResourceBatch ? {v2AcResourceBatch:true as const} : {}), ...(value.v2SwitchBatch ? {v2SwitchBatch:true as const} : {}), ...(value.v2LocalSshConfiguration ? { v2LocalSshConfiguration: true as const } : {}), ...(nativeScopes ? { v2NativeCollectionScopes: nativeScopes } : {}), ...(runtimeOperations ? { v2RuntimeCollectionOperations: runtimeOperations } : {}), ...(value.v2RuntimeTerminal ? { v2RuntimeTerminal: true } : {}) }
  }
  if (value.v2MeshCycle !== undefined || value.v2ConfigBatch !== undefined || value.v2ConfigSaveForce !== undefined || value.v2OpticalBatch !== undefined || value.v2AcResourceBatch !== undefined || value.v2SwitchBatch !== undefined || value.v2RuntimeTerminal !== undefined || value.v2LocalSshConfiguration !== undefined || value.v2NativeCollectionScopes !== undefined || value.v2RuntimeCollectionOperations !== undefined) throw new Error('Electron 返回了无效的 V2 原生采集范围')
  const scope = value.integerTest
  if (scope !== undefined) {
    if (
      !scope || typeof scope.siteId !== 'string' || !/^[1-9][0-9]{0,18}$/.test(scope.siteId)
      || BigInt(scope.siteId) > 9_223_372_036_854_775_807n
      || typeof scope.launchId !== 'string' || !/^[a-f0-9]{32}$/.test(scope.launchId)
    ) throw new Error('Electron 返回了无效的整数测试局点范围')
    return { apiBaseUrl: url.origin, apiToken: value.apiToken, integerTest: { siteId: scope.siteId, launchId: scope.launchId } }
  }
  return { apiBaseUrl: url.origin, apiToken: value.apiToken }
}

function validateNativeCollectionScopes(
  value: DesktopRuntimeConfig['v2NativeCollectionScopes'],
): readonly V2NativeCollectionScope[] | undefined {
  if (value === undefined) return undefined
  if (!Array.isArray(value) || value.length > 4 || new Set(value.map(item => item?.operation)).size !== value.length) {
    throw new Error('Electron 返回了无效的 V2 原生采集范围')
  }
  return value.map(item => {
    if (!item || !['fit-ap', 'switch-lldp', 'switch-port-inventory', 'ac-fit-ap-resources', 'mr-mesh-link', 'ac-mesh-link', 'config-snapshot', 'device-diagnostic'].includes(item.operation)
      || !/^[1-9][0-9]{0,18}$/.test(item.deviceId) || !/^[1-9][0-9]{0,18}$/.test(item.addressId)) {
      throw new Error('Electron 返回了无效的 V2 原生采集范围')
    }
    return { operation: item.operation, deviceId: item.deviceId, addressId: item.addressId }
  })
}

function validateBackendStatus(value: BackendStatus): BackendStatus {
  if (!['starting', 'ready', 'stopped', 'failed'].includes(value.state)) {
    throw new Error('Electron 返回了无效的后端状态')
  }
  return {
    state: value.state,
    ...(typeof value.baseUrl === 'string' ? { baseUrl: value.baseUrl } : {}),
    ...(typeof value.error === 'string' ? { error: value.error } : {}),
  }
}
