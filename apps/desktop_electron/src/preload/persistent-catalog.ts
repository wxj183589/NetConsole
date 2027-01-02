import { contextBridge, ipcRenderer } from 'electron'
import type { IpcRendererEvent } from 'electron'
import { DESKTOP_IPC, type BackendStatus, type BackendDownloadRequest, type V2NativeCollectionRequest, type V2NativeTerminalRequest, type V2NativeTerminalSnapshotRequest, type V2OpticalBatchTarget, type V2AcResourceBatchTarget, type V2ConfigExportRequest, type V2ConfigBatchTarget, type V2SwitchBatchRequest, type V2MeshBatchRequest, type V2MeshCycleRequest, type V2DeviceDiagnosticBatchTarget } from '../shared/bridge'

import { V2_MESH_PREVIEW_IPC, type AppInfo, type V2MeshPreviewCheckpoint } from '../shared/bridge'
import { validateChooseSavePathOptions, validateClipboardText, validateV2ConfigSaveForceRequest, validateV2MeshPreviewCheckpoint } from '../shared/validation'

type ProductNativeCollectionRequest = Omit<V2NativeCollectionRequest, 'operation'> & {
  readonly operation: V2NativeCollectionRequest['operation'] | 'switch-port-inventory'
}

contextBridge.exposeInMainWorld('netconsoleDesktop', Object.freeze({
  getRuntimeConfig: () => ipcRenderer.invoke('netconsole:v2-catalog:runtime'),
  requestV2NativeCollection: (request: ProductNativeCollectionRequest) =>
    ipcRenderer.invoke('netconsole:v2-catalog:native-collection', request),
  startV2DeviceDiagnosticBatch: (request: {readonly targets: readonly V2DeviceDiagnosticBatchTarget[]}) =>
    ipcRenderer.invoke('netconsole:v2-catalog:device-diagnostic-batch', request),
  recoverV2NativeCollection: (request: V2NativeCollectionRequest) => ipcRenderer.invoke('netconsole:v2-catalog:recover-collection',request),
  startV2MeshCycle: (request:V2MeshCycleRequest)=>ipcRenderer.invoke('netconsole:v2-catalog:mesh-cycle',request),
  startV2ConfigBatch: (targets: readonly V2ConfigBatchTarget[]) => ipcRenderer.invoke('netconsole:v2-catalog:config-batch',targets),
  startV2ConfigSaveForce: (request: unknown) =>
    ipcRenderer.invoke('netconsole:v2-catalog:config-save-force', validateV2ConfigSaveForceRequest(request)),
  startV2OpticalBatch: (targets: readonly V2OpticalBatchTarget[]) => ipcRenderer.invoke('netconsole:v2-catalog:optical-batch',targets),
  startV2AcResourceBatch: (targets: readonly V2AcResourceBatchTarget[]) => ipcRenderer.invoke('netconsole:v2-catalog:ac-resource-batch',targets),
  startV2SwitchBatch: (request: V2SwitchBatchRequest) => ipcRenderer.invoke('netconsole:v2-catalog:switch-batch',request),
  cancelV2SwitchBatch: (requestId:string) => ipcRenderer.invoke('netconsole:v2-catalog:switch-batch-cancel',requestId),
  startV2MeshBatch: (request: V2MeshBatchRequest) => ipcRenderer.invoke('netconsole:v2-catalog:mesh-batch', request),
  cancelV2MeshBatch: () => ipcRenderer.invoke('netconsole:v2-catalog:mesh-batch-cancel'),
  loadV2MeshPreviewCheckpoint: () => ipcRenderer.invoke(V2_MESH_PREVIEW_IPC.load) as Promise<V2MeshPreviewCheckpoint | null>,
  saveV2MeshPreviewCheckpoint: (value: V2MeshPreviewCheckpoint | null) =>
    ipcRenderer.invoke(V2_MESH_PREVIEW_IPC.save, validateV2MeshPreviewCheckpoint(value)) as Promise<void>,
  configureV2Ssh: (request: {deviceId:string,addressId:string}) =>
    ipcRenderer.invoke('netconsole:v2-catalog:configure-ssh',request),
  exportV2ConfigSnapshot: (request:V2ConfigExportRequest) => ipcRenderer.invoke('netconsole:v2-catalog:config-export',request),
  requestV2NativeTerminal: (request: V2NativeTerminalRequest) => ipcRenderer.invoke('netconsole:v2-catalog:native-terminal',request),
  revealV2NativeSftp:(request:{handle:string;receipt:string})=>ipcRenderer.invoke('netconsole:v2-catalog:sftp-reveal',request),
  downloadV2NativeSftp: (request: {handle:string;remotePath:string}) => ipcRenderer.invoke('netconsole:v2-catalog:sftp-download',request),
  saveV2PeerDescriptor: (request:{siteId:string;launchId:string;descriptor:Record<string,unknown>}) => ipcRenderer.invoke('netconsole:v2-catalog:peer-descriptor-save',request),
  saveV2NativeTerminalSnapshot: (request:V2NativeTerminalSnapshotRequest) => ipcRenderer.invoke('netconsole:v2-catalog:terminal-snapshot',request),
  mkdirV2NativeSftp: (request:{handle:string;remoteDirectory:string;name:string}) => ipcRenderer.invoke('netconsole:v2-catalog:sftp-mkdir',request),
  renameV2NativeSftp: (request:{handle:string;remoteSource:string;name:string}) => ipcRenderer.invoke('netconsole:v2-catalog:sftp-rename',request),
  deleteV2NativeSftp: (request:{handle:string;remoteSource:string}) => ipcRenderer.invoke('netconsole:v2-catalog:sftp-delete',request),
  uploadV2NativeSftp: (request: {handle:string;remoteDirectory:string}) => ipcRenderer.invoke('netconsole:v2-catalog:sftp-upload',request),
  writeClipboardText: (text:string)=>ipcRenderer.invoke(DESKTOP_IPC.writeClipboardText,validateClipboardText(text)),
  chooseSavePath: (options: unknown) => ipcRenderer.invoke(DESKTOP_IPC.chooseSavePath, validateChooseSavePathOptions(options)),
  downloadBackendResource: (request:BackendDownloadRequest)=>ipcRenderer.invoke(DESKTOP_IPC.downloadBackendResource,request),
  getAppInfo: () => ipcRenderer.invoke(DESKTOP_IPC.getAppInfo) as Promise<AppInfo>,
  getBackendStatus: () => ipcRenderer.invoke(DESKTOP_IPC.getBackendStatus),
  getWorkspaceWindowState: () => ipcRenderer.invoke(DESKTOP_IPC.getWorkspaceWindowState),
  saveWorkspaceWindowState: (snapshot: unknown) => ipcRenderer.invoke(DESKTOP_IPC.saveWorkspaceWindowState, snapshot),
  onBackendStatusChanged: (listener: (status: BackendStatus) => void) => {
    const receive = (_event: IpcRendererEvent, status: BackendStatus) => listener(status)
    ipcRenderer.on(DESKTOP_IPC.backendStatusChanged, receive)
    return () => ipcRenderer.removeListener(DESKTOP_IPC.backendStatusChanged, receive)
  },
  reportRendererReady: (report: unknown) => {
    void ipcRenderer.invoke(DESKTOP_IPC.rendererReady, report).catch(() => undefined)
  },
}))
