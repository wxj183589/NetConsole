<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { FitAddon } from '@xterm/addon-fit'
import { SearchAddon } from '@xterm/addon-search'
import { Terminal } from '@xterm/xterm'
import { ElMessage, ElMessageBox } from 'element-plus'
import '@xterm/xterm/css/xterm.css'

import { terminalBufferSnapshot } from './nativeTerminalSnapshot'
import { getPlatformAdapter } from '../../platform/runtime'
import { readNativeTerminal, sendNativeTerminal, resizeNativeTerminal, saveNativeTerminalBuffer, type NativeTerminalScope, type NativeTerminalViewSession } from '../../api/v2NativeTerminal'
import { t } from '../../i18n/runtime'

import {
  issueTerminalTicket,
  terminalWebSocketUrl,
  type TerminalHighlightRule,
  type TerminalSession,
  type TerminalSettings,
  getTerminalHighlightRules,
  replaceTerminalHighlightRules,
} from '../../api/terminal'
import NcContextMenu from '../../components/NcContextMenu.vue'
import TerminalPasteDialog from './TerminalPasteDialog.vue'
import {
  describeTerminalPaste,
  extractTerminalUrl,
  isMultilinePaste,
  quotePastedLines,
  terminalPasteLines,
  terminalPasteRemainder,
} from './terminalContextActions'

type TerminalInputKey = '' | 'Backspace'

const props = defineProps<{
  session: TerminalSession | NativeTerminalViewSession
  nativeScope?: NativeTerminalScope
  ticket?: string
  active?: boolean
  focused?: boolean
  closing?: boolean
  workspaceVisible?: boolean
  settings?: TerminalSettings | null
  highlightRules?: TerminalHighlightRule[]
  syncInput?: boolean
}>()

const emit = defineEmits<{
  session: [value: TerminalSession]
  notice: [message: string]
  connection: [connected: boolean]
  input: [data: string, inputKey?: TerminalInputKey]
  synchronizedPaste: [text: string]
}>()

const host = ref<HTMLElement | null>(null)
const connected = ref(false)
let receivingSynchronizedPaste = false
const connectionMessage = ref('正在建立终端通道…')
let terminal: Terminal | null = null
let fitAddon: FitAddon | null = null
let searchAddon: SearchAddon | null = null
let socket: WebSocket | null = null
let nativePoll: AbortController | undefined
let nativeWrite: Promise<void> = Promise.resolve()
let queuedNativeWrites=0
let nativeWriteFailed=false
const savingNativeBuffer=ref(false)
const isNative = () => !!props.nativeScope && 'session_handle' in props.session
const legacySession = () => 'session_id' in props.session ? props.session : undefined
const sessionId = () => isNative() && 'session_handle' in props.session ? String(props.session.session_handle) : legacySession()?.session_id || ''
const activeChannel = () => isNative() ? nativePoll : socket
const channelOpen = () => isNative() ? connected.value && !nativeWriteFailed : socket?.readyState===WebSocket.OPEN

let resizeObserver: ResizeObserver | null = null
let disposed = false
let initialTicket = props.ticket || ''
let reconnectAttempts = 0
let reconnectTimer: ReturnType<typeof setTimeout> | null = null
let lastDimensions = ''
let opening = false
let pendingInputKey: TerminalInputKey = ''
const contextMenu = ref<{ left: number; top: number; selectedText: string; url: string } | null>(null)
const findVisible = ref(false)
const findQuery = ref('')
const findCaseSensitive = ref(false)
const localHighlightRules = ref<TerminalHighlightRule[]>([])
const terminalEnded = () => props.closing || ['CLOSING', 'CLOSED', 'FAILED', 'CANCELLED', 'DISCONNECTED', 'DRAIN_UNCONFIRMED'].includes(props.session.state)
const mayFocus = () => props.focused !== false && props.active !== false && props.workspaceVisible !== false

interface TerminalContextAction {
  id: string
  label: string
  shortcut?: string
  needsSelection?: boolean
  needsUrl?: boolean
  needsConnection?: boolean
}

const contextActions = computed<TerminalContextAction[]>(() => [
  { id: 'copy', label: t('console.context.copy', '复制'), shortcut: 'Ctrl+Shift+C', needsSelection: true },
  { id: 'paste', label: t('console.context.paste', '粘贴'), shortcut: 'Ctrl+Shift+V', needsConnection: true },
  { id: 'copy-paste', label: t('console.context.copy_paste', '复制并粘贴'), needsSelection: true, needsConnection: true },
  { id: 'quoted-paste', label: t('console.context.quoted_paste', '粘贴为引用'), needsConnection: true },
  { id: 'open-url', label: t('console.context.open_url', '打开链接'), needsUrl: true },
  ...(!isNative() ? [{ id: 'add-keyword', label: t('console.context.add_keyword', '添加关键词'), needsSelection: true }] : []),
  { id: 'find', label: t('console.context.find', '查找'), shortcut: 'Ctrl+F' },
  { id: 'select-all', label: t('console.context.select_all', '全选'), shortcut: 'Ctrl+Shift+A' },
  { id: 'print', label: t('console.context.print', '打印选中内容'), needsSelection: true },
  { id: 'clear-scrollback', label: t('console.context.clear_scrollback', '清除回滚缓冲区') },
  { id: 'clear-screen', label: t('console.context.clear_screen', '清屏') },
  { id: 'clear-all', label: t('console.context.clear_all', '清屏并清除回滚缓冲区') },
])

function openContextMenu(event: MouseEvent): void {
  event.preventDefault()
  event.stopPropagation()
  const selectedText = terminal?.getSelection() || ''
  const line = terminal?.buffer.active.getLine(terminal.buffer.active.baseY + terminal.buffer.active.cursorY)?.translateToString(true) || ''
  const { clientX: left, clientY: top } = event
  contextMenu.value = {
    left,
    top,
    selectedText,
    url: extractTerminalUrl(selectedText || line),
  }
}

function contextActionDisabled(action: TerminalContextAction): boolean {
  if (!contextMenu.value) return true
  if (action.needsSelection && !contextMenu.value.selectedText) return true
  if (action.needsUrl && !contextMenu.value.url) return true
  if (action.needsConnection && (!connected.value || terminalEnded())) return true
  return false
}

async function copyText(text: string): Promise<boolean> {
  const result = await getPlatformAdapter().writeClipboardText(text)
  if (!result.success) {
    ElMessage.error(result.error || '无法写入系统剪贴板')
    return false
  }
  return true
}

async function readClipboard(): Promise<string | null> {
  const result = await getPlatformAdapter().readClipboardText()
  if (!result.success) {
    ElMessage.error(result.error || '无法读取系统剪贴板')
    return null
  }
  return result.text
}

const pendingPaste = ref<{ text: string; send: (text: string) => void }>()
let pasteSending = false
const pasteProgress = ref<{ sent: number; total: number; currentLine: number }>()
let pasteTaskSequence = 0
const activePasteTaskId = ref<number>()
let latestGeneration: number | undefined
let latestConnectionState: string | undefined
const usableTransport = () => !latestConnectionState || latestConnectionState === 'CONNECTED'
const pasteTarget = computed(() => [
  "deviceName" in props.session ? props.session.deviceName : props.session.device_name, legacySession()?.session_name || "",
  props.session.address, props.session.protocol,
].filter(Boolean).join(' · '))

type PasteFailureKind = 'FAILED' | 'CANCELLED' | 'DELIVERY_UNKNOWN'

const pasteFailure = ref<{
  line: number
  total: number
  remainingText: string
  reason: string
  kind: PasteFailureKind
}>()

async function deliverPaste(text: string, requireFocus: boolean, firstLineNumber = 1): Promise<void> {
  if (!terminal || pasteSending || terminalEnded() || !channelOpen() || !usableTransport()) return
  const target = terminal
  const connection = activeChannel()
  const capturedId = sessionId()
  const generation = latestGeneration
  const pasteTaskId = ++pasteTaskSequence
  pasteSending = true
  const synchronized = !requireFocus
  const lines = terminalPasteLines(text, firstLineNumber)
  const total = lines.at(-1)?.lineNumber || firstLineNumber
  const progress = lines.length > 1
    ? { sent: firstLineNumber - 1, total, currentLine: lines[0]?.lineNumber || firstLineNumber }
    : undefined
  const fail = (index: number, reason: string, kind: PasteFailureKind = 'FAILED') => {
    const line = lines[index]
    pasteFailure.value = {
      line: line?.lineNumber || firstLineNumber + index,
      total,
      remainingText: terminalPasteRemainder(lines, index),
      reason,
      kind,
    }
  }
  const stateFailureReason = () => {
    if (disposed) return '终端已关闭，剩余命令未发送'
    if (sessionId() !== capturedId) return '会话已切换，剩余命令未发送'
    if (activeChannel() !== connection || !usableTransport() || terminalEnded()) return '终端连接已变化，剩余命令未发送'
    if (generation !== latestGeneration) return '终端代次已变化，剩余命令未发送'
    if (requireFocus && !mayFocus()) return '终端焦点或目标已变化，剩余命令未发送'
    if (synchronized && !props.syncInput) return '同步目标已变化，剩余命令未发送'
    return '终端状态已变化，剩余命令未发送'
  }
  pasteFailure.value = undefined
  try {
    const interval = describeTerminalPaste(text).hasConfigCommand ? 200 : 30
    if (progress) {
      activePasteTaskId.value = pasteTaskId
      pasteProgress.value = progress
    }
    for (const [index, line] of lines.entries()) {
      if (disposed || activeChannel() !== connection || target !== terminal || generation !== latestGeneration
        || sessionId() !== capturedId || !usableTransport() || terminalEnded()
        || (requireFocus && !mayFocus()) || (synchronized && !props.syncInput)) {
        fail(index, stateFailureReason())
        return
      }
      if (progress && activePasteTaskId.value !== pasteTaskId) {
        fail(index, '用户已停止发送，剩余命令未发送', 'CANCELLED')
        return
      }
      if (progress && pasteProgress.value) pasteProgress.value.currentLine = line.lineNumber
      receivingSynchronizedPaste = true
      try {
        if (isNative()) await queueNativeInput(line.payload, "")
        else target.paste(line.payload)
      } catch (error) {
        fail(index, error instanceof Error ? `${error.message}；投递结果未知，重试可能重复` : '终端写入异常；投递结果未知，重试可能重复', 'DELIVERY_UNKNOWN')
        return
      } finally {
        receivingSynchronizedPaste = false
      }
      if (progress && activePasteTaskId.value === pasteTaskId && pasteProgress.value) {
        pasteProgress.value.sent = line.lineNumber
      }
      if (index < lines.length - 1) await new Promise(resolve => setTimeout(resolve, interval))
    }
  } finally {
    if (activePasteTaskId.value === pasteTaskId) {
      activePasteTaskId.value = undefined
      pasteProgress.value = undefined
    }
    pasteSending = false
  }
}

function cancelPaste(): void {
  activePasteTaskId.value = undefined
  pasteProgress.value = undefined
}

function retryFailedPaste(): void {
  const failure = pasteFailure.value
  if (!failure?.remainingText || !connected.value || terminalEnded() || !usableTransport()) return
  pasteFailure.value = undefined
  void pasteText(failure.remainingText, false, failure.line)
}

async function pasteText(text: string, quoted = false, firstLineNumber = 1): Promise<void> {
  if (!terminal || terminalEnded() || !connected.value || !usableTransport() || pendingPaste.value || pasteSending) return
  if (props.syncInput) {
    emit('synchronizedPaste', quoted ? quotePastedLines(text) : text)
    return
  }
  const id = sessionId()
  const connection = activeChannel()
  const generation = latestGeneration
  const send = (edited: string) => {
    if (disposed || sessionId() !== id || !mayFocus() || activeChannel() !== connection || generation !== latestGeneration) return
    void deliverPaste(quoted ? quotePastedLines(edited) : edited, true, firstLineNumber)
    terminal?.focus()
  }
  if (isMultilinePaste(text)) {
    pendingPaste.value = { text, send }
    return
  }
  send(text)
}

function confirmPaste(text: string): void {
  const pending = pendingPaste.value
  pendingPaste.value = undefined
  if (!pending) return
  pending.send(text)
}

function handleNativePaste(event: ClipboardEvent): void {
  event.preventDefault()
  event.stopImmediatePropagation()
  const text = event.clipboardData?.getData('text/plain')
  if (text) void pasteText(text)
}

function showFind(): void {
  findVisible.value = true
  contextMenu.value = null
  void nextTick(() => document.querySelector<HTMLInputElement>('.terminal-find input')?.focus())
}

function findNext(backwards = false): void {
  if (!findQuery.value) return
  const options = { caseSensitive: findCaseSensitive.value, incremental: true }
  const found = backwards
    ? searchAddon?.findPrevious(findQuery.value, options)
    : searchAddon?.findNext(findQuery.value, options)
  if (!found) ElMessage.info('未找到匹配内容')
}

function printSelection(text: string): void {
  const content = document.createElement('pre')
  content.className = 'nc-terminal-print-selection'
  content.textContent = text
  const style = document.createElement('style')
  style.textContent = `
    @media screen { .nc-terminal-print-selection { display: none !important; } }
    @media print {
      body > *:not(.nc-terminal-print-selection) { display: none !important; }
      body > .nc-terminal-print-selection {
        display: block !important;
        white-space: pre-wrap;
        overflow-wrap: anywhere;
        color: #000;
        background: #fff;
        font: 10pt/1.4 Consolas, monospace;
      }
    }
  `
  document.head.append(style)
  document.body.append(content)
  const cleanup = () => {
    content.remove()
    style.remove()
    window.removeEventListener('afterprint', cleanup)
  }
  window.addEventListener('afterprint', cleanup, { once: true })
  window.print()
  window.setTimeout(cleanup, 60_000)
}

async function addKeyword(text: string): Promise<void> {
  if (isNative()) return
  try {
    const { value } = await ElMessageBox.prompt('输入要高亮的关键词', '添加终端关键词', {
      inputValue: text.trim().split(/\s+/).slice(0, 1)[0],
      inputPattern: /\S/,
      inputErrorMessage: '关键词不能为空',
    })
    const current = await getTerminalHighlightRules()
    const rule: TerminalHighlightRule = {
      id: crypto.randomUUID(),
      pattern: value,
      match_type: 'TEXT',
      color: '#f5c451',
      enabled: true,
      source_row: current.rules.length + 1,
    }
    const next = [...current.rules, rule]
    await replaceTerminalHighlightRules(next)
    localHighlightRules.value = [...localHighlightRules.value, rule]
    ElMessage.success('关键词已添加并保存')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error instanceof Error ? error.message : '添加关键词失败')
  }
}

async function runContextAction(id: string): Promise<void> {
  const item = contextMenu.value
  if (!item) return
  contextMenu.value = null
  switch (id) {
    case 'copy':
      await copyText(item.selectedText)
      break
    case 'paste': {
      const text = await readClipboard()
      if (text !== null) await pasteText(text)
      break
    }
    case 'copy-paste':
      if (await copyText(item.selectedText)) await pasteText(item.selectedText)
      break
    case 'quoted-paste': {
      const text = await readClipboard()
      if (text !== null) await pasteText(text, true)
      break
    }
    case 'open-url': {
      try {
        const url = new URL(item.url)
        if (!['http:', 'https:'].includes(url.protocol)) throw new Error('只允许打开 HTTP 或 HTTPS 链接')
        const result = await getPlatformAdapter().openExternalUrl(url.href)
        if (!result.success) ElMessage.error(result.error || '无法打开链接')
      } catch (error) {
        ElMessage.error(error instanceof Error ? error.message : '链接无效')
      }
      break
    }
    case 'add-keyword':
      await addKeyword(item.selectedText)
      break
    case 'find':
      showFind()
      break
    case 'select-all':
      terminal?.selectAll()
      terminal?.focus()
      break
    case 'print':
      printSelection(item.selectedText)
      break
    case 'clear-scrollback':
      terminal?.write('\x1b[3J')
      break
    case 'clear-screen':
      terminal?.write('\x1b[2J\x1b[H')
      terminal?.focus()
      break
    case 'clear-all':
      terminal?.write('\x1b[3J')
      terminal?.write('\x1b[2J\x1b[H')
      terminal?.focus()
      break
  }
}

async function executeMenuFunction(id: 'find' | 'select-all' | 'clear-scrollback' | 'clear-screen' | 'clear-all'): Promise<void> {
  const selectedText = terminal?.getSelection() || ''
  const line = terminal?.buffer.active.getLine(terminal.buffer.active.baseY + terminal.buffer.active.cursorY)?.translateToString(true) || ''
  contextMenu.value = { left: 0, top: 0, selectedText, url: extractTerminalUrl(selectedText || line) }
  await runContextAction(id)
}

function handleTerminalKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    contextMenu.value = null
    findVisible.value = false
    return
  }
  if (event.shiftKey && event.key === 'F10') {
    event.preventDefault()
    const rect = host.value?.getBoundingClientRect()
    if (rect) openContextMenu(new MouseEvent('contextmenu', { clientX: rect.left + 12, clientY: rect.top + 12 }))
    return
  }
  if (!event.ctrlKey && event.shiftKey && event.key === 'Insert') {
    event.preventDefault()
    void readClipboard().then(async (text) => {
      if (text !== null) await pasteText(text)
    })
    return
  }
  if (!event.ctrlKey || event.altKey) return
  const key = event.key.toLowerCase()
  if (key === 'f' && !event.shiftKey) {
    event.preventDefault()
    showFind()
  } else if (key === 'c' && event.shiftKey && terminal?.hasSelection()) {
    event.preventDefault()
    void copyText(terminal.getSelection())
  } else if (key === 'v' && event.shiftKey) {
    event.preventDefault()
    void readClipboard().then(async (text) => {
      if (text !== null) await pasteText(text)
    })
  } else if (key === 'a' && event.shiftKey) {
    event.preventDefault()
    terminal?.selectAll()
  } else if (event.key === 'Insert' && terminal?.hasSelection()) {
    event.preventDefault()
    void copyText(terminal.getSelection())
  }
}

async function saveCurrentBuffer() {
  const scope=props.nativeScope,session=props.session
  if(!scope||!('session_handle' in session)||!terminal||!connected.value||terminalEnded()
    ||props.active===false||props.workspaceVisible===false||savingNativeBuffer.value)return
  const snapshot=terminalBufferSnapshot(terminal.buffer.active)
  if(!snapshot.text.trim()){ElMessage.info('当前没有可保存的终端文本');return}
  savingNativeBuffer.value=true
  try{
    const result=await saveNativeTerminalBuffer(scope,session,snapshot)
    if(disposed||sessionId()!==String(session.session_handle))return
    if(result==='saved')ElMessage.success('当前终端缓冲文本已保存（非完整日志）')
    else if(result==='exists')ElMessage.warning('本机目标已存在，未覆盖，请选择新文件名')
    else if(result==='failed')ElMessage.error('终端缓冲文本保存未确认')
  }catch{if(!disposed)ElMessage.error('终端缓冲文本保存未确认')}
  finally{savingNativeBuffer.value=false}
}

function createTerminal(): void {
  if (!host.value || terminal) return
  terminal = new Terminal({
    cursorBlink: true,
    cursorStyle: 'block',
    convertEol: false,
    scrollback: 10_000,
    fontFamily: `${props.settings?.font_family || 'Consolas'}, Microsoft YaHei UI, monospace`,
    fontSize: props.settings?.font_size || 14,
    lineHeight: 1.24,
    theme: {
      background: props.settings?.background || '#0d1117',
      foreground: props.settings?.foreground || '#d7e0ea',
      cursor: props.settings?.cursor_color || '#55d6be',
      selectionBackground: '#2a4e68aa',
      black: '#0d1117',
      brightBlack: '#657384',
      green: '#55d6be',
      cyan: '#5bc0eb',
      yellow: '#f5c451',
      red: '#ff6b6b',
    },
  })
  fitAddon = new FitAddon()
  searchAddon = new SearchAddon()
  terminal.loadAddon(fitAddon)
  terminal.loadAddon(searchAddon)
  terminal.open(host.value)
  host.value.addEventListener('paste', handleNativePaste, true)
  host.value.addEventListener('contextmenu', openContextMenu)
  host.value.addEventListener('keydown', handleTerminalKeydown, true)
  terminal.writeln('\x1b[1;36mNetConsole Interactive Console\x1b[0m')
  terminal.onKey(({ domEvent }) => {
    pendingInputKey = domEvent.key === 'Backspace' ? 'Backspace' : ''
  })
  terminal.onData((data) => {
    const inputKey = pendingInputKey
    pendingInputKey = ''
    if (props.syncInput && !receivingSynchronizedPaste) emit('input', data, inputKey)
    else sendInput(data, inputKey)
  })
  terminal.onResize(({ cols, rows }) => {
    const dimensions = `${cols}:${rows}`
    if (channelOpen() && dimensions !== lastDimensions && props.workspaceVisible !== false) {
      if (isNative() && props.nativeScope) void resizeNativeTerminal(props.nativeScope, sessionId(), cols, rows).catch(()=>nativeFailure("终端窗口调整未确认"))
      else socket?.send(JSON.stringify({ type: 'resize', cols, rows }))
      lastDimensions = dimensions
    }
  })
  resizeObserver = new ResizeObserver(() => fit())
  resizeObserver.observe(host.value)
  fit()
}

function sendInput(data: string, inputKey: TerminalInputKey = ''): void {
  if (terminalEnded() || !usableTransport() || !channelOpen()) return
  if (isNative()) { void queueNativeInput(data,inputKey).catch(()=>undefined); return }
  socket?.send(JSON.stringify({
    type: 'input',
    data,
    connection_generation: latestGeneration,
    ...(inputKey ? { input_key: inputKey } : {}),
  }))
}

function receiveSynchronizedPaste(text: string): void {
  void deliverPaste(text, false)
}

function nativeFailure(message:string) {
  nativeWriteFailed=true
  connected.value=false
  connectionMessage.value=message
  nativePoll?.abort()
  emit('notice',message)
}

function queueNativeInput(data:string,inputKey:string):Promise<void> {
  const scope=props.nativeScope, handle=sessionId()
  if (!scope || nativeWriteFailed || !connected.value || queuedNativeWrites>=64) {
    nativeFailure('终端输入积压或连接不可用，未确认的输入不会自动重试')
    return Promise.reject(new Error('终端输入不可用'))
  }
  queuedNativeWrites+=1
  const task=nativeWrite.then(async()=>{
    if (disposed || nativeWriteFailed || handle!==sessionId()) throw new Error('终端连接已变化')
    await sendNativeTerminal(scope,handle,data,inputKey)
  })
  nativeWrite=task.catch(()=>{nativeFailure('终端输入投递未确认，请核对后再操作')}).finally(()=>{queuedNativeWrites-=1})
  return task
}

async function openNativeChannel():Promise<void> {
  const scope=props.nativeScope, handle=sessionId()
  if (!scope || disposed || nativePoll) return
  const control=nativePoll=new AbortController()
  connected.value=true
  connectionMessage.value='终端通道已连接'
  fit()
  if (mayFocus()) terminal?.focus()
  let sequence=0
  try {
    while (!disposed && !terminalEnded() && !control.signal.aborted) {
      const part=await readNativeTerminal(scope,handle,sequence,control.signal)
      if (disposed || control.signal.aborted || handle!==sessionId()) return
      if (part.data) terminal?.write(highlightOutput(part.data))
      sequence=part.sequence
      if (!part.data) await new Promise(resolve=>setTimeout(resolve,80))
    }
  } catch {
    if (!control.signal.aborted && !disposed && !terminalEnded()) nativeFailure('终端连接已断开或输出未确认')
  } finally {
    if (nativePoll===control) { nativePoll=undefined; connected.value=false }
  }
}

async function openSocket(): Promise<void> {
  if (isNative()) { await openNativeChannel(); return }
  if (disposed || opening || terminalEnded() || socket?.readyState === WebSocket.OPEN || socket?.readyState === WebSocket.CONNECTING) return
  opening = true
  try {
    const id = legacySession()?.session_id
    if (!id) return
    const ticket = initialTicket || (await issueTerminalTicket(id)).ticket
    initialTicket = ''
    if (disposed || terminalEnded()) return
    const connection = new WebSocket(terminalWebSocketUrl(id, ticket))
    socket = connection
    connectionMessage.value = '正在建立终端通道…'
    connection.addEventListener('open', () => {
      if (disposed || socket !== connection) return
      connected.value = true
      reconnectAttempts = 0
      lastDimensions = ''
      connectionMessage.value = '终端通道已连接'
      fit()
      if (mayFocus()) terminal?.focus()
    })
    connection.addEventListener('message', (event) => {
      if (disposed || socket !== connection) return
      const message = JSON.parse(String(event.data || '{}')) as Record<string, unknown>
      if (message.type === 'output' || message.type === 'local_echo' || message.type === 'backlog') {
        terminal?.write(highlightOutput(String(message.data || '')))
      }
      if ((message.type === 'snapshot' || message.type === 'state') && message.session) {
        const next = message.session as TerminalSession
        const previous = latestConnectionState
        const oldGeneration = latestGeneration
        latestGeneration = next.connection_generation
        latestConnectionState = next.connection_state
        if (oldGeneration !== latestGeneration || !usableTransport()) pendingPaste.value = undefined
        if (previous === 'RECONNECTING' && latestConnectionState === 'CONNECTED') {
          terminal?.writeln('\r\n[已重连，远端终端已重新建立]')
          lastDimensions = ''
          fit()
          if (terminal && connection.readyState === WebSocket.OPEN) {
            connection.send(JSON.stringify({ type: 'resize', cols: terminal.cols, rows: terminal.rows }))
          }
        }
        emit('session', next)
      }
      if (message.type === 'input_notice') emit('notice', String(message.message || ''))
      if (message.type === 'risk_warning') emit('notice', String(message.message || '检测到高危命令'))
      if (message.type === 'error') {
        connectionMessage.value = String(message.message || '终端通道发生错误')
      }
    })
    connection.addEventListener('close', () => {
      if (disposed || socket !== connection) return
      connected.value = false
      socket = null
      connectionMessage.value = '终端通道已断开，会话历史仍保留'
      if (!terminalEnded() && reconnectAttempts < 3) {
        reconnectAttempts += 1
        reconnectTimer = setTimeout(() => void openSocket(), reconnectAttempts * 800)
      }
    })
    connection.addEventListener('error', () => {
      if (!disposed && socket === connection) connectionMessage.value = '终端通道连接失败'
    })
  } catch (error) {
    if (!disposed) connectionMessage.value = error instanceof Error ? error.message : '终端通道连接失败'
  } finally {
    opening = false
  }
}

function fit(): void {
  const size = host.value?.getBoundingClientRect()
  if (props.workspaceVisible === false || props.active === false || !size?.width || !size.height) return
  nextTick(() => {
    try {
      fitAddon?.fit()
    } catch {
      // 页面隐藏或容器尺寸尚未稳定时等待下一次 ResizeObserver。
    }
  })
}

function clear(): void {
  terminal?.clear()
}

function focus(): void {
  terminal?.focus()
}

function closeFind(): void {
  findVisible.value = false
  terminal?.focus()
}

function search(query: string, backwards = false): boolean {
  if (!query) return false
  return backwards
    ? Boolean(searchAddon?.findPrevious(query, { caseSensitive: false, incremental: true }))
    : Boolean(searchAddon?.findNext(query, { caseSensitive: false, incremental: true }))
}

function highlightOutput(data: string): string {
  const rules = [...(props.highlightRules || []), ...localHighlightRules.value].filter((rule) => rule.enabled && rule.pattern)
  if (!rules.length || !data) return data
  return data.split(/(\x1b\[[0-?]*[ -/]*[@-~])/g).map((segment) => {
    if (!segment || segment.startsWith('\x1b[')) return segment
    const ranges: Array<{ start: number; end: number; color: string; order: number }> = []
    rules.forEach((rule, order) => {
      if (rule.match_type === 'REGEX') {
        try {
          const expression = new RegExp(rule.pattern, 'gi')
          let match: RegExpExecArray | null
          while ((match = expression.exec(segment)) !== null) {
            if (!match[0]) {
              expression.lastIndex += 1
              continue
            }
            ranges.push({ start: match.index, end: match.index + match[0].length, color: rule.color, order })
          }
        } catch {
          // 服务端保存时已校验；运行期遇到损坏规则时保持输出原样。
        }
      } else {
        const needle = rule.pattern.toLocaleLowerCase()
        const haystack = segment.toLocaleLowerCase()
        let start = 0
        while (needle && (start = haystack.indexOf(needle, start)) >= 0) {
          ranges.push({ start, end: start + needle.length, color: rule.color, order })
          start += needle.length
        }
      }
    })
    ranges.sort((left, right) => left.start - right.start || left.order - right.order || right.end - left.end)
    let cursor = 0
    let result = ''
    for (const range of ranges) {
      if (range.start < cursor) continue
      const rgb = range.color.slice(1).match(/.{2}/g)?.map((value) => Number.parseInt(value, 16)) || [255, 255, 255]
      result += segment.slice(cursor, range.start)
      result += `\x1b[38;2;${rgb[0]};${rgb[1]};${rgb[2]}m${segment.slice(range.start, range.end)}\x1b[39m`
      cursor = range.end
    }
    return result + segment.slice(cursor)
  }).join('')
}

watch(() => props.active, (active) => { if (active) fit() })
watch(mayFocus, (focused) => { if (focused) terminal?.focus() })

watch(() => props.settings, (value) => {
  if (!terminal || !value) return
  terminal.options.fontFamily = `${value.font_family}, Microsoft YaHei UI, monospace`
  terminal.options.fontSize = value.font_size
  terminal.options.theme = {
    ...terminal.options.theme,
    background: value.background,
    foreground: value.foreground,
    cursor: value.cursor_color,
  }
  fit()
}, { deep: true })

onMounted(() => {
  createTerminal()
  void openSocket()
})
watch(() => props.workspaceVisible, visible => {
  if (visible) fit()
  else contextMenu.value = null
})
watch(connected, (value) => emit('connection', value), { flush: 'sync' })

onBeforeUnmount(() => {
  disposed = true
  if (reconnectTimer) clearTimeout(reconnectTimer)
  host.value?.removeEventListener('contextmenu', openContextMenu)
  host.value?.removeEventListener('paste', handleNativePaste, true)
  host.value?.removeEventListener('keydown', handleTerminalKeydown, true)
  resizeObserver?.disconnect()
  nativePoll?.abort()
  socket?.close()
  terminal?.dispose()
  searchAddon = null
})

function inspect() {
  if (!import.meta.env.DEV || !terminal) return null
  const buffer = terminal.buffer.active
  return { lines: Array.from({ length: buffer.length }, (_, index) => buffer.getLine(index)?.translateToString(true) || ''), cursorX: buffer.cursorX, cursorY: buffer.cursorY, viewportY: buffer.viewportY, cols: terminal.cols, rows: terminal.rows, connected: connected.value }
}
defineExpose({ clear, fit, focus, search, inspect, executeMenuFunction, sendInput, receiveSynchronizedPaste })
</script>

<template>
  <div class="terminal-pane" :class="{'terminal-pane--native-save':isNative() && props.active!==false && props.workspaceVisible!==false}" :data-session-id="sessionId()">
    <div v-if="isNative() && props.active!==false && props.workspaceVisible!==false" class="terminal-buffer-actions">
      <button type="button" class="terminal-buffer-save"
        :disabled="!connected || terminalEnded() || savingNativeBuffer" @click="saveCurrentBuffer">保存当前缓冲文本</button>
    </div>
    <div ref="host" class="terminal-host" />
    <div v-if="pasteProgress" class="terminal-paste-progress" @pointerdown.prevent>
      <span role="status">{{ t('console.paste.sending', '正在发送粘贴内容') }} · 已完成 {{ pasteProgress.sent }}/{{ pasteProgress.total }} · 第 {{ pasteProgress.currentLine }} 行</span>
      <button type="button" @click="cancelPaste">{{ t('console.paste.stop', '停止发送') }}</button>
    </div>
    <div v-if="pasteFailure" class="terminal-paste-failure" role="alert" @pointerdown.stop>
      <span>第 {{ pasteFailure.line }}/{{ pasteFailure.total }} 行未发送：{{ pasteFailure.reason }}<template v-if="pasteFailure.kind === 'DELIVERY_UNKNOWN'">（请注意，重试可能重复发送）</template></span>
      <button type="button" :disabled="!connected || terminalEnded()" @click="retryFailedPaste">从失败行重新预览</button>
      <button type="button" @click="pasteFailure = undefined">关闭</button>
    </div>
    <div v-if="findVisible" class="terminal-find" @pointerdown.stop>
      <input v-model="findQuery" aria-label="查找终端内容" placeholder="查找" @keydown.enter.prevent="findNext(false)" />
      <label><input v-model="findCaseSensitive" type="checkbox" />Aa</label>
      <button type="button" aria-label="查找上一个" @click="findNext(true)">↑</button>
      <button type="button" aria-label="查找下一个" @click="findNext(false)">↓</button>
      <button type="button" aria-label="关闭查找" @click="closeFind">×</button>
    </div>
    <TerminalPasteDialog v-if="pendingPaste" :target="pasteTarget" :initial-text="pendingPaste.text"
      @confirm="confirmPaste" @cancel="pendingPaste = undefined" />
    <NcContextMenu
      v-if="contextMenu"
      class="terminal-context-menu"
      style="--nc-context-menu-min-width: 238px"
      label="终端操作" :x="contextMenu.left" :y="contextMenu.top" @dismiss="contextMenu = null"
    >
      <button
        v-for="action in contextActions"
        :key="action.id"
        class="terminal-context-menu__item"
        type="button"
        role="menuitem"
        :disabled="contextActionDisabled(action)"
        :title="action.label"
        @click="runContextAction(action.id)"
      >
        <span>{{ action.label }}</span><kbd v-if="action.shortcut">{{ action.shortcut }}</kbd>
      </button>
    </NcContextMenu>
    <div v-if="!connected || legacySession()?.connection_state === 'RECONNECTING' || legacySession()?.connection_state === 'AUTH_FAILED'" class="terminal-connection-overlay">
      <span class="terminal-connection-dot" />
      {{ legacySession()?.connection_state === 'RECONNECTING' ? '正在重新连接设备…' : legacySession()?.error_message || connectionMessage }}
    </div>
  </div>
</template>

<style scoped>
.terminal-pane--native-save {display:grid;grid-template-rows:auto minmax(0,1fr);}
.terminal-buffer-actions {display:flex;justify-content:flex-end;padding:3px 8px;background:var(--nc-bg-code-header);}
.terminal-buffer-save {background:var(--nc-bg-surface);color:var(--nc-text-primary);border:1px solid var(--nc-border);padding:3px 8px;}
.terminal-pane--native-save .terminal-paste-progress {top:40px;}
.terminal-pane {
  position: relative;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  background: var(--nc-bg-code);
}

.terminal-host {
  box-sizing: border-box;
  width: 100%;
  height: 100%;
  padding: 10px 8px 4px;
}

.terminal-paste-progress {
  position: absolute;
  top: 8px;
  right: 12px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px;
  background: var(--nc-bg-elevated);
  color: var(--nc-text-primary);
  border: 1px solid var(--nc-border);
  border-radius: 4px;
}

.terminal-paste-failure {
  position: absolute;
  top: 44px;
  right: 12px;
  z-index: 2;
  display: flex;
  max-width: min(620px, calc(100% - 24px));
  align-items: center;
  gap: 8px;
  padding: 7px 9px;
  color: var(--nc-danger);
  background: var(--nc-bg-elevated);
  border: 1px solid var(--nc-danger);
  border-radius: 4px;
}

.terminal-context-menu__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.terminal-context-menu__item > span {
  overflow: hidden;
  text-overflow: ellipsis;
}

.terminal-context-menu__item kbd {
  flex: none;
  color: var(--nc-text-code-muted);
  font-size: 11px;
}

.terminal-find {
  position: absolute;
  z-index: 5;
  top: 12px;
  right: 12px;
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 5px;
  border: 1px solid var(--nc-border);
  border-radius: 6px;
  background: var(--nc-bg-panel);
}

.terminal-find input:not([type='checkbox']) {
  width: 190px;
  padding: 5px 7px;
  border: 1px solid var(--nc-border);
  border-radius: 4px;
  color: var(--nc-text-primary);
  background: var(--nc-bg-code);
}

.terminal-find label {
  display: flex;
  align-items: center;
  gap: 3px;
  color: var(--nc-text-code-muted);
  font-size: 11px;
}

.terminal-find button {
  min-width: 26px;
  border: 0;
  color: var(--nc-text-primary);
  background: transparent;
  cursor: pointer;
}

.terminal-connection-overlay {
  position: absolute;
  top: 10px;
  right: 14px;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 9px;
  border: 1px solid var(--nc-border-code);
  border-radius: 999px;
  color: var(--nc-text-code-muted);
  background: var(--nc-bg-code-header);
  font-size: 12px;
  pointer-events: none;
}

.terminal-connection-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--nc-warning);
}
</style>
