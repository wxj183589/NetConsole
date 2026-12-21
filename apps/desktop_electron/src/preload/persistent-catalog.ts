import { contextBridge, ipcRenderer } from 'electron'

contextBridge.exposeInMainWorld('netconsoleDesktop', Object.freeze({
  getRuntimeConfig: () => ipcRenderer.invoke('netconsole:v2-catalog:runtime'),
  onBackendStatusChanged: () => () => undefined,
  reportRendererReady: () => undefined,
}))
