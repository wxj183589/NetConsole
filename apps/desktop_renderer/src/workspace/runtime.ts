import type { NativeActionResult, WorkspaceWindowOpenRequest } from '../../../desktop_electron/src/shared/bridge'

import { sanitizeWorkspaceTitle, WORKSPACE_MAX_TITLE_LENGTH } from './route-identity'

export const WORKSPACE_TITLE_EVENT = 'netconsole:workspace-title'

export interface WorkspaceWindowTitleContext {
  dataRoot: string
  runtimeMode: string
}

let titleContext: WorkspaceWindowTitleContext = { dataRoot: '', runtimeMode: '' }
let currentPageTitle = 'NetConsole'

export async function openWorkspaceWindow(
  routeFullPath: string,
  title: string,
  transfer?: Pick<WorkspaceWindowOpenRequest, 'tabId' | 'detach' | 'fromWindowId'>,
): Promise<NativeActionResult> {
  if (window.netconsoleDesktop?.openWorkspaceWindow) {
    return window.netconsoleDesktop.openWorkspaceWindow({
      routeFullPath,
      title: sanitizeWorkspaceTitle(title),
      ...transfer,
    })
  }
  const opened = window.open(routeFullPath, '_blank', 'noopener,noreferrer')
  return opened
    ? { success: true }
    : { success: false, error: '浏览器阻止了新窗口，请允许本站打开弹窗。' }
}

export function updateDesktopWorkspaceTitle(title: string): void {
  currentPageTitle = sanitizeWorkspaceTitle(title)
  window.netconsoleDesktop?.setWorkspaceWindowTitle?.(composeWorkspaceWindowTitle(currentPageTitle))
}

export function setWorkspaceWindowTitleContext(dataRoot: string, runtimeMode: string): void {
  titleContext = {
    dataRoot: String(dataRoot || '').trim(),
    runtimeMode: String(runtimeMode || '').trim(),
  }
  updateDesktopWorkspaceTitle(currentPageTitle)
}

export function getWorkspaceWindowTitleContext(): WorkspaceWindowTitleContext {
  return { ...titleContext }
}

export function composeWorkspaceWindowTitle(
  pageTitle: string,
  context: WorkspaceWindowTitleContext = titleContext,
): string {
  const base = sanitizeWorkspaceTitle(pageTitle) || 'NetConsole'
  const brandedPageTitle = base === 'Dashboard' || base === '运维工作台'
    ? 'NetConsole'
    : base.endsWith(' - NetConsole') ? base : `${base} - NetConsole`
  const dataRoot = String(context.dataRoot || '').trim()
  const runtimeMode = String(context.runtimeMode || '').trim()
  if (!dataRoot || !runtimeMode) return brandedPageTitle.slice(0, WORKSPACE_MAX_TITLE_LENGTH)
  const contextSuffix = ` | 当前数据根：${dataRoot} | 运行模式：${runtimeMode}`
  return `${brandedPageTitle}${contextSuffix}`.slice(0, WORKSPACE_MAX_TITLE_LENGTH)
}

export function requestWorkspaceTabTitle(title: string): void {
  window.dispatchEvent(new CustomEvent(WORKSPACE_TITLE_EVENT, {
    detail: sanitizeWorkspaceTitle(title),
  }))
}
