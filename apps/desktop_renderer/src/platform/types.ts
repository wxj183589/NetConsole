import type { V2ConfigExportRequest,V2ConfigExportResult } from '../../../desktop_electron/src/shared/bridge'
import type {
  AppInfo,
  BackendDownloadRequest,
  BackendDownloadResult,
  BackendStatus,
  ChooseSavePathOptions,
  ChooseSavePathResult,
  ClipboardReadResult,
  DesktopRuntimeConfig,
  NativeActionResult,
  V2NativeCollectionRequest,
  V2NativeCollectionResult,
  V2DeviceDiagnosticBatchTarget,
  V2DeviceDiagnosticBatchResult,
  V2NativeTerminalRequest, V2NativeTerminalResult, V2NativeTerminalSnapshotRequest,
  V2ConfigBatchTarget, V2OpticalBatchTarget, V2AcResourceBatchTarget, V2OpticalBatchResult,
  V2ConfigSaveForceRequest, V2ConfigSaveForceResult,
  V2SwitchBatchRequest, V2SwitchBatchResult, V2MeshBatchRequest, V2MeshBatchResult, V2MeshCycleRequest, V2MeshCycleResult,
  SelectDirectoryResult,
  SelectFileOptions,
  SelectFileResult,
  SettingsActionId, SettingsColorResult, SettingsDirectoryId, SettingsPathResult, SettingsToolId,
  SiteStorageRestartRequest,
  TaskNotificationPayload,
  TaskTrayStatus,
  TaskWindowContext,
  RendererReadyReport,
} from '../../../desktop_electron/src/shared/bridge'

export type HostType = 'browser' | 'electron'

export interface TextDownloadRequest {
  fileName: string
  text: string
  mimeType?: string
}

export interface TextDownloadResult {
  status: 'started' | 'failed'
  error?: string
}

export interface PlatformAdapter {
  prepareSftpDrag?(requests: BackendDownloadRequest[]): Promise<{ dragId: string }>
  startSftpDrag?(dragId: string): void
  readonly hostType: HostType
  getAppInfo(): Promise<AppInfo>
  getBackendStatus(): Promise<BackendStatus>
  getRuntimeConfig(): Promise<DesktopRuntimeConfig>
  requestV2NativeCollection?(request: V2NativeCollectionRequest): Promise<V2NativeCollectionResult>
  startV2DeviceDiagnosticBatch?(request: {readonly targets: readonly V2DeviceDiagnosticBatchTarget[]}): Promise<V2DeviceDiagnosticBatchResult>
  startV2MeshCycle?(request:V2MeshCycleRequest):Promise<V2MeshCycleResult>
  startV2ConfigBatch?(targets: readonly V2ConfigBatchTarget[]): Promise<V2OpticalBatchResult>
  startV2ConfigSaveForce?(request: V2ConfigSaveForceRequest): Promise<V2ConfigSaveForceResult>
  startV2OpticalBatch?(targets: readonly V2OpticalBatchTarget[]): Promise<V2OpticalBatchResult>
  startV2AcResourceBatch?(targets: readonly V2AcResourceBatchTarget[]): Promise<V2OpticalBatchResult>
  startV2SwitchBatch?(request: V2SwitchBatchRequest): Promise<V2SwitchBatchResult>
  cancelV2SwitchBatch?(requestId:string):Promise<{status:'requested'|'idle'}>
  startV2MeshBatch?(request: V2MeshBatchRequest): Promise<V2MeshBatchResult>
  cancelV2MeshBatch?(): Promise<{status: 'requested' | 'idle'}>
  recoverV2NativeCollection?(request: V2NativeCollectionRequest): Promise<{status:"drained"|"unconfirmed"}>
  configureV2Ssh?(request: {deviceId:string,addressId:string}): Promise<{status:'accepted' | 'cancelled' | 'failed' | 'unconfirmed'}>
  saveV2PeerDescriptor?(request:{siteId:string;launchId:string;descriptor:Record<string,unknown>}):Promise<{status:'saved'|'cancelled'|'exists'|'failed'}>
  saveV2NativeTerminalSnapshot?(request:V2NativeTerminalSnapshotRequest):Promise<{status:'saved'|'cancelled'|'exists'|'failed'}>
  requestV2NativeTerminal?(request: V2NativeTerminalRequest): Promise<V2NativeTerminalResult>
  exportV2ConfigSnapshot?(request:V2ConfigExportRequest):Promise<V2ConfigExportResult>
  downloadV2NativeSftp?(request:{handle:string;remotePath:string}):Promise<{status:'saved'|'cancelled'|'exists'|'failed';receipt?:string}>
  revealV2NativeSftp?(request:{handle:string;receipt:string}):Promise<{revealed:boolean}>
  mkdirV2NativeSftp?(request:{handle:string;remoteDirectory:string;name:string}):Promise<{status:'created'|'cancelled'|'exists'|'failed'|'unconfirmed'}>
  renameV2NativeSftp?(request:{handle:string;remoteSource:string;name:string}):Promise<{status:'renamed'|'cancelled'|'exists'|'failed'|'unconfirmed'}>
  deleteV2NativeSftp?(request:{handle:string;remoteSource:string}):Promise<{status:'deleted'|'cancelled'|'failed'|'unconfirmed'}>
  uploadV2NativeSftp?(request:{handle:string;remoteDirectory:string}):Promise<{status:'uploaded'|'cancelled'|'exists'|'failed'|'unconfirmed'}>
  selectFile(options?: SelectFileOptions): Promise<SelectFileResult>
  selectDirectory(): Promise<SelectDirectoryResult>
  selectSettingsTool(toolId: SettingsToolId): Promise<SettingsPathResult>
  selectSettingsDirectory(directoryId: SettingsDirectoryId): Promise<SettingsPathResult>
  selectSettingsColor(): Promise<SettingsColorResult>
  executeSettingsAction(actionId: SettingsActionId): Promise<NativeActionResult>
  selectDataRootDirectory(): Promise<SettingsPathResult>
  selectSitePackage(): Promise<SettingsPathResult>
  selectSiteExportDestination(suggestedName: string): Promise<SettingsPathResult>
  restartBackend(request: SiteStorageRestartRequest): Promise<NativeActionResult>
  restartApplication(): Promise<NativeActionResult>
  refreshSiteContext(): Promise<void>
  chooseSavePath(options: ChooseSavePathOptions): Promise<ChooseSavePathResult>
  downloadBackendResource(request: BackendDownloadRequest): Promise<BackendDownloadResult>
  downloadTextFile(request: TextDownloadRequest): Promise<TextDownloadResult>
  openTaskWindow(context?: TaskWindowContext): Promise<NativeActionResult>
  showTaskNotification(payload: TaskNotificationPayload): Promise<NativeActionResult>
  setTaskTrayStatus(status: TaskTrayStatus): void
  onTaskCenterOpenRequested(listener: (context: TaskWindowContext) => void): () => void
  openMeshAnalysisSessionLocation(sessionId: string): Promise<NativeActionResult>
  openPath(capabilityId: string): Promise<NativeActionResult>
  showItemInFolder(capabilityId: string): Promise<NativeActionResult>
  openExternalUrl(url: string): Promise<NativeActionResult>
  readClipboardText(): Promise<ClipboardReadResult>
  writeClipboardText(text: string): Promise<NativeActionResult>
  onBackendStatusChanged(listener: (status: BackendStatus) => void): () => void
  onTraySiteSwitchRequested(listener: (siteId: string) => void): () => void
  reportSiteSwitchState(switching: boolean): void
  reportRendererReady(
    healthOk: boolean,
    phase?: RendererReadyReport['phase'],
    surface?: RendererReadyReport['surface'],
    siteId?: RendererReadyReport['siteId'],
  ): void
}

export interface ActiveRuntimeConfig extends DesktopRuntimeConfig {
  hostType: HostType
}
