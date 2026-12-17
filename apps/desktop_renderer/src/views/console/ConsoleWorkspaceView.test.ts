// @vitest-environment happy-dom
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { closeTerminalSession, createTemporaryFitApSession, type TerminalSession, type TerminalSessionConnection } from '../../api/terminal'
import { setActiveSiteContext } from '../../stores/siteContext'
import source from './ConsoleWorkspaceView.vue?raw'
import terminalPaneSource from './TerminalPane.vue?raw'
import { useConsoleWorkspace } from './useConsoleWorkspace'
import workspaceSource from './useConsoleWorkspace.ts?raw'

vi.mock('../../api/deviceManagement', () => ({ listDevices: vi.fn(async () => ({ items: [] })) }))
vi.mock('../../api/terminal', () => ({
  closeTerminalSession: vi.fn(),
  createTemporaryFitApSession: vi.fn(),
  listTerminalSessions: vi.fn(async () => ({ items: [] })),
  listTerminalHistory: vi.fn(async () => ({ items: [] })),
  listTerminalProfiles: vi.fn(async () => ({ profiles: [], folders: [] })),
  getTerminalSettings: vi.fn(async () => null),
  getTerminalHighlightRules: vi.fn(async () => []),
}))
vi.mock('element-plus', () => ({ ElMessage: { error: vi.fn(), warning: vi.fn() }, ElMessageBox: {} }))

let wrapper: VueWrapper | undefined
let activeRouter: ReturnType<typeof createRouter> | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  activeRouter = undefined
  vi.clearAllMocks()
})

async function mountWorkspace(initialPath = '/console') {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ name: 'device-console', path: '/console', component: { render: () => null } }] })
  activeRouter = router
  await router.push(initialPath)
  let workspace!: ReturnType<typeof useConsoleWorkspace>
  wrapper = mount(defineComponent({
    setup() {
      workspace = useConsoleWorkspace()
      return () => h('div')
    },
  }), { global: { plugins: [router] } })
  await flushPromises()
  return workspace
}

function session(id: string, state: TerminalSession['state'] = 'CONNECTED'): TerminalSession {
  return { session_id: id, state } as TerminalSession
}

describe('ConsoleWorkspaceView responsive toolbar', () => {
  it('keeps all terminal actions reachable at the minimum desktop width', () => {
    expect(source).toContain('overflow-x: auto;')
    expect(source).toContain('white-space: nowrap;')
  })

  it('removes only the requested toolbar entries and keeps the operational actions', () => {
    const toolbar = source.slice(source.indexOf('<header class="console-toolbar">'), source.indexOf('</header>'))
    for (const removed of ['新建会话', '清屏', '搜索终端', '上一个', '下一个', '新建文件夹']) {
      expect(toolbar).not.toContain(removed)
    }
    for (const retained of ['快速连接', '会话操作', '重连', '分屏', '会话日志', 'SFTP', '文件管理', '会话记录', '导出', '终端设置']) {
      expect(toolbar).toContain(retained)
    }
    expect(source).toContain('@click="createProfileFolder"')
    expect(terminalPaneSource).toContain('清屏并清除回滚缓冲区')
  })

  it('preserves physical Backspace intent through console sync and keeps tabs pale green', () => {
    expect(terminalPaneSource).toContain('terminal.onKey')
    expect(terminalPaneSource).toContain("input_key: inputKey")
    expect(source).toContain('event.inputKey')
    expect(source).toContain('color: var(--nc-text-code-success)')
  })

  it('makes the active tab and focused split pane visually unambiguous', () => {
    expect(source).toContain('background: color-mix(in srgb, var(--nc-primary) 18%, var(--nc-bg-code-header))')
    expect(source).toContain('box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--nc-primary) 38%, transparent)')
    expect(source).toContain('.terminal-grid__pane.is-focused .terminal-pane__header')
  })

  it('uses a stable paste task identity instead of Vue proxy identity', () => {
    expect(terminalPaneSource).toContain('activePasteTaskId.value !== pasteTaskId')
    expect(terminalPaneSource).toContain('activePasteTaskId.value === pasteTaskId')
    expect(terminalPaneSource).toContain('@click="cancelPaste"')
    expect(terminalPaneSource).not.toContain('pasteProgress.value !== progress')
    expect(terminalPaneSource).not.toContain('pasteProgress.value === progress')
  })

  it('opens a registered device passed from device management exactly once', () => {
    expect(workspaceSource).toContain("query.device_uuid")
    expect(workspaceSource).toContain('openRequestedDevice(requestedDeviceUuid')
    expect(workspaceSource).toContain('tab.session.device_uuid === normalizedUuid')
    expect(workspaceSource).toContain('selectTab(existing.id)')
    expect(workspaceSource).not.toContain("router.replace({ name: 'device-console'")
    expect(workspaceSource).toContain("normalizedSiteId !== activeSiteContext.value?.siteId")
  })
})

describe('Console workspace sessions', () => {
  it('consumes a temporary FIT-AP route request once and does not reopen it on remount', async () => {
    vi.mocked(createTemporaryFitApSession).mockResolvedValue({
      session: { ...session('temporary-session'), temporary: true, temporary_target_id: 'ap-1' },
      ticket: 'ticket-temp',
      ticket_expires_at_ms: Date.now() + 60_000,
    })
    await mountWorkspace('/console?temporary_fit_ap=1&fit_ap_ac_id=ac-1&fit_ap_id=ap-1&temporary_fit_ap_reopen=token-1')

    expect(createTemporaryFitApSession).toHaveBeenCalledOnce()
    expect(activeRouter?.currentRoute.value.query.temporary_fit_ap_consumed).toBe('1')
    expect(activeRouter?.currentRoute.value.query.temporary_fit_ap_reopen).toBeUndefined()

    wrapper?.unmount()
    wrapper = undefined
    await mountWorkspace('/console?temporary_fit_ap=1&fit_ap_ac_id=ac-1&fit_ap_id=ap-1&temporary_fit_ap_consumed=1')
    expect(createTemporaryFitApSession).toHaveBeenCalledOnce()
  })

  it('closes a late temporary FIT-AP session after the user closes the target during connect', async () => {
    let resolveCreated!: (value: TerminalSessionConnection) => void
    vi.mocked(createTemporaryFitApSession).mockReturnValue(new Promise((resolve) => { resolveCreated = resolve }))
    const workspace = await mountWorkspace('/console?temporary_fit_ap=1&fit_ap_ac_id=ac-1&fit_ap_id=ap-1&temporary_fit_ap_reopen=token-2')

    workspace.addTerminalTab({
      session: { ...session('manual-temp'), temporary: true, temporary_target_id: 'ap-1' },
      ticket: 'manual-ticket',
    })
    vi.mocked(closeTerminalSession).mockResolvedValueOnce(session('manual-temp', 'CLOSED'))
    await workspace.closeTab('manual-temp')
    resolveCreated({
      session: { ...session('late-temp'), temporary: true, temporary_target_id: 'ap-1' },
      ticket: 'late-ticket',
      ticket_expires_at_ms: Date.now() + 60_000,
    })
    await flushPromises()

    expect(closeTerminalSession).toHaveBeenCalledWith('late-temp')
    expect(workspace.tabs.value.some((tab) => tab.id === 'late-temp')).toBe(false)
  })

  it('selects an existing device session instead of creating another one', async () => {
    setActiveSiteContext({ site_id: 'site-a' })
    const workspace = await mountWorkspace()
    workspace.addTerminalTab({ session: { ...session('device-session'), device_uuid: 'device-a' }, ticket: 'ticket-a' })
    workspace.addTerminalTab({ session: { ...session('other-session'), device_uuid: 'device-b' }, ticket: 'ticket-b' })

    await workspace.openRequestedDevice('device-a', 'site-a')

    expect(workspace.activeTabId.value).toBe('device-session')
    expect(workspace.tabs.value).toHaveLength(2)
  })

  it('keeps the selected pane visible while closing a background tab', async () => {
    const workspace = await mountWorkspace()
    for (const id of ['first', 'background', 'focused']) workspace.addTerminalTab({ session: session(id), ticket: id })
    vi.mocked(closeTerminalSession).mockResolvedValueOnce(session('background', 'CLOSED'))

    await workspace.closeTab('background')

    expect(workspace.tabs.value.map(tab => tab.id)).toEqual(['first', 'focused'])
    expect(workspace.activeTabId.value).toBe('focused')
    expect([...workspace.visibleTabIds.value]).toEqual(['focused'])
  })

  it('focuses either split pane without swapping its position', async () => {
    const workspace = await mountWorkspace()
    for (const id of ['one', 'two']) workspace.addTerminalTab({ session: session(id), ticket: id })
    workspace.setSplit('horizontal')
    workspace.selectTab('one')

    expect(workspace.paneClass('one')).toContain('is-secondary')
    expect(workspace.paneClass('one')).toContain('is-focused')
    expect(workspace.paneClass('two')).toContain('is-primary')

    workspace.updateSession('two', session('two', 'CLOSED'))
    expect(workspace.splitOrientation.value).toBe('none')
    expect([...workspace.visibleTabIds.value]).toEqual(['one'])
  })

  it('blocks duplicate closes until the backend reports a final state and retains unexpected disconnects', async () => {
    const workspace = await mountWorkspace()
    workspace.addTerminalTab({ session: session('closing'), ticket: 'a' })
    workspace.addTerminalTab({ session: session('network'), ticket: 'b' })
    vi.mocked(closeTerminalSession).mockResolvedValueOnce(session('closing', 'CLOSING'))

    await Promise.all([workspace.closeTab('closing'), workspace.closeTab('closing')])
    expect(closeTerminalSession).toHaveBeenCalledTimes(1)
    expect(workspace.closingTabIds.value.has('closing')).toBe(true)
    expect(workspace.tabs.value.map(tab => tab.id)).toEqual(['closing', 'network'])

    workspace.updateSession('closing', session('closing', 'CLOSED'))
    workspace.updateSession('network', session('network', 'DISCONNECTED'))
    expect(workspace.closingTabIds.value.size).toBe(0)
    expect(workspace.tabs.value.map(tab => tab.session.state)).toEqual(['DISCONNECTED'])
  })
})
