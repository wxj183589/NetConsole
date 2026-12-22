import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { dirname, isAbsolute } from 'node:path'
import { setTimeout as pause } from 'node:timers/promises'

const flag = '--v2-persistent-catalog'
const productFlag = '--v2-product'
const profile = 'persistent-readonly'
const maxWireId = (1n << 63n) - 1n
const maxLine = 8192

export function selectCatalogDesktopEntry(argv, packaged) {
  const catalogFlags = argv.filter(value => value === flag || value.startsWith(flag + '='))
  const productFlags = argv.filter(value => value === productFlag || value.startsWith(productFlag + '='))
  if (!catalogFlags.length && !productFlags.length) return 'legacy'
  if (packaged || argv.includes('--v2-integer-runtime') || catalogFlags.length && productFlags.length) return 'blocked'
  if (productFlags.length) {
    return productFlags.length === 1 && productFlags[0] === productFlag && argv.at(-1) === productFlag
      ? 'product' : 'blocked'
  }
  return catalogFlags.length === 1 && catalogFlags[0] === flag && argv.at(-1) === flag
    ? 'catalog' : 'blocked'
}

export function dispatchCatalogDesktopEntry(argv, packaged, { legacy, catalog, product, blocked }) {
  const mode = selectCatalogDesktopEntry(argv, packaged)
  if (mode === 'legacy') return legacy()
  if (mode === 'blocked') return blocked()
  if (mode === 'product') return product()
  return catalog()
}

const fixedSourceApprovalKeys = new Set(['operatorDirectory', 'pythonExecutable', 'backendSourceRoot'])
const fixedPackagedApprovalKeys = new Set(['operatorDirectory', 'backendExecutable'])
const directApprovalKeys = new Set([
  'controlDirectory', 'controlVolumeId', 'controlFileId', 'siteId', 'pythonExecutable', 'backendSourceRoot',
])

export function validateCatalogApproval(approval) {
  const absolute = value => typeof value === 'string' && isAbsolute(value) && !value.includes('\0')
  if (!approval || typeof approval !== 'object' || Array.isArray(approval)) {
    throw new Error('Catalog activation unavailable')
  }
  const fixedSelection = Object.prototype.hasOwnProperty.call(approval, 'operatorDirectory')
  const packagedSelection = fixedSelection && Object.prototype.hasOwnProperty.call(approval, 'backendExecutable')
  const allowedKeys = packagedSelection
    ? fixedPackagedApprovalKeys
    : fixedSelection ? fixedSourceApprovalKeys : directApprovalKeys
  if (Reflect.ownKeys(approval).some(key => typeof key !== 'string' || !allowedKeys.has(key))) {
    throw new Error('Catalog approval contains unsupported capability')
  }
  if (packagedSelection) {
    if (!absolute(approval.backendExecutable)) throw new Error('Catalog packaged backend unavailable')
  } else if (!absolute(approval.pythonExecutable) || !absolute(approval.backendSourceRoot)) {
    throw new Error('Catalog activation unavailable')
  }
  if (fixedSelection) {
    if (!absolute(approval.operatorDirectory) || 'controlDirectory' in approval || 'siteId' in approval) {
      throw new Error('Catalog operator selection unavailable')
    }
  } else if (!absolute(approval.controlDirectory)
    || typeof approval.controlVolumeId !== 'string' || !/^[0-9a-f]{16}$/u.test(approval.controlVolumeId)
    || typeof approval.controlFileId !== 'string' || !/^[0-9a-f]{32}$/u.test(approval.controlFileId)
    || !canonicalSite(approval.siteId)) throw new Error('Catalog control location unavailable')
  return approval
}

function canonicalSite(siteId) {
  return typeof siteId === 'string' && /^[1-9][0-9]{0,18}$/u.test(siteId) && BigInt(siteId) <= maxWireId
}

function canonicalLaunchId(value) {
  return typeof value === 'string' && value.length === 32 && /^[0-9a-f]{32}$/u.test(value)
}

/** The launch ID is resolved only by this first-party child's private listener announcement. */
export function resolveCatalogListeningLaunchId(surface, requestedLaunchId, announcement) {
  if (!canonicalLaunchId(requestedLaunchId)) throw new Error('Invalid Catalog requested launch identity')
  if (surface === 'product') {
    // A protected one-use ticket may choose the effective identity. The
    // original random parent challenge binds this announcement to our own
    // spawn; it is not itself permission to collect. The child alone consumes
    // independent authority, then the exact effective ID must pass readiness.
    if (announcement?.requested_launch_id !== requestedLaunchId || !canonicalLaunchId(announcement?.launch_id)) {
      throw new Error('Invalid owned product launch handoff')
    }
    return announcement.launch_id
  }
  if (surface !== 'catalog' || Object.hasOwn(announcement ?? {}, 'requested_launch_id')
      || Object.hasOwn(announcement ?? {}, 'launch_id')) {
    throw new Error('Unexpected Catalog launch handoff')
  }
  return requestedLaunchId
}

async function readBoundBody(response) {
  const reader = response.body?.getReader()
  if (!reader) throw new Error('Catalog readiness missing')
  const parts = []
  let size = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > maxLine) throw new Error('Catalog readiness too large')
      parts.push(value)
    }
    return JSON.parse(Buffer.concat(parts).toString('utf8'))
  } finally { await reader.cancel().catch(() => undefined) }
}

export async function confirmCatalogReadiness({ port, token, launchId, siteId, signal }) {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid Catalog listener')
  const baseUrl = `http://127.0.0.1:${port}`
  const response = await fetch(baseUrl + '/api/v2/integer/ready', {
    redirect: 'error', signal,
    headers: { 'X-NetConsole-Session': token },
  })
  if (!response.ok || response.headers.get('cache-control') !== 'no-store') {
    throw new Error('Catalog readiness was not authenticated')
  }
  const ready = await readBoundBody(response)
  if (
    ready?.model !== 'netconsole-v2-integer' || ready?.schema_version !== 1
    || ready?.profile !== profile || ready?.status !== 'ready' || ready?.launch_id !== launchId
    || String(ready?.site_id) !== siteId
    || (BigInt(siteId) > BigInt(Number.MAX_SAFE_INTEGER) && typeof ready?.site_id !== 'string')
  ) throw new Error('Catalog readiness scope mismatch')
  return baseUrl
}

// This map is first-party code, not a module name or environment supplied
// by the operator receipt or renderer.
export function catalogChildInvocation(surface, parentEnv, packaged = false) {
  if (surface !== 'catalog' && surface !== 'product') throw new Error('Unapproved Catalog launch surface')
  const env = Object.fromEntries(Object.entries(parentEnv).filter(([key]) => /^SYSTEMROOT$|^WINDIR$/iu.test(key)))
  if (packaged) {
    if (surface !== 'product') throw new Error('Packaged Catalog launch surface is not approved')
    env.NETCONSOLE_RUNTIME_MODE = 'desktop-packaged'
    return { args: ['--v2-product-child'], env }
  }
  if (surface === 'product') env.NETCONSOLE_RUNTIME_MODE = 'desktop-development'
  const module = surface === 'product'
    ? 'netconsole.backend.v2_persistent_product_child'
    : 'netconsole.backend.v2_persistent_catalog_child'
  return { args: ['-B', '-m', module], env }
}

/** Keep native ownership on timeout; a subsequent check observes, never resends shutdown. */
export function createCatalogChildShutdown(child, { confirmedClosed, timeoutMs = 6500 }) {
  let requested = false
  let result
  let pending
  child.once('close', (code, signal) => {
    result = { code, signal }
    pending?.settle(result)
  })

  function waitForExit() {
    if (result) return Promise.resolve(result)
    if (pending) return pending.promise
    let resolve
    const promise = new Promise(done => { resolve = done })
    const settle = value => {
      clearTimeout(timer)
      pending = undefined
      resolve(value)
    }
    const timer = setTimeout(() => settle(undefined), timeoutMs)
    pending = { promise, settle }
    return promise
  }

  async function close(requireClosedEvent) {
    if (!requested) {
      requested = true
      // EOF is part of the owned control protocol. Never terminate the child
      // to manufacture a successful drain; collectors may still own resources.
      if (!result) {
        try { child.stdin.end('{"command":"shutdown"}\n') } catch { /* Still wait for the native close proof. */ }
      }
    }
    const settled = await waitForExit()
    if (!settled || (requireClosedEvent && (
      settled.code !== 0 || settled.signal !== null || !confirmedClosed()
    ))) throw new Error('Catalog child close unconfirmed')
  }

  return {
    close: () => close(true),
    // Only a failed launch whose renderer authority was never handed out
    // can use a process-exit proof without a collector drain event.
    closeUnpresented: () => close(false),
    requested: () => requested,
  }
}

export async function launchApprovedCatalog(approved, { timeoutMs = 6000, requestedSiteId, surface = 'catalog' } = {}) {
  const validated = validateCatalogApproval(approved)
  const fixedSelection = Object.prototype.hasOwnProperty.call(validated, 'operatorDirectory')
  const packagedSelection = Object.prototype.hasOwnProperty.call(validated, 'backendExecutable')
  if ((surface !== 'catalog' && surface !== 'product') || (surface === 'product' && !fixedSelection)) {
    throw new Error('Unapproved Catalog launch surface')
  }
  if (requestedSiteId !== undefined && (!fixedSelection || !canonicalSite(requestedSiteId))) {
    throw new Error('Unapproved Catalog selection key')
  }
  let siteChoices = []
  let exportDirectory
  let importSiteId
  let siteId = fixedSelection ? undefined : validated.siteId
  const requestedLaunchId = randomBytes(16).toString('hex')
  let launchId = surface === 'catalog' ? requestedLaunchId : undefined
  const token = randomBytes(32).toString('base64url')
  const wireId = id => BigInt(id) <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(id) : id
  const selectionWire = fixedSelection ? {
    operator_directory: validated.operatorDirectory,
    ...(requestedSiteId === undefined ? {} : { requested_site_id: wireId(requestedSiteId) }),
  } : {
    control_directory: validated.controlDirectory, control_volume_id: validated.controlVolumeId,
    control_file_id: validated.controlFileId,
    site_id: wireId(validated.siteId),
  }
  // Only the fixed native Backend receives approved paths, via inherited
  // stdin. No repository/data selector, user profile or credential env reaches it.
  const executable = packagedSelection ? validated.backendExecutable : validated.pythonExecutable
  const workingDirectory = packagedSelection ? dirname(executable) : validated.backendSourceRoot
  const { args, env } = catalogChildInvocation(surface, process.env, packagedSelection)
  const child = spawn(executable, args, {
    ...(workingDirectory ? { cwd: workingDirectory } : {}),
    env, stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true,
  })
  let closedEvent = false
  let protocolFailure = false
  let childExited = false
  let announced
  let buffered = ''
  const shutdown = createCatalogChildShutdown(child, {
    confirmedClosed: () => closedEvent && !protocolFailure && buffered.length === 0,
  })
  let actionPending
  let actionUncertain = false
  function settleAction(status) {
    if (!actionPending) return
    const { timer, resolve } = actionPending
    actionPending = undefined
    clearTimeout(timer)
    resolve(status)
  }

  function runAction(action, args, timeout) {
    if (actionPending || actionUncertain || shutdown.requested() || childExited || protocolFailure || launchId === undefined) {
      return Promise.resolve('failed')
    }
    const requestId = randomBytes(16).toString('hex')
    return new Promise(resolve => {
      const timer = setTimeout(() => {
        actionUncertain = true
        settleAction('unconfirmed')
      }, timeout)
      timer.unref()
      actionPending = { requestId, timer, resolve, event: 'static-' + action }
      child.stdin.write(JSON.stringify({
        command: action + '-static', request_id: requestId, launch_id: launchId, site_id: wireId(siteId), ...args,
      }) + '\n', error => {
        if (error) {
          actionUncertain = true
          settleAction('unconfirmed')
        }
      })
    })
  }
  const exportStaticSnapshot = filename => exportDirectory && typeof filename === 'string' && filename.length <= 101
    ? runAction('export', { filename }, 10000) : Promise.resolve('failed')
  const importStaticSnapshot = () => importSiteId ? runAction('import', {}, 30000) : Promise.resolve('failed')
  child.once('error', () => { protocolFailure = true })
  child.stdin.on('error', () => { protocolFailure = true })
  child.stdout.on('error', () => { protocolFailure = true })
  child.stdout.setEncoding('utf8')
  child.stdout.on('data', chunk => {
    if (protocolFailure) return
    buffered += chunk
    if (buffered.length > maxLine) { protocolFailure = true; return }
    let newline
    while ((newline = buffered.indexOf('\n')) >= 0) {
      const line = buffered.slice(0, newline)
      buffered = buffered.slice(newline + 1)
      try {
        const msg = JSON.parse(line)
        if (msg?.event === 'listening' && Number.isInteger(msg.port) && announced === undefined
          && (fixedSelection ? canonicalSite(msg.site_id) : msg.site_id === undefined)) {
          launchId = resolveCatalogListeningLaunchId(surface, requestedLaunchId, msg)
          announced = msg.port
          if (fixedSelection) {
            siteId = msg.site_id
            const choices = msg.site_choices ?? [siteId]
            if (requestedSiteId !== undefined && siteId !== requestedSiteId
                || !Array.isArray(choices) || choices.length < 1 || choices.length > 9
                || !choices.every(canonicalSite) || !choices.includes(siteId)
                || new Set(choices).size !== choices.length) throw new Error('Invalid owned Catalog roster')
            siteChoices = choices
            if (msg.export_directory !== undefined) {
              if (typeof msg.export_directory !== 'string' || !isAbsolute(msg.export_directory)
                  || msg.export_directory.includes('\0') || msg.export_directory.length > 2048) {
                throw new Error('Invalid approved Static export folder')
              }
              exportDirectory = msg.export_directory
            }
            if (msg.import_site_id !== undefined) {
              if (!canonicalSite(msg.import_site_id) || choices.includes(msg.import_site_id)) {
                throw new Error('Invalid approved Static import target')
              }
              importSiteId = msg.import_site_id
            }
          }
        } else if (['static-export', 'static-import'].includes(msg?.event)) {
          const success = msg.event === 'static-export' ? 'saved' : 'imported'
          if (actionPending && msg.event === actionPending.event && msg.request_id === actionPending.requestId
              && [success, 'exists', 'failed'].includes(msg.status)) settleAction(msg.status)
          else if (!actionUncertain) protocolFailure = true
        } else if (msg?.event === 'closed' && shutdown.requested() && !closedEvent
            && Object.keys(msg).length === 1) closedEvent = true
        else protocolFailure = true
      } catch { protocolFailure = true }
    }
  })
  child.once('exit', () => {
    childExited = true
    if (actionPending) actionUncertain = true
    settleAction('unconfirmed')
  })
  try {
    child.stdin.write(JSON.stringify({
      schema: 1, profile, ...selectionWire, session_token: token, launch_id: requestedLaunchId,
    }) + '\n')
    const deadline = AbortSignal.timeout(timeoutMs)
    while (!deadline.aborted && !protocolFailure && !childExited) {
      if (announced !== undefined && siteId !== undefined && launchId !== undefined) {
        try {
          const baseUrl = await confirmCatalogReadiness({ port: announced, token, launchId, siteId, signal: deadline })
          if (!protocolFailure && !childExited) return Object.freeze({
            baseUrl, launchId, siteId, token, siteChoices: Object.freeze([...siteChoices]),
            ...(exportDirectory ? { exportDirectory, exportStaticSnapshot } : {}),
            ...(importSiteId ? { importSiteId, importStaticSnapshot } : {}), close: shutdown.close,
          })
        } catch (error) {
          // Connection refusal may just be a not-yet-listening owned child.
          // Any actual unauthenticated/wrong-scope response is a failure.
          if (!(error instanceof TypeError) || error.cause?.code !== 'ECONNREFUSED') throw error
        }
      }
      await pause(35)
    }
    throw new Error('Catalog child did not become ready')
  } catch {
    let childClosed = false
    // No renderer/session authority was returned; only exact process exit
    // proves this failed candidate safe to retire. Retain its waiter on timeout.
    try { await shutdown.closeUnpresented(); childClosed = true } catch { /* No force-kill or new owner. */ }
    throw Object.assign(new Error('Persistent V2 Catalog start unconfirmed'), {
      childClosed, ...(!childClosed ? { retryClose: shutdown.closeUnpresented } : {}),
    })
  }
}
