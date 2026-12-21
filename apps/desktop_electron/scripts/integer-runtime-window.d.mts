import type { BrowserWindowConstructorOptions } from 'electron'
import type { spawn } from 'node:child_process'

export const INTEGER_RUNTIME_FLAG: '--v2-integer-runtime'

export type IntegerRuntimeSiteId = string | number

export interface IntegerRuntimeSite {
  root: string
  site_id: IntegerRuntimeSiteId
  launch_id: string
}

export interface IntegerQuickPingScope {
  task_id: IntegerRuntimeSiteId
  session_id: IntegerRuntimeSiteId
  source_id: IntegerRuntimeSiteId
  generation_id: IntegerRuntimeSiteId
  device_id: IntegerRuntimeSiteId
  address_id: IntegerRuntimeSiteId
  role: 'PRIMARY' | 'BACKUP'
}

export interface IntegerQuickPingStatus {
  state: string
  samples: number
  sealed_receipts: number
  drain_unconfirmed: boolean
}

export interface IntegerQuickPingController {
  start(): Promise<IntegerQuickPingStatus>
  status(): Promise<IntegerQuickPingStatus>
  facts(): Promise<{ facts: Array<{ outcome: 'REPLY' | 'NO_REPLY'; rtt_ms: number | null }> }>
  stop(): Promise<IntegerQuickPingStatus>
}

export interface IntegerSyslogScope {
  run_id: IntegerRuntimeSiteId
  session_id: IntegerRuntimeSiteId
  stream_id: IntegerRuntimeSiteId
}

export interface IntegerSyslogStatus {
  state: 'READY' | 'RUNNING' | 'PARTIAL' | 'STOPPED' | 'UNAVAILABLE'
  port: number | null
  confirmed_facts: number
  observed_loss: boolean
}

export interface IntegerSyslogController {
  start(): Promise<IntegerSyslogStatus>
  status(): Promise<IntegerSyslogStatus>
  stop(): Promise<IntegerSyslogStatus>
}

export type IntegerHeartbeatScope = IntegerQuickPingScope

export interface IntegerHeartbeatStatus {
  state: string
  confirmed_facts: number
  sealed_receipts: number
  drain_unconfirmed: boolean
}

export interface IntegerHeartbeatController {
  start(): Promise<IntegerHeartbeatStatus>
  status(): Promise<IntegerHeartbeatStatus>
  facts(): Promise<{ facts: Array<{ outcome: 'REPLY' | 'TIMEOUT'; rtt_ms: number | null }> }>
  stop(): Promise<IntegerHeartbeatStatus>
}

export interface IntegerRuntimeArguments {
  siteRoot: string
  siteId: IntegerRuntimeSiteId
  launchId: string
  loggerRoot: string
  quickPingScope?: IntegerQuickPingScope
  syslogScope?: IntegerSyslogScope
  heartbeatScope?: IntegerHeartbeatScope
  pythonExecutable?: string
}

export interface IntegerRuntimeStaticSnapshot {
  kind: 'netconsole-v2-static-snapshot'
  schema: 1
  site_id: IntegerRuntimeSiteId
  records: Record<string, unknown>
  [key: string]: unknown
}

export interface IntegerRuntimeBrowserWindow {
  loadURL(url: string): Promise<unknown>
  isDestroyed?(): boolean
  destroy(): void
}

export type IntegerRuntimeBrowserWindowConstructor = new (
  options: BrowserWindowConstructorOptions,
) => IntegerRuntimeBrowserWindow

export type IntegerRuntimeFetch = typeof fetch
export type IntegerRuntimeSpawn = typeof spawn

export interface IntegerRuntimeRuntime {
  baseUrl: string
  port: number
  quickPing?: IntegerQuickPingController
  syslog?: IntegerSyslogController
  heartbeat?: IntegerHeartbeatController
  stop(): Promise<void>
}

export interface IntegerRuntimeLaunchOptions {
  pythonExecutable?: string
  sessionToken?: string
  integerSite?: IntegerRuntimeSite
  loggerRoot?: string
  quickPingScope?: IntegerQuickPingScope
  syslogScope?: IntegerSyslogScope
  heartbeatScope?: IntegerHeartbeatScope
  cwd?: string
  rendererOrigin?: string
  spawnImpl?: IntegerRuntimeSpawn
  fetchImpl?: IntegerRuntimeFetch
  timeoutMs?: number
}

export interface IntegerRuntimeSnapshotOptions {
  baseUrl?: string
  sessionToken?: string
  integerSite?: IntegerRuntimeSite
  fetchImpl?: IntegerRuntimeFetch
  timeoutMs?: number
}

export type IntegerRuntimeLauncher = (
  options: IntegerRuntimeLaunchOptions,
) => Promise<IntegerRuntimeRuntime>

export type IntegerRuntimeSnapshotReader = (
  options: IntegerRuntimeSnapshotOptions,
) => Promise<IntegerRuntimeStaticSnapshot>

export interface IntegerRuntimeBrowserWindowOptions {
  BrowserWindow: IntegerRuntimeBrowserWindowConstructor
  sessionToken: string
  integerSite: IntegerRuntimeSite
  loggerRoot: string
  quickPingScope?: IntegerQuickPingScope
  syslogScope?: IntegerSyslogScope
  heartbeatScope?: IntegerHeartbeatScope
  pythonExecutable: string
  cwd: string
  rendererOrigin?: string
  fetchImpl?: IntegerRuntimeFetch
  spawnImpl?: IntegerRuntimeSpawn
  timeoutMs?: number
  launchRuntime?: IntegerRuntimeLauncher
  readStaticSnapshot?: IntegerRuntimeSnapshotReader
  existingWindow?: IntegerRuntimeBrowserWindow
  rendererTarget?: string
  beforeLoad?: (runtime: IntegerRuntimeRuntime, window: IntegerRuntimeBrowserWindow, sessionToken: string) => void | Promise<void>
  waitForRendererReady?: () => void | Promise<void>
}

export interface IntegerRuntimeBrowserWindowSession {
  runtime: IntegerRuntimeRuntime
  snapshot?: IntegerRuntimeStaticSnapshot
  window: IntegerRuntimeBrowserWindow
  stop(): Promise<void>
}

export function parseIntegerRuntimeArguments(argv?: readonly string[]): IntegerRuntimeArguments

export function buildIntegerRuntimeSnapshotDocument(snapshot: object): string

export function buildIntegerRuntimeSnapshotUrl(snapshot: object): string

export function runIntegerRuntimeBrowserWindow(
  options: IntegerRuntimeBrowserWindowOptions,
): Promise<IntegerRuntimeBrowserWindowSession>
