import { contextBridge, ipcRenderer } from 'electron'
import type { IpcRendererEvent } from 'electron'
import { DESKTOP_IPC, type BackendStatus, type V2NativeCollectionRequest } from '../shared/bridge'

contextBridge.exposeInMainWorld('netconsoleDesktop', Object.freeze({
  getRuntimeConfig: () => ipcRenderer.invoke('netconsole:v2-catalog:runtime'),
  requestV2NativeCollection: (request: V2NativeCollectionRequest) =>
    ipcRenderer.invoke('netconsole:v2-catalog:native-collection', request),
  getAppInfo: () => ipcRenderer.invoke(DESKTOP_IPC.getAppInfo),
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
