import { createHash, randomUUID } from 'node:crypto'
import { access, link, open, rename, rm, stat } from 'node:fs/promises'
import { constants } from 'node:fs'
import type { UiPreferenceStoreLike } from './ui-preferences'
import { basename, dirname, resolve } from 'node:path'

import {
  DESKTOP_SESSION_HEADER,
  type BackendDownloadErrorCode,
  type BackendDownloadRequest,
  type BackendDownloadResult,
} from '../shared/bridge'
import {
  buildBackendRequestPath,
  isOpenableArtifactFileName,
  validateArtifactFileName,
  validateBackendDownloadRequest,
  v2LocalMeshRawDownloadPath,
  v2LocalMeshReportDownloadPath,
  v2MrAcRawDownloadPath,
  v2SwitchHistoryReportDownloadPath,
  v2VehicleQualityExportPath,
} from '../shared/validation'
import type { BackendRuntimeInfo } from './backend-manager'
import type { DesktopLogger } from './logger'
import {
  assertSaveTargetUnchanged,
  GrantedPathRegistry,
  inspectSaveTarget,
  normalizeAbsolutePath,
  SaveTargetChangedError,
  type SaveTargetSnapshot,
} from './path-access'

interface DownloadDialog {
  showSaveDialog(
    window: unknown,
    options: {
      defaultPath: string
      filters?: Array<{ name: string; extensions: string[] }>
    },
  ): Promise<{ canceled: boolean; filePath?: string }>
}

interface DownloadBackend {
  getRuntimeInfo(): BackendRuntimeInfo
}

export interface BackendDownloadManagerOptions {
  backend: DownloadBackend
  dialog: DownloadDialog
  window: unknown
  pathRegistry: GrantedPathRegistry
  fetchImpl?: typeof fetch
  createTempId?: () => string
  statImpl?: (path: string) => Promise<{ isFile(): boolean; size: number }>
  logger?: DesktopLogger
  downloadsDirectory?: () => string
  uiPreferenceStore?: UiPreferenceStoreLike
  exclusivePublication?: boolean
}

export class BackendDownloadManager {
  private readonly fetchImpl: typeof fetch
  private readonly createTempId: () => string
  private readonly logger: DesktopLogger
  private readonly activeControllers = new Set<AbortController>()
  private readonly activeDownloads = new Set<Promise<BackendDownloadResult>>()
  private readonly activeFinalPaths = new Set<string>()
  private shuttingDown = false

  constructor(private readonly options: BackendDownloadManagerOptions) {
    this.fetchImpl = options.fetchImpl ?? fetch
    this.createTempId = options.createTempId ?? randomUUID
    this.logger = options.logger ?? (() => undefined)
  }

  async download(value: unknown, window = this.options.window): Promise<BackendDownloadResult> {
    if (this.shuttingDown) {
      return failedResult('DESKTOP_SHUTTING_DOWN', '桌面正在退出，无法开始下载。')
    }
    const request = validateBackendDownloadRequest(value)
    const route = downloadRouteCategory(request.apiPath)
    let selection: { canceled: boolean; filePath?: string; saveTarget?: SaveTargetSnapshot }
    try {
      if (request.destinationPath) {
        const authorization = this.options.pathRegistry.requireSavePathAuthorization(request.destinationPath)
        selection = {
          canceled: false,
          filePath: authorization.path,
          saveTarget: authorization.saveTarget ?? await inspectSaveTarget(authorization.path),
        }
      } else {
        const selected = await this.showSaveDialog(request, window, route)
        selection = {
          ...selected,
          ...(!selected.canceled && selected.filePath
            ? { saveTarget: await inspectSaveTarget(selected.filePath) }
            : {}),
        }
      }
    } catch (cause) {
      return downloadFailureResult(cause)
    }
    if (selection.canceled || !selection.filePath) {
      this.logger('ARTIFACT_SAVE_DIALOG_CANCELLED', `route=${route}`)
      return { status: 'cancelled' }
    }
    this.logger(
      'ARTIFACT_SAVE_TARGET_SELECTED',
      `route=${route} file=${basename(selection.filePath)}`,
    )
    if (!request.destinationPath && request.apiPath.startsWith('/api/terminal/sftp/') && this.options.uiPreferenceStore) {
      await this.options.uiPreferenceStore.set('console.sftp-download-directory', dirname(selection.filePath)).catch(() => undefined)
    }
    if (this.shuttingDown) {
      return failedResult('DESKTOP_SHUTTING_DOWN', '桌面正在退出，无法开始下载。')
    }

    const finalPath = normalizeAbsolutePath(selection.filePath)
    try {
      if (validateArtifactFileName(basename(finalPath)) !== validateArtifactFileName(request.suggestedName)) {
        return failedResult('FILE_TYPE_MISMATCH', '保存文件类型与 Artifact 不一致。')
      }
    } catch {
      return failedResult('FILE_TYPE_MISMATCH', '保存文件类型与 Artifact 不一致。')
    }
    const finalPathKey = targetPathKey(finalPath)
    if (this.activeFinalPaths.has(finalPathKey)) {
      return failedResult('DOWNLOAD_IN_PROGRESS', '该目标文件已有下载正在进行。')
    }
    this.activeFinalPaths.add(finalPathKey)
    const tempPath = resolve(
      dirname(finalPath),
      `.${basename(finalPath)}.${this.createTempId()}.part`,
    )
    const controller = new AbortController()
    const operation = this.performDownload(
      request,
      finalPath,
      tempPath,
      selection.saveTarget ?? { kind: 'missing' },
      controller,
    )
    this.activeControllers.add(controller)
    this.activeDownloads.add(operation)
    try {
      return await operation
    } finally {
      this.activeControllers.delete(controller)
      this.activeDownloads.delete(operation)
      this.activeFinalPaths.delete(finalPathKey)
    }
  }

  private async showSaveDialog(
    request: BackendDownloadRequest,
    requestedWindow: unknown,
    route: string,
  ): Promise<{ canceled: boolean; filePath?: string }> {
    const window = prepareDialogWindow(requestedWindow, this.options.window)
    const state = windowStateLabel(window)
    this.logger('ARTIFACT_SAVE_DIALOG_PARENT', `route=${route} ${state}`)
    this.logger('ARTIFACT_SAVE_DIALOG_OPENED', `route=${route} file=${request.suggestedName}`)
    let defaultPath = request.suggestedName
    if (request.apiPath.startsWith('/api/terminal/sftp/') && this.options.downloadsDirectory) {
      const remembered = await this.options.uiPreferenceStore?.get('console.sftp-download-directory')
      let directory = this.options.downloadsDirectory()
      if (typeof remembered === 'string') {
        try {
          const normalized = normalizeAbsolutePath(remembered)
          if ((await stat(normalized)).isDirectory()) {
            await access(normalized, constants.W_OK)
            directory = normalized
          }
        } catch { /* Invalid old choices fall back to system Downloads. */ }
      }
      defaultPath = resolve(directory, request.suggestedName)
    }
    return this.options.dialog.showSaveDialog(window, {
      defaultPath,
      ...(request.filters ? { filters: request.filters } : {}),
    })
  }

  async shutdown(): Promise<void> {
    this.shuttingDown = true
    for (const controller of this.activeControllers) controller.abort()
    await Promise.allSettled([...this.activeDownloads])
  }

  private async performDownload(
    request: BackendDownloadRequest,
    finalPath: string,
    tempPath: string,
    expectedTarget: SaveTargetSnapshot,
    controller: AbortController,
  ): Promise<BackendDownloadResult> {
    const route = downloadRouteCategory(request.apiPath)
    let finalPathCommitted = false
    let tempCreated = false
    let backupCreated = false
    const backupPath = resolve(
      dirname(finalPath),
      `.${basename(finalPath)}.${this.createTempId()}.backup`,
    )
    try {
      await assertSaveTargetUnchanged(finalPath, expectedTarget)
      const switchHistoryReport = route === 'v2_switch_history_report'
      const exclusive=this.options.exclusivePublication||switchHistoryReport||(route==='v2_fit_ap_inventory'||route==='v2_rail_base_data'||route==='v2_wireless_observations'||route==='v2_mesh_result_raw'||route==='v2_local_mesh_raw'||route==='v2_persisted_task_raw'||route==='v2_syslog_history_raw'||route==='v2_syslog_fact_raw'||route==='v2_switch_optical_history_export')
      if(exclusive&&expectedTarget.kind!=='missing')
        throw new DownloadFailure('SAVE_TARGET_CHANGED','证据导出不覆盖已有文件，请选择新文件名。')
      const runtime = this.options.backend.getRuntimeInfo()
      const url = managedBackendUrl(runtime, request)
      const response = await this.fetchImpl(url, {
        headers: { [DESKTOP_SESSION_HEADER]: runtime.apiToken, "Accept-Encoding": "identity" },
        redirect: 'error',
        signal: controller.signal,
      })
      if (response.status === 404) {
        throw new DownloadFailure('ARTIFACT_NOT_FOUND', '导出文件已失效，请重新导出。')
      }
      if (!response.ok) {
        throw new DownloadFailure(
          'BACKEND_DOWNLOAD_FAILED',
          `下载服务返回 HTTP ${response.status}，请稍后重试。`,
        )
      }
      if (!response.body) {
        throw new DownloadFailure('BACKEND_DOWNLOAD_FAILED', '下载服务未返回文件内容。')
      }
      let exactSize: number | undefined
      let nativePayloadSha:string|undefined
      try {
        exactSize = resolveContentLength(response, request.expectedSizeBytes)
        if(this.options.exclusivePublication&&response.headers.get('cache-control')!=='no-store')
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','原生证据响应范围未确认。')
        if (route === 'v2_local_mesh_report') {
          const mime = validateArtifactFileName(request.suggestedName) === '.zip' ? 'application/zip' : 'application/json'
          if (response.headers.get('cache-control') !== 'no-store' || !response.headers.has('content-length')
            || exactSize === undefined || exactSize < 1 || exactSize > 100 * 1024 * 1024
            || response.headers.get('x-content-sha256') !== request.expectedSha256
            || response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== mime) {
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', 'MESH 分析报告长度、摘要或格式未核实。')
          }
        }
        if (route === 'v2_local_mesh_raw') {
          const mime = validateArtifactFileName(request.suggestedName) === '.gz' ? 'application/gzip' : 'application/octet-stream'
          if (response.headers.get('cache-control') !== 'no-store' || !response.headers.has('content-length')
            || response.headers.get('x-content-sha256') !== request.expectedSha256
            || response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== mime) {
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', 'MESH 原始日志长度、摘要或格式未核实。')
          }
        }
        if (route === 'v2_vehicle_quality_export' && (
          response.headers.get('cache-control') !== 'no-store' || !response.headers.has('content-length')
          || response.headers.get('x-content-sha256') !== request.expectedSha256
          || response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )) throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '车辆探测报告长度、摘要或格式未确认。')
        if(route==='v2_mesh_result_raw'){
          const receipt=response.headers.get('x-netconsole-raw-receipt-sha256')
          nativePayloadSha=response.headers.get('x-netconsole-raw-payload-sha256')??undefined
          if(response.headers.get('cache-control')!=='no-store'||exactSize===undefined||exactSize<1||exactSize>4*1024*1024||
            !receipt||receipt!==request.query?.receipt_sha256||!nativePayloadSha||!/^[a-f0-9]{64}$/.test(nativePayloadSha)||
            response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/octet-stream')
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','本次 MESH 原始响应收据、长度或格式未确认。')
        }
        if(route==='v2_collection_raw'||route==='v2_persisted_task_raw'){
          const receipt=response.headers.get('x-netconsole-raw-receipt-sha256')
          nativePayloadSha=response.headers.get('x-netconsole-raw-payload-sha256')??undefined
          if(exactSize===undefined||exactSize>4*1024*1024||(route==='v2_persisted_task_raw'&&exactSize<1)||!receipt||!nativePayloadSha||!(/^[a-f0-9]{64}$/).test(receipt)||!(/^[a-f0-9]{64}$/).test(nativePayloadSha)
              ||(route==='v2_persisted_task_raw'&&(receipt!==request.query?.receipt_sha256||response.headers.get('cache-control')!=='no-store'))
              ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!==(route==='v2_persisted_task_raw'?'application/octet-stream':'text/plain'))
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','Raw 原始证据摘要、长度或格式未确认。')
        }
        if(route==='v2_heartbeat_history_raw'){
          const receipt=response.headers.get('x-netconsole-raw-receipt-sha256')
          nativePayloadSha=response.headers.get('x-netconsole-raw-payload-sha256')??undefined
          if(response.headers.get('cache-control')!=='no-store'||exactSize===undefined||exactSize<1||exactSize>4*1024*1024
              ||!receipt||!(/^[a-f0-9]{64}$/).test(receipt)||!nativePayloadSha||!(/^[a-f0-9]{64}$/).test(nativePayloadSha)
              ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/octet-stream')
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','Heartbeat Raw 收据、摘要、长度或格式未确认。')
        }
        if(route==='v2_syslog_history_raw'){
          nativePayloadSha=response.headers.get('x-netconsole-raw-payload-sha256')??undefined
          if(response.headers.get('cache-control')!=='no-store'||exactSize===undefined||exactSize<1||exactSize>4*1024*1024
              ||!nativePayloadSha||nativePayloadSha!==request.query?.raw_sha256||!/^[a-f0-9]{64}$/.test(nativePayloadSha)
              ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/octet-stream')
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','Syslog Raw 鏀舵嵁銆佹憳瑕併€侀暱搴︽垨鏍煎紡鏈‘璁ゃ€?')
        }
        if(route==='v2_syslog_fact_raw'){
          nativePayloadSha=response.headers.get('x-netconsole-raw-payload-sha256')??undefined
          if(response.headers.get('cache-control')!=='no-store'||!response.headers.has('content-length')
              ||exactSize===undefined||exactSize>65535
              ||!nativePayloadSha||nativePayloadSha!==request.query?.raw_sha256||!/^[a-f0-9]{64}$/.test(nativePayloadSha)
              ||response.headers.get('x-netconsole-raw-receipt-sha256')!==request.query?.segment_receipt_sha256
              ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/octet-stream')
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','Syslog 单条原始报文证据、长度或格式未确认。')
        }
        if(route==='v2_device_import_template'&&(!response.headers.has('content-length')||exactSize===undefined||exactSize>65536
          ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','设备模板长度或格式未核实。')
        if(route==='v2_unattended_history'&&this.options.exclusivePublication&&(exactSize===undefined||exactSize>64*1024*1024
            ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/json'))
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','历史证据长度或格式未确认。')
        if(route==='v2_trackside_ap'&&(!response.headers.has('content-length')||exactSize===undefined||exactSize>16*1024*1024
          ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','轨旁 AP 工作簿长度或格式未核实。')
        if(route==='v2_fit_ap_inventory' &&(!response.headers.has('content-length')||exactSize===undefined||exactSize>8*1024*1024
          ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','FIT-AP 工作簿长度或格式未核实。')
        if(route==='v2_switch_optical_history_export'){
          nativePayloadSha=response.headers.get('x-netconsole-switch-optical-page-sha256')??undefined
          if(response.headers.get('cache-control')!=='no-store'||!response.headers.has('content-length')||exactSize===undefined||exactSize<1||exactSize>256*1024
            ||!nativePayloadSha||!/^[a-f0-9]{64}$/.test(nativePayloadSha)
            ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/json')
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','交换机光功率历史导出长度、摘要或格式未核实。')
        }
        if (switchHistoryReport) {
          nativePayloadSha = response.headers.get('x-content-sha256') ?? undefined
          if (response.headers.get('cache-control') !== 'no-store' || !response.headers.has('content-length')
            || exactSize === undefined || exactSize < 1 || exactSize > 16 * 1024 * 1024
            || !nativePayloadSha || !/^[a-f0-9]{64}$/.test(nativePayloadSha)
            || response.headers.get('x-netconsole-raw-receipt-sha256') !== request.query?.receipt_sha256
            || response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'application/json') {
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '交换机历史 JSON 的回执、长度、摘要或格式未核实。')
          }
        }
        if(route==='v2_wireless_observations'){
          nativePayloadSha=response.headers.get('x-netconsole-wireless-sha256')??undefined
          if(!response.headers.has('content-length')||exactSize===undefined||exactSize>2*1024*1024
            ||!nativePayloadSha||!/^[a-f0-9]{64}$/.test(nativePayloadSha)
            ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!==(request.query?.format==='csv'?'text/csv':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
            throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','无线观测文件摘要、长度或格式未核实。')
        }
        if (route==='v2_rail_base_data' && (!response.headers.has('content-length')||exactSize===undefined||exactSize>8*1024*1024
          ||response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='text/csv'))
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','轨交基础资料文件长度或格式未能核实。')
        if (route === 'v2_device_archive' && (
          !response.headers.has('content-length') || exactSize === undefined || exactSize > 16 * 1024 * 1024
          || response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'text/csv'
        )) {
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '设备档案文件长度或格式未能核实。')
        }
        if ((route === 'v2_wmesh_event' || route === 'v2_mesh_observations') && (
          !response.headers.has('content-length') || exactSize === undefined || exactSize > 32 * 1024 * 1024
          || response.headers.get('content-type')?.split(';',1)[0].trim().toLowerCase() !== 'application/json'
        )) throw new DownloadFailure('FILE_INTEGRITY_MISMATCH','事件导出文件长度或格式未能核实。')

      } catch (cause) {
        await response.body.cancel().catch(() => undefined)
        throw cause
      }
      this.logger('ARTIFACT_DOWNLOAD_STARTED', `route=${route} file=${basename(finalPath)}`)
      const downloaded = await streamResponseToFile(response.body, tempPath, exactSize, () => { tempCreated = true })
      validateDownloadedFile(downloaded, request)
      if (nativePayloadSha && downloaded.sha256 !== nativePayloadSha) {
        const message = switchHistoryReport ? '交换机历史 JSON 内容摘要不符。'
          : route === 'v2_wireless_observations' ? '无线观测文件摘要不符。'
          : route === 'v2_switch_optical_history_export' ? '交换机光功率历史摘要不符。'
          : 'Raw 原始数据摘要不符。'
        throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', message)
      }
      this.logger('ARTIFACT_DOWNLOAD_VERIFIED', `route=${route} file=${basename(finalPath)} size=${downloaded.sizeBytes}`)
      await assertSaveTargetUnchanged(finalPath, expectedTarget)
      // A completed stream is no longer listening to the fetch abort signal.
      // Close/switch may have won while hashing or checking the destination;
      // do not initiate publication after cancellation. Once a publication
      // syscall has started, shutdown waits for its truthful final result.
      if (this.shuttingDown || controller.signal.aborted)
        throw new DownloadFailure('DESKTOP_SHUTTING_DOWN','桌面正在退出，未保存历史证据。')
      if(exclusive) {
        // Same-directory hardlink is CREATE_NEW; an intervening file is
        // preserved even when created after the native save dialog.
        await link(tempPath,finalPath)
        await verifyCommittedFile(finalPath,downloaded,this.options.statImpl??stat)
        await rm(tempPath)
        tempCreated=false
      } else {
        if (expectedTarget.kind === 'file') {
          await rename(finalPath, backupPath)
          backupCreated = true
        }
        await rename(tempPath, finalPath)
        tempCreated = false
        finalPathCommitted = true
        await verifyCommittedFile(finalPath, downloaded, this.options.statImpl ?? stat)
      }
      if (backupCreated) {
        await rm(backupPath, { force: true })
        backupCreated = false
      }
      const capabilityId = isOpenableArtifactFileName(basename(finalPath))
        ? this.options.pathRegistry.grantCapability(finalPath)
        : undefined
      this.logger('ARTIFACT_LOCAL_FILE_COMMITTED', `route=${route} file=${basename(finalPath)} size=${downloaded.sizeBytes}`)
      this.logger('ELECTRON_BACKEND_DOWNLOAD_SAVED', `route=${route}`)
      return {
        status: 'saved',
        ...(capabilityId ? { capabilityId } : {}),
        fileName: basename(finalPath),
        directoryLabel: '用户选择的目录',
        sizeBytes: downloaded.sizeBytes,
        sha256: downloaded.sha256,
      }
    } catch (cause) {
      // Never remove an unrelated pre-existing path if CREATE_NEW failed.
      if (tempCreated) await rm(tempPath, { force: true }).catch(() => undefined)
      if (finalPathCommitted) await rm(finalPath, { force: true }).catch(() => undefined)
      if (backupCreated) {
        await rename(backupPath, finalPath).catch(() => undefined)
      }
      this.logger(
        'ARTIFACT_SAVE_FAILED',
        `route=${route} file=${basename(finalPath)} error_code=${downloadErrorCode(cause)}`,
      )
      this.logger(
        'ELECTRON_BACKEND_DOWNLOAD_FAILED',
        `route=${route} error=${downloadErrorCode(cause)}`,
      )
      return downloadFailureResult(cause)
    }
  }
}

function managedBackendUrl(
  runtime: BackendRuntimeInfo,
  request: BackendDownloadRequest,
): string {
  let base: URL
  try {
    base = new URL(runtime.baseUrl)
  } catch {
    throw new Error('invalid backend URL')
  }
  if (
    base.protocol !== 'http:'
    || base.hostname !== '127.0.0.1'
    || !base.port
    || base.username
    || base.password
    || base.pathname !== '/'
    || base.search
    || base.hash
  ) {
    throw new Error('untrusted backend URL')
  }
  if (
    runtime.apiToken
    && (
      containsSecret(request.apiPath, runtime.apiToken)
      || Object.values(request.query ?? {}).some((value) => containsSecret(value, runtime.apiToken))
    )
  ) {
    throw new Error('runtime token is not allowed in URL')
  }
  const url = new URL(buildBackendRequestPath(request), `${base.origin}/`)
  if (url.origin !== base.origin) throw new Error('backend URL origin mismatch')
  return url.toString()
}

interface DownloadedFileIntegrity {
  sizeBytes: number
  sha256: string
}

interface DialogParentWindow {
  id?: unknown
  isDestroyed?: () => boolean
  isMinimized?: () => boolean
  isVisible?: () => boolean
  isFocused?: () => boolean
  restore?: () => void
  show?: () => void
  focus?: () => void
}

function prepareDialogWindow(requestedWindow: unknown, fallbackWindow: unknown): unknown {
  const candidate = isUsableDialogWindow(requestedWindow)
    ? requestedWindow as DialogParentWindow
    : isUsableDialogWindow(fallbackWindow)
      ? fallbackWindow as DialogParentWindow
      : requestedWindow
  if (!isUsableDialogWindow(candidate)) return candidate
  if (candidate.isMinimized?.()) candidate.restore?.()
  if (!candidate.isVisible?.()) candidate.show?.()
  candidate.focus?.()
  return candidate
}

function isUsableDialogWindow(value: unknown): value is DialogParentWindow {
  return Boolean(value)
    && typeof value === 'object'
    && !(value as DialogParentWindow).isDestroyed?.()
}

function windowStateLabel(value: unknown): string {
  if (!isUsableDialogWindow(value)) return 'window_id=unknown visible=unknown focused=unknown minimized=unknown'
  const window = value as DialogParentWindow
  const id = typeof window.id === 'number' || typeof window.id === 'string' ? window.id : 'unknown'
  return [
    `window_id=${id}`,
    `visible=${Boolean(window.isVisible?.())}`,
    `focused=${Boolean(window.isFocused?.())}`,
    `minimized=${Boolean(window.isMinimized?.())}`,
  ].join(' ')
}

async function streamResponseToFile(
  body: ReadableStream<Uint8Array>,
  tempPath: string,
  exactSize: number | undefined,
  onTempCreated: () => void,
): Promise<DownloadedFileIntegrity> {
  const reader = body.getReader()
  const digest = createHash('sha256')
  let handle: Awaited<ReturnType<typeof open>> | undefined
  let sizeBytes = 0
  try {
    handle = await open(tempPath, 'wx')
    onTempCreated()
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) break
      if (chunk.value.byteLength) {
        const nextSize = sizeBytes + chunk.value.byteLength
        if (!Number.isSafeInteger(nextSize) || (exactSize !== undefined && nextSize > exactSize)) {
          throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '文件完整性校验失败，请重新下载。')
        }
        await handle.writeFile(chunk.value)
        digest.update(chunk.value)
        sizeBytes = nextSize
      }
    }
    if (exactSize !== undefined && sizeBytes !== exactSize) {
      throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '文件完整性校验失败，请重新下载。')
    }
    await handle.sync()
    return { sizeBytes, sha256: digest.digest('hex') }
  } catch (cause) {
    await reader.cancel().catch(() => undefined)
    throw cause
  } finally {
    reader.releaseLock()
    await handle?.close()
  }
}

async function verifyCommittedFile(
  finalPath: string,
  downloaded: DownloadedFileIntegrity,
  statImpl: (path: string) => Promise<{ isFile(): boolean; size: number }>,
): Promise<void> {
  const committed = await statImpl(finalPath)
  if (!committed.isFile() || committed.size !== downloaded.sizeBytes) {
    throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '文件完整性校验失败，请重新下载。')
  }
}

function resolveContentLength(response: Response, expectedSizeBytes?: number): number | undefined {
  // Fetch may decode a transport Content-Encoding before returning body
  // chunks. The managed download requested identity bytes, so do not claim an
  // encoded Content-Length matches the different decoded stream.
  const encoding = response.headers.get('content-encoding')
  if (response.status === 206 || response.headers.has('content-range')
    || (encoding !== null && encoding.toLowerCase() !== 'identity')) {
    throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '文件完整性校验失败，请重新下载。')
  }
  const header = response.headers.get('content-length')
  if (header === null) return expectedSizeBytes
  const declaredSize = Number(header)
  if (!/^[0-9]+$/.test(header) || !Number.isSafeInteger(declaredSize) || declaredSize < 0
    || (expectedSizeBytes !== undefined && declaredSize !== expectedSizeBytes)) {
    throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '文件完整性校验失败，请重新下载。')
  }
  return declaredSize
}

function validateDownloadedFile(
  downloaded: DownloadedFileIntegrity,
  request: BackendDownloadRequest,
): void {
  if (request.expectedSizeBytes === undefined || request.expectedSha256 === undefined) return
  if (
    downloaded.sizeBytes !== request.expectedSizeBytes
    || downloaded.sha256 !== request.expectedSha256
  ) {
    throw new DownloadFailure('FILE_INTEGRITY_MISMATCH', '文件完整性校验失败，请重新下载。')
  }
}

class DownloadFailure extends Error {
  constructor(
    readonly code: BackendDownloadErrorCode,
    message: string,
  ) {
    super(message)
    this.name = 'DownloadFailure'
  }
}

function failedResult(
  errorCode: BackendDownloadErrorCode,
  error: string,
): BackendDownloadResult {
  return { status: 'failed', errorCode, error }
}

function downloadFailureResult(cause: unknown): BackendDownloadResult {
  if (cause instanceof DownloadFailure) return failedResult(cause.code, cause.message)
  if (cause instanceof SaveTargetChangedError) return failedResult(cause.code, cause.message)
  const code = nodeErrorCode(cause)
  if (code === 'ENOSPC') return failedResult('DISK_FULL', '磁盘空间不足，无法保存导出文件。')
  if (code === 'EACCES' || code === 'EPERM' || code === 'EROFS') {
    return failedResult('PATH_NOT_WRITABLE', '无法写入所选目录，请选择其他目录。')
  }
  return failedResult('BACKEND_DOWNLOAD_FAILED', '文件下载失败，请重试。')
}

function nodeErrorCode(cause: unknown): string {
  return cause instanceof Error && 'code' in cause
    ? String((cause as Error & { code?: unknown }).code || '')
    : ''
}

function downloadErrorCode(cause: unknown): string {
  if (cause instanceof DownloadFailure) return cause.code
  const code = nodeErrorCode(cause)
  if (code) return code
  if (cause instanceof Error) {
    if (cause.name === 'AbortError') return 'ABORTED'
    if (/^HTTP \d{3}$/.test(cause.message)) return cause.message.replace(' ', '_')
    if (/backend URL|backend is not ready/i.test(cause.message)) return 'BACKEND_UNAVAILABLE'
  }
  return 'STREAM_OR_FILE_ERROR'
}

function downloadRouteCategory(apiPath: string): string {
  if (apiPath === '/api/v2/integer/catalog/devices/batch-create/template') return 'v2_device_import_template'
  if (apiPath.startsWith('/api/device-management/')) return 'device_management'
  if (apiPath.startsWith('/api/file-management/')) return 'file_management'
  if (apiPath.startsWith('/api/config-collection/')) return 'config_collection'
  if (apiPath.startsWith('/api/rail-transit/mesh-analysis/')) return 'mesh_analysis'
  if (v2LocalMeshReportDownloadPath.test(apiPath)) return 'v2_local_mesh_report'
  if (v2LocalMeshRawDownloadPath.test(apiPath)) return 'v2_local_mesh_raw'
  if (v2VehicleQualityExportPath.test(apiPath)) return 'v2_vehicle_quality_export'
  if (v2SwitchHistoryReportDownloadPath.test(apiPath)) return 'v2_switch_history_report'
  if (/^\/api\/v2\/integer\/tasks\/history\/[1-9][0-9]{0,18}\/raw$/.test(apiPath)) return 'v2_persisted_task_raw'
  if (/^\/api\/v2\/integer\/quick-ping\/history\/[1-9][0-9]{0,18}\/raw$/.test(apiPath)) return 'v2_persisted_task_raw'
  if (/^\/api\/v2\/integer\/collection-history\/[1-9][0-9]{0,18}\/raw$/.test(apiPath)) return 'v2_collection_raw'
  if (apiPath === '/api/v2/integer/heartbeat/history') return 'v2_heartbeat_history_raw'
  if (apiPath === '/api/v2/integer/syslog/history/raw') return 'v2_syslog_history_raw'
  if (apiPath === '/api/v2/integer/history-index/syslog-facts') return 'v2_syslog_fact_raw'
  if (v2MrAcRawDownloadPath.test(apiPath)) return 'v2_mesh_result_raw'
  if (apiPath === '/api/v2/integer/catalog/trackside-ap/export') return 'v2_trackside_ap'
  if (apiPath === '/api/v2/integer/catalog/switch-port-inventory/optical-history/export') return 'v2_switch_optical_history_export'
  if (apiPath === '/api/v2/integer/catalog/fit-ap-inventory/export' || apiPath === '/api/v2/integer/catalog/ac-fit-ap-resources/export') return 'v2_fit_ap_inventory'
  if (apiPath === '/api/v2/integer/catalog/device-archive/export') return 'v2_device_archive'
  if (apiPath === '/api/v2/integer/local-diagnostic/wireless-export') return 'v2_wireless_observations'
  if (apiPath === '/api/v2/integer/catalog/rail-base-data/export') return 'v2_rail_base_data'
  if (apiPath === '/api/v2/integer/unattended/history/export') return 'v2_unattended_history'
  if (apiPath === '/api/v2/integer/history-index/wmesh-event-export' || apiPath === '/api/v2/integer/history-index/syslog-unassociated-export') return 'v2_wmesh_event'
  if (apiPath === '/api/v2/integer/history-index/mesh-observation-export') return 'v2_mesh_observations'
  return 'api'
}

function containsSecret(value: string, secret: string): boolean {
  if (value.includes(secret)) return true
  try {
    return decodeURIComponent(value).includes(secret)
  } catch {
    return false
  }
}

function targetPathKey(value: string): string {
  return process.platform === 'win32' ? value.toLowerCase() : value
}
