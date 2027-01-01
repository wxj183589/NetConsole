import { spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { dirname, isAbsolute } from 'node:path'
import { isIP } from 'node:net'
import { setTimeout as pause } from 'node:timers/promises'
import { validateStaticImportPreview } from './persistent-catalog-import-action.mjs'

const flag = '--v2-persistent-catalog'
const productFlag = '--v2-product'
const profile = 'persistent-readonly'
const maxWireId = (1n << 63n) - 1n
const maxLine = 8192
const unknownBackendBuild = Object.freeze({ status: 'UNKNOWN' })

function readBackendBuildAnnouncement(value) {
  if (!value || typeof value !== 'object' || Object.keys(value).sort().join(',') !== 'commit,dirty,version') {
    return unknownBackendBuild
  }
  const { commit, dirty, version } = value
  if (typeof version !== 'string' || version.length > 64
    || !/^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/.test(version)
    || typeof commit !== 'string' || !/^[0-9a-f]{40}$/.test(commit) || commit === '0'.repeat(40)
    || typeof dirty !== 'boolean') return unknownBackendBuild
  return Object.freeze({ status: 'VERIFIED', buildId: version + '+' + commit + (dirty ? '-dirty' : ''), version, commit })
}

export function selectCatalogDesktopEntry(argv, packaged) {
  const catalogFlags = argv.filter(value => value === flag || value.startsWith(flag + '='))
  const productFlags = argv.filter(value => value === productFlag || value.startsWith(productFlag + '='))
  if (argv.some(value => value === '--v2-integer-runtime' || value.startsWith('--v2-integer-runtime='))) {
    return 'blocked'
  }
  const unknownFlags = argv.slice(1).filter(value => ![...catalogFlags, ...productFlags].includes(value))
  if (unknownFlags.length || (catalogFlags.length && productFlags.length)) return 'blocked'
  if (!catalogFlags.length && !productFlags.length) return 'product'
  if (packaged && catalogFlags.length) return 'blocked'
  if (productFlags.length) {
    return !packaged && productFlags.length === 1 && productFlags[0] === productFlag && argv.at(-1) === productFlag
      ? 'product' : 'blocked'
  }
  return catalogFlags.length === 1 && catalogFlags[0] === flag && argv.at(-1) === flag
    ? 'catalog' : 'blocked'
}

export function dispatchCatalogDesktopEntry(argv, packaged, { catalog, product, blocked }) {
  const mode = selectCatalogDesktopEntry(argv, packaged)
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

export function validateAcResourceBatchStartResponse(message, requestId) {
  if (!message || message.event !== 'ac-resource-batch-start' || message.request_id !== requestId
      || Object.keys(message).length !== 3
      || !['accepted', 'unconfirmed', 'failed'].includes(message.status)) {
    throw new Error('Invalid AC resource batch start response')
  }
  return message.status === 'accepted' || message.status === 'unconfirmed'
    ? Object.freeze({ status: message.status, batchId: requestId })
    : 'failed'
}

export function unconfirmedAcResourceBatchStart(requestId) {
  if (!canonicalLaunchId(requestId)) throw new Error('Invalid AC resource batch identity')
  return Object.freeze({ status: 'unconfirmed', batchId: requestId })
}

const opticalScopeIds = ['site_id', 'ac_id', 'fit_ap_id', 'address_id', 'source_id', 'generation_id',
  'controller_local_id', 'target_local_id']

const switchScopeIds = ['site_id', 'device_id', 'address_id', 'source_id', 'generation_id', 'local_device_id']
const switchPortScopeIds = switchScopeIds
const acResourceScopeIds = ['site_id', 'ac_id', 'address_id', 'source_id', 'generation_id']
const credentialScopeIds = operation => operation === 'fit-ap' ? opticalScopeIds
  : operation === 'switch-lldp' ? switchScopeIds
    : ['mr-mesh-link', 'mr-mesh-switch-history', 'mr-channel-busy', 'mr-radio-statistics', 'ac-mesh-link', 'config-snapshot', 'device-diagnostic'].includes(operation) ? switchScopeIds
    : operation === 'switch-port-inventory' ? switchPortScopeIds
    : operation === 'ac-fit-ap-resources' ? acResourceScopeIds
      : (() => { throw new Error('Invalid collector operation') })()

export function isFitApOpticalSelection(value) {
  return !!value && typeof value === 'object'
    && Object.keys(value).sort().join(',') === 'ac_id,address,assignment_period,role'
    && canonicalSite(value.ac_id) && ['PRIMARY', 'BACKUP'].includes(value.role)
    && typeof value.address === 'string' && value.address.length <= 45 && isIP(value.address) !== 0
    && (value.assignment_period === '0' || canonicalSite(value.assignment_period))
}

export function validateFitApCredentialScope(scope, siteId, launchId, operation = 'fit-ap') {
  const ids = credentialScopeIds(operation)
  const keys = [...ids, 'launch_id', 'role', 'address']
  if (!scope || typeof scope !== 'object' || Object.keys(scope).length !== keys.length
      || !keys.every(key => Object.hasOwn(scope, key)) || !ids.every(key => canonicalSite(scope[key]))
      || scope.site_id !== siteId || scope.launch_id !== launchId || !canonicalLaunchId(scope.launch_id)
      || !['PRIMARY', 'BACKUP'].includes(scope.role)
      || typeof scope.address !== 'string' || scope.address.length > 45 || !isIP(scope.address)) {
    throw new Error('Invalid owned collection credential scope')
  }
  return Object.freeze({ ...scope })
}

export function isTrustedFitApPromptSender(event, modal, expectedUrl) {
  return !modal.isDestroyed() && event.sender === modal.webContents
    && event.senderFrame === modal.webContents.mainFrame && event.senderFrame?.url === expectedUrl
}

export function buildFitApCredentialCommand(scope, requestId, credentials, operation = 'fit-ap') {
  validateFitApCredentialScope(scope, scope.site_id, scope.launch_id, operation)
  if (!canonicalLaunchId(requestId) || !credentials || Object.keys(credentials).length !== 3
      || !Number.isInteger(credentials.port) || credentials.port < 1 || credentials.port > 65535
      || typeof credentials.username !== 'string' || !credentials.username.length || credentials.username.length > 255
      || typeof credentials.password !== 'string' || !credentials.password.length || credentials.password.length > 1024
      || credentials.username.includes('\0') || credentials.password.includes('\0')) {
    throw new Error('Invalid private collection credential')
  }
  const line = JSON.stringify({ command: `provide-${operation}-credential`, request_id: requestId, scope,
    port: credentials.port, username: credentials.username, password: credentials.password }) + '\n'
  if (Buffer.byteLength(line, 'utf8') > maxLine) throw new Error('Private FIT-AP credential too large')
  return line
}

const configSaveForceEvents = new Set([
  'preview-config-save-force', 'confirm-config-save-force', 'provide-config-save-force-credential',
  'use-config-save-force-credential', 'cancel-config-save-force', 'recover-config-save-force',
])

export function isConfigSaveForceProfile(kind, profileId) {
  const role = new Map([['ac', 'wireless_controller'], ['switch', 'switch'], ['mr', 'mobile_router']]).get(kind)
  return role !== undefined && [7, 9].some(major => profileId === 'h3c.comware.v' + major + '.' + role + '.config-save-force.v1')
}

export async function previewConfigSaveForce({ siteId, launchId, deviceId, addressId, requestId, send, run, current, saved }) {
  if (!current() || !canonicalSite(siteId) || !canonicalLaunchId(launchId) || !canonicalLaunchId(requestId)
      || !canonicalSite(deviceId) || !canonicalSite(addressId)) return 'failed'
  const preview = await send('preview-config-save-force', requestId, {}, message => {
    if (message.status === 'failed' && Object.keys(message).length === 3) return 'failed'
    const plan = message.plan
    if (message.status !== 'previewed' || Object.keys(message).length !== 4 || !plan
        || Object.keys(plan).sort().join(',') !== 'command,confirmation_token,kind,profile_id,software_version,target'
        || plan.command !== 'save force' || !canonicalLaunchId(plan.confirmation_token)
        || typeof plan.software_version !== 'string' || !plan.software_version.length || plan.software_version.length > 512
        || /[\u0000-\u001f\u007f]/u.test(plan.software_version)) throw new Error('Invalid configuration save preview')
    if (!isConfigSaveForceProfile(plan.kind, plan.profile_id)) {
      throw new Error('Invalid configuration save profile')
    }
    const target = validateFitApCredentialScope({ ...plan.target, launch_id: launchId }, siteId, launchId, 'config-snapshot')
    if (target.device_id !== deviceId || target.address_id !== addressId) throw new Error('Invalid configuration save target')
    return { ...plan, target }
  })
  if (typeof preview === 'string') return preview
  const { confirmation_token, ...review } = preview
  let confirmed = false
  return Object.freeze({ ...review, confirm: async () => {
    if (confirmed || !current()) return 'failed'
    confirmed = true
    const prepared = await send('confirm-config-save-force', requestId, { confirmation_token }, message => {
      if (message.status === 'failed' && Object.keys(message).length === 3) return 'failed'
      if (message.status !== 'prepared' || Object.keys(message).length !== 6
          || !canonicalSite(message.task_id) || !canonicalSite(message.session_id)) {
        throw new Error('Invalid configuration save admission')
      }
      const scope = validateFitApCredentialScope(message.scope, siteId, launchId, 'config-snapshot')
      if (Object.keys(review.target).some(key => review.target[key] !== scope[key])) {
        throw new Error('Configuration save target changed')
      }
      return { scope, task_id: message.task_id, session_id: message.session_id }
    })
    if (typeof prepared === 'string') return prepared
    let credentialRequested = false
    let credentialAccepted = false
    let executionRequested = false
    let cancellationRequested = false
    const status = values => message => {
      if (Object.keys(message).length === 3 && values.includes(message.status)) return message.status
      throw new Error('Invalid configuration save status')
    }
    async function provide(command, fields) {
      if (credentialRequested || cancellationRequested || !current()) return 'failed'
      credentialRequested = true
      const result = await send(command, requestId, { scope: prepared.scope, ...fields }, status(['accepted', 'failed']))
      credentialAccepted = result === 'accepted'
      return result
    }
    return Object.freeze({ ...prepared,
      provide: credentials => {
        if (!credentials || Object.keys(credentials).length !== 3 || !Number.isInteger(credentials.port)
            || credentials.port < 1 || credentials.port > 65535 || typeof credentials.username !== 'string'
            || !credentials.username.length || credentials.username.length > 255 || credentials.username.includes('\0')
            || typeof credentials.password !== 'string' || !credentials.password.length || credentials.password.length > 1024
            || credentials.password.includes('\0')) return Promise.resolve('failed')
        return provide('provide-config-save-force-credential', credentials)
      },
      useSaved: scopeKey => saved && typeof scopeKey === 'string' && /^[0-9a-f]{64}$/u.test(scopeKey)
        ? provide('use-config-save-force-credential', { scope_key: scopeKey }) : Promise.resolve('failed'),
      execute: async () => {
        if (!credentialAccepted || executionRequested || cancellationRequested || !current()) return 'failed'
        executionRequested = true
        return run(prepared, requestId)
      },
      cancel: async () => {
        cancellationRequested = true
        return send('cancel-config-save-force', requestId, {}, status(['drained', 'unconfirmed', 'failed']))
      },
      recover: () => send('recover-config-save-force', requestId, {}, status(['drained', 'unconfirmed', 'failed'])),
    })
  } })
}

export async function executeConfigSaveForce(baseUrl, token, prepared, requestId, fetchImpl = fetch) {
  const { scope, task_id, session_id } = prepared
  const identity = { site_id: scope.site_id, launch_id: scope.launch_id, device_id: scope.device_id,
    address_id: scope.address_id, task_id, session_id }
  const unconfirmed = { ...identity, status: 'unconfirmed', drain: 'DRAIN_PENDING', raw_receipt_sha256: null }
  try {
    const origin = new URL(baseUrl)
    if (origin.protocol !== 'http:' || origin.hostname !== '127.0.0.1' || !origin.port
        || Number(origin.port) < 1 || Number(origin.port) > 65535 || origin.pathname !== '/'
        || origin.search || origin.hash || !canonicalLaunchId(requestId)) return unconfirmed
    const query = new URLSearchParams({ site_id: scope.site_id, requested_launch_id: scope.launch_id,
      device_id: scope.device_id, address_id: scope.address_id })
    const response = await fetchImpl(baseUrl + '/api/v2/integer/catalog/config-save-force/execute?' + query, {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(75000),
      headers: { 'X-NetConsole-Session': token, 'X-NetConsole-Config-Save-Force-Request': requestId },
    })
    if (!response.ok || response.headers.get('cache-control') !== 'no-store') return unconfirmed
    const result = await readBoundBody(response)
    if (!result || Object.keys(result).length !== 9 || Object.keys(identity).some(key => result[key] !== identity[key])
        || !['observed', 'failed', 'cancelled', 'unconfirmed'].includes(result.status)
        || !['DRAINED', 'DRAIN_PENDING'].includes(result.drain)
        || (result.raw_receipt_sha256 === null ? ['observed', 'unconfirmed'].includes(result.status)
          : typeof result.raw_receipt_sha256 !== 'string' || !/^[0-9a-f]{64}$/u.test(result.raw_receipt_sha256))) return unconfirmed
    return Object.freeze(result)
  } catch { return unconfirmed }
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

async function confirmCollectionPersistence(baseUrl, token, scope, result, operation, fetchImpl) {
  const taskId = (typeof result?.task_id === 'string' || Number.isSafeInteger(result?.task_id)) && canonicalSite(String(result.task_id))
    ? String(result.task_id) : undefined
  if (!taskId) throw new Error('Collection response omitted its integer task identity')
  const scoped = new URLSearchParams({ site_id: scope.site_id, requested_launch_id: scope.launch_id })
  const headers = { 'X-NetConsole-Session': token }
  const taskResponse = await fetchImpl(baseUrl + `/api/v2/integer/collection-tasks/${taskId}?` + scoped, {
    method: 'GET', redirect: 'error', headers,
  })
  if (!taskResponse.ok || taskResponse.headers.get('cache-control') !== 'no-store') {
    throw new Error('Collection Tasks persistence was not authenticated')
  }
  const task = await readBoundBody(taskResponse)
  const operationName = operation === 'device-diagnostic' ? 'DEVICE_DIAGNOSTIC'
    : operation === 'switch-lldp' ? 'SWITCH_LLDP'
    : operation === 'switch-port-inventory' ? 'SWITCH_PORT_INVENTORY'
      : operation === 'ac-fit-ap-resources' ? 'AC_FIT_AP_RESOURCES' : operation === 'mr-mesh-link' ? 'MR_MESH_LINK' : operation === 'mr-mesh-switch-history' ? 'MR_MESH_SWITCH_HISTORY' : operation === 'mr-channel-busy' ? 'MR_CHANNEL_BUSY' : operation === 'mr-radio-statistics' ? 'MR_RADIO_STATISTICS' : operation === 'ac-mesh-link' ? 'AC_MESH_LINK' : operation === 'config-snapshot' ? 'CONFIG_SNAPSHOT' : 'FIT_AP_OPTICAL'
  // LLDP can stop after durable reception but before Facts publication.
  // Its historical terminal state is CANCELLED, not RAW_ONLY. Accept only a
  // caller-declared cancelled raw result with exact session and sealed proof.
  const cancelledLldp = operation === 'switch-lldp' && result.status === 'raw_only' && result.reason === 'cancelled'
  const expectedState = result.status === 'observed' ? 'COMPLETED' : cancelledLldp ? 'CANCELLED' : result.status === 'failed' ? 'FAILED' : result.status === 'cancelled' ? 'CANCELLED' : 'RAW_ONLY'
  const expectedOutcome = cancelledLldp ? 'CANCELLED' : result.status === 'cancelled' ? 'CANCELLED' : result.status.toUpperCase()
  if (cancelledLldp && (!canonicalSite(String(result.session_id)) || !/^[a-f0-9]{64}$/.test(result.raw_receipt_sha256))) {
    throw new Error('Stopped LLDP omitted exact sealed Raw evidence')
  }
  if (String(task.site_id) !== scope.site_id || task.launch_id !== scope.launch_id
      || String(task.task_id) !== taskId || task.operation !== operationName
      || (['mr-mesh-link', 'mr-mesh-switch-history', 'mr-channel-busy', 'mr-radio-statistics', 'ac-mesh-link', 'config-snapshot', 'device-diagnostic'].includes(operation) && String(task.session_id) !== String(result.session_id))
      || (cancelledLldp && String(task.session_id) !== String(result.session_id))
      || task.state !== expectedState || task.outcome !== expectedOutcome
      || (result.status === 'observed'
        ? (!Number.isSafeInteger(task.fact_count) || task.fact_count !== result.count)
        : task.fact_count !== null)) {
    throw new Error('Collection Tasks persistence differs from the completed caller result')
  }
  const history = new URLSearchParams({
    site_id: scope.site_id, requested_launch_id: scope.launch_id, operation: operationName,
    device_id: operation === 'switch-lldp' || operation === 'switch-port-inventory' || operation === 'mr-mesh-link' || operation === 'mr-mesh-switch-history' || operation === 'mr-channel-busy' || operation === 'mr-radio-statistics' || operation === 'ac-mesh-link' || operation === 'config-snapshot' || operation === 'device-diagnostic'
      ? scope.device_id : operation === 'ac-fit-ap-resources' ? scope.ac_id : scope.fit_ap_id,
    address_id: scope.address_id,
  })
  const historyResponse = await fetchImpl(baseUrl + '/api/v2/integer/collection-history?' + history, {
    method: 'GET', redirect: 'error', headers,
  })
  if (!historyResponse.ok || historyResponse.headers.get('cache-control') !== 'no-store') {
    throw new Error('Collection History persistence was not authenticated')
  }
  const index = await readBoundBody(historyResponse)
  const item = Array.isArray(index?.items)
    ? index.items.find(candidate => String(candidate?.task_id) === taskId) : undefined
  if (!item || index.evidence !== 'COMMITTED_RAW_AND_CURRENT_INDEX'
      || (['mr-mesh-link', 'mr-mesh-switch-history', 'mr-channel-busy', 'mr-radio-statistics', 'ac-mesh-link', 'config-snapshot'].includes(operation) && (
        String(item.session_id) !== String(result.session_id)
        || !/^[a-f0-9]{64}$/.test(result.raw_receipt_sha256)
        || item.raw_receipt_sha256 !== result.raw_receipt_sha256))
      || (operation === 'device-diagnostic' && (String(item.session_id) !== String(result.session_id)
        || (result.raw_receipt_sha256
          ? (!/^[a-f0-9]{64}$/.test(result.raw_receipt_sha256) || item.raw_receipt_sha256 !== result.raw_receipt_sha256)
          : item.raw_receipt_sha256 !== null)))
      || (cancelledLldp && (
        String(item.session_id) !== String(result.session_id) || String(item.site_id) !== scope.site_id
        || item.operation !== operationName || String(item.device_id) !== scope.device_id
        || String(item.address_id) !== scope.address_id || String(item.source_id) !== scope.source_id
        || String(item.generation_id) !== scope.generation_id || item.role !== scope.role
        || item.raw_receipt_sha256 !== result.raw_receipt_sha256
        || String(item.observed_at_ns) !== String(task.completed_at_ns)))
      || item.outcome !== expectedOutcome
      || (result.status === 'observed'
        ? (!Number.isSafeInteger(item.fact_count) || item.fact_count !== result.count)
        : item.fact_count !== null)) {
    throw new Error('Collection History index differs from the completed caller result')
  }
  if (result.raw_receipt_sha256) {
    const rawResponse = await fetchImpl(baseUrl + `/api/v2/integer/collection-history/${taskId}/raw?` + scoped, {
      method: 'GET', redirect: 'error', headers,
    })
    if (!rawResponse.ok || rawResponse.headers.get('cache-control') !== 'no-store'
        || (['mr-mesh-link', 'mr-mesh-switch-history', 'mr-channel-busy', 'mr-radio-statistics', 'ac-mesh-link', 'config-snapshot', 'device-diagnostic'].includes(operation) && rawResponse.headers.get('x-netconsole-raw-receipt-sha256') !== result.raw_receipt_sha256)
        || (cancelledLldp && rawResponse.headers.get('x-netconsole-raw-receipt-sha256') !== result.raw_receipt_sha256)) {
      throw new Error('Collection Raw replay was not authenticated')
    }
    const raw = await rawResponse.arrayBuffer()
    if (raw.byteLength < 1 || (cancelledLldp
      && rawResponse.headers.get('x-netconsole-raw-payload-sha256') !== createHash('sha256').update(Buffer.from(raw)).digest('hex'))) {
      throw new Error('Collection Raw replay was not authenticated')
    }
  } else if (operation === 'device-diagnostic' && result.status === 'raw_only') {
    throw new Error('Device diagnostic Raw receipt was not committed')
  }
}

export async function collectApprovedFitApOptical(baseUrl, token, scope, dispatchId, fetchImpl = fetch, operation = 'fit-ap', radio) {
  if (!canonicalLaunchId(dispatchId) || !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/u.test(baseUrl)) throw new Error('Invalid owned collection origin')
  const checked = validateFitApCredentialScope(scope, scope.site_id, scope.launch_id, operation)
  const isSwitch = operation === 'switch-lldp'
  const isSwitchPortInventory = operation === 'switch-port-inventory'
  const isAcResource = operation === 'ac-fit-ap-resources'
  const isMrSwitchHistory = operation === 'mr-mesh-switch-history'
  const isMrMesh = operation === 'mr-mesh-link' || isMrSwitchHistory || ['mr-channel-busy', 'mr-radio-statistics'].includes(operation)
  const isAcMesh = operation === 'ac-mesh-link'
  const isConfig = operation === 'config-snapshot'
  const isDiagnostic = operation === 'device-diagnostic'
  const isMesh = isMrMesh || isAcMesh
  const endpoint = isDiagnostic ? 'device-diagnostic' : isConfig ? 'config-snapshot' : isSwitch ? 'switch-lldp' : isSwitchPortInventory ? 'switch-port-inventory'
    : isAcMesh ? 'ac-mesh-link' : isMrMesh ? operation : isAcResource ? 'ac-fit-ap-resources' : 'fit-ap-optical'
  const requestHeader = isDiagnostic ? 'X-NetConsole-Device-Diagnostic-Request' : isConfig ? 'X-NetConsole-Config-Snapshot-Request' : isSwitch ? 'X-NetConsole-Switch-Request'
    : isSwitchPortInventory ? 'X-NetConsole-Switch-Port-Request'
    : isAcMesh ? 'X-NetConsole-AC-Mesh-Request' : isMrSwitchHistory ? 'X-NetConsole-MR-Switch-History-Request' : operation === 'mr-channel-busy' ? 'X-NetConsole-MR-Channel-Busy-Request' : operation === 'mr-radio-statistics' ? 'X-NetConsole-MR-Radio-Statistics-Request' : isMrMesh ? 'X-NetConsole-MR-Mesh-Request' : isAcResource ? 'X-NetConsole-AC-Resource-Request' : 'X-NetConsole-Optical-Request'
  const query = new URLSearchParams({
    site_id: checked.site_id, requested_launch_id: checked.launch_id,
    ...(isSwitch || isSwitchPortInventory || isMesh || isConfig || isDiagnostic ? { device_id: checked.device_id }
      : isAcResource ? { ac_id: checked.ac_id } : { fit_ap_id: checked.fit_ap_id }),
    address_id: checked.address_id,
    ...(['mr-channel-busy', 'mr-radio-statistics'].includes(operation) && radio !== undefined ? { radio: String(radio) } : {}),
  })
  const response = await fetchImpl(baseUrl + `/api/v2/integer/catalog/${endpoint}/collect?` + query, {
    method: 'POST', redirect: 'error', headers: { 'X-NetConsole-Session': token, [requestHeader]: dispatchId },
    signal: AbortSignal.timeout(isConfig || isDiagnostic ? 660000 : 75000),
  })
  if (!response.ok || response.headers.get('cache-control') !== 'no-store') {
    // After dispatch, an HTTP error or a missing no-store header does not
    // establish whether the diagnostic Owner admitted or drained a Task.
    return { status: isDiagnostic ? 'unconfirmed' : 'failed' }
  }
  const result = await readBoundBody(response)
  if (String(result?.site_id) !== scope.site_id || result?.launch_id !== scope.launch_id
      || ((isSwitch || isSwitchPortInventory || isAcResource || isMesh || isConfig || isDiagnostic) && (
        String(result?.[isSwitch || isSwitchPortInventory || isMesh || isConfig || isDiagnostic ? 'device_id' : 'ac_id'])
          !== (isSwitch || isSwitchPortInventory || isMesh || isConfig || isDiagnostic ? scope.device_id : scope.ac_id)
        || String(result?.address_id) !== scope.address_id))
      || !(isDiagnostic ? ['observed','raw_only','failed','cancelled'].includes(result?.status) : ['observed', 'raw_only'].includes(result?.status))
      || (operation === 'mr-radio-statistics' && result.radio !== radio)
      || (isConfig && result.status === 'observed' && result.count !== 2)
      || (result.status === 'observed' ? !Number.isSafeInteger(result.count) || result.count < 0 : result.count !== null)) {
    throw new Error('Unconfirmed owned collection')
  }
  await confirmCollectionPersistence(baseUrl, token, checked, result, operation, fetchImpl)
  return result
}

async function readCatalogReadiness({ port, token, launchId, siteId, signal, copyReadonly = false }) {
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
    || (copyReadonly ? ready?.stopped_copy_readonly !== true : ready?.stopped_copy_readonly === true)
    || (BigInt(siteId) > BigInt(Number.MAX_SAFE_INTEGER) && typeof ready?.site_id !== 'string')
  ) throw new Error('Catalog readiness scope mismatch')
  // The Product backend only exposes site creation to its ordinary primary writer.
  if (ready.site_schema !== undefined && ![3, 4].includes(ready.site_schema)) throw new Error('Catalog site schema unsupported')
  if (ready.site_schema === 4 && (copyReadonly || ready.write_enabled !== false
      || ready.metadata_edit_enabled !== false || ready.site_create_enabled === true)) {
    throw new Error('Catalog split read capability unconfirmed')
  }
  return { baseUrl, primaryWriter: ready.site_create_enabled === true && ready.metadata_edit_enabled === true,
    ...(ready.site_schema === 4 ? { catalogReadCapability: Object.freeze({
      entityModel: 'fit-ap-split-v4-readonly', siteId, launchId,
    }) } : {}) }
}

export async function confirmCatalogReadiness(options) {
  return (await readCatalogReadiness(options)).baseUrl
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

  function request(command = { command: 'shutdown' }) {
    if (requested) return false
    requested = true
    // EOF is part of the owned control protocol. Never terminate the child
    // to manufacture a successful drain; collectors may still own resources.
    if (!result) {
      try { child.stdin.end(JSON.stringify(command) + '\n') } catch { /* Still wait for the native close proof. */ }
    }
    return true
  }

  async function close(requireClosedEvent, requestClose = true) {
    if (requestClose) request()
    const settled = await waitForExit()
    if (!settled || (requireClosedEvent && (
      settled.code !== 0 || settled.signal !== null || !confirmedClosed()
    ))) throw Object.assign(new Error('Catalog child close unconfirmed'), { childExited: settled !== undefined })
  }

  return {
    close: () => close(true),
    // Only a failed launch whose renderer authority was never handed out
    // can use a process-exit proof without a collector drain event.
    closeUnpresented: (observeOnly = false) => close(false, !observeOnly),
    requested: () => requested,
    request,
  }
}

export async function launchApprovedCatalog(approved, { timeoutMs = 6000, requestedSiteId, copyReaderDigest, copyReaderSelection, returnOriginBinding, surface = 'catalog' } = {}) {
  const validated = validateCatalogApproval(approved)
  const fixedSelection = Object.prototype.hasOwnProperty.call(validated, 'operatorDirectory')
  const packagedSelection = Object.prototype.hasOwnProperty.call(validated, 'backendExecutable')
  if ((surface !== 'catalog' && surface !== 'product') || (surface === 'product' && !fixedSelection)) {
    throw new Error('Unapproved Catalog launch surface')
  }
  if (requestedSiteId !== undefined && (!fixedSelection || !canonicalSite(requestedSiteId))) {
    throw new Error('Unapproved Catalog selection key')
  }
  if (copyReaderDigest !== undefined && (
    surface !== 'product' || !fixedSelection || requestedSiteId !== undefined
    || typeof copyReaderDigest !== 'string' || !/^[0-9a-f]{64}$/.test(copyReaderDigest)
  )) throw new Error('Unapproved stopped-copy reader selection')
  if(copyReaderSelection!==undefined && (copyReaderDigest===undefined||!copyReaderSelection||
    Object.keys(copyReaderSelection).sort().join(',')!=='directory,manifest_path'||
    !Object.values(copyReaderSelection).every(path=>typeof path==='string'&&isAbsolute(path)&&path.length<=2048&&!path.includes('\0'))))
    throw new Error('Invalid selected copy reader evidence')
  if (returnOriginBinding !== undefined && (
    surface !== 'product' || !fixedSelection || requestedSiteId === undefined || copyReaderDigest !== undefined
    || typeof returnOriginBinding !== 'string' || !/^[0-9a-f]{64}$/.test(returnOriginBinding)
  )) throw new Error('Unapproved copy return selection')
  const copyReadonly = copyReaderDigest !== undefined
  let copyReaderScope
  let siteChoices = []
  let siteLabels=Object.freeze({})
  const siteLabelListeners=new Set()
  const siteLabelValid=value=>typeof value==='string'&&value.trim().length>0&&[...value].length<=255&&!/[\u0000-\u001f\u007f]/u.test(value)
  const onSiteLabelsChanged=listener=>{siteLabelListeners.add(listener);return ()=>siteLabelListeners.delete(listener)}
  let exportDirectory
  let tracksideApExport = false
  let stoppedSiteCopyTarget
  let selectedStoppedCopy=false
  let configSchemaUpgrade = false
  let configSaveForceSchemaUpgrade = false
  let deviceDiagnosticSchemaUpgrade = false
  let configSaveForceEnabled = false
  let mrSwitchHistorySchemaUpgrade = false
  let quickPingHistorySchemaUpgrade = false
  let mrMeshLinkCurrentSchemaUpgrade = false
  let mrOnlineSessionSchemaUpgrade = false
  let mrRadioStatisticsSchemaUpgrade = false
  let syslogReporterRoleSchemaUpgrade = false
  let vehicleQualityExportSchemaUpgrade = false
  let acMeshLinkHistorySchemaUpgrade = false
  let configUpgradeRequest
  let importSiteId
  let importPreview
  let machineTransferSourceId
  let machineTransferGenerationId
  let selectedStaticExport = false
  let selectedStaticImport = false
  let selectedStaticUpgrade = false
  let machineReturnCollectionResults = false
  let machineReturnLldpResults = false
  let machineReturnOpticalResults = false
  let machineRuntimeHeartbeatReturn = false
  let machineRuntimeQuickPingReturn = false
  let machineRuntimeSyslogReturn = false
  let machineRuntimeMrMeshReturn = false
  let machineRuntimeAcMeshReturn = false
  let machineRuntimeLldpReturn = false
  let machineRuntimeOpticalReturn = false
  let machineRuntimeBaseReturn = false
  let fitApCredentialScope
  let switchCredentialScope
  let switchPortInventoryCredentialScope
  let acResourceCredentialScope
  let mrMeshCredentialScope
  let acMeshCredentialScope
  let runtimeCollectionOperations = []
  let localSshConfiguration = false
  let meshCycleAvailable = false
  let runtimeTerminalEnabled = false
  let siteId = fixedSelection ? undefined : validated.siteId
  const requestedLaunchId = randomBytes(16).toString('hex')
  let launchId = surface === 'catalog' ? requestedLaunchId : undefined
  const token = randomBytes(32).toString('base64url')
  const wireId = id => BigInt(id) <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(id) : id
  const selectionWire = fixedSelection ? {
    operator_directory: validated.operatorDirectory,
    ...(requestedSiteId === undefined ? {} : { requested_site_id: wireId(requestedSiteId) }),
    ...(copyReadonly ? { copy_reader_digest: copyReaderDigest } : {}),
    ...(copyReaderSelection===undefined?{}:{copy_reader_selection:copyReaderSelection}),
    ...(returnOriginBinding === undefined ? {} : { return_origin_binding: returnOriginBinding }),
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
  let childExitClean = false
  let splitListeningCompatible = false
  let announced
  let backendBuild = unknownBackendBuild
  let startupReason
  let startupRefusalExited = false
  let buffered = ''
  const shutdown = createCatalogChildShutdown(child, {
    confirmedClosed: () => closedEvent && !protocolFailure && buffered.length === 0,
  })
  let actionPending
  let actionUncertain = false
  let copyRequest
  const copyStoppedSite = async () => {
    if (!stoppedSiteCopyTarget || copyRequest || actionPending || actionUncertain
        || shutdown.requested() || childExited || protocolFailure || launchId === undefined) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    copyRequest = { requestId, status: undefined }
    return new Promise(resolve => {
      const settle = status => {
        clearTimeout(timer)
        child.removeListener('close', onClose)
        resolve(status)
      }
      const onClose = (code, signal) => settle(
        code === 0 && signal === null && closedEvent && !protocolFailure && buffered.length === 0
          ? (copyRequest.status ?? 'unconfirmed') : 'unconfirmed',
      )
      const timer = setTimeout(() => settle('unconfirmed'), 60_000)
      timer.unref()
      child.once('close', onClose)
      shutdown.request({
        command: 'stop-and-copy-site', request_id: requestId, site_id: wireId(siteId), launch_id: launchId,
      })
    })
  }
  async function prepareCopyRecovery(directory,manifestPath,destinationParent){
    if(!selectedStoppedCopy||copyReadonly||![directory,manifestPath,destinationParent].every(path=>typeof path==='string'&&isAbsolute(path)&&path.length<=2048&&!path.includes('\0')))return 'failed'
    const previewId=randomBytes(16).toString('hex')
    const prepared=await runtimePrivateAction(JSON.stringify({command:'preview-copy-recovery',request_id:previewId,
      site_id:siteId,launch_id:launchId,directory,manifest_path:manifestPath,destination_parent:destinationParent})+'\n',
      'copy-recovery-preview',previewId,15000,msg=>{
        if(msg.status!=='prepared')return msg.status
        const p=msg.preview
        if(!p||Object.keys(p).sort().join(',')!=='manifest_sha256,site_id,target'||!canonicalSite(p.site_id)||
          !/^[0-9a-f]{64}$/.test(p.manifest_sha256)||typeof p.target!=='string'||!isAbsolute(p.target)||
          p.target.length>2048||p.target.includes('\0'))throw new Error('Invalid verified recovery preview')
        return Object.freeze({siteId:p.site_id,target:p.target,manifestSha256:p.manifest_sha256})
      })
    if(typeof prepared==='string')return prepared
    let used=false
    return Object.freeze({...prepared,run:async()=>{
      if(used||shutdown.requested()||actionPending||actionUncertain||protocolFailure||childExited)return 'failed'
      used=true
      const requestId=randomBytes(16).toString('hex')
      return runtimePrivateAction(JSON.stringify({command:'apply-copy-recovery',request_id:requestId,
        site_id:siteId,launch_id:launchId,preview_id:previewId})+'\n','copy-recovery-apply',requestId,30*60*1000,msg=>msg.status)
    }})
  }
  async function previewSelectedCopyReader(directory,manifestPath){
    if(!selectedStoppedCopy||copyReadonly||![directory,manifestPath].every(path=>typeof path==='string'&&isAbsolute(path)&&path.length<=2048&&!path.includes('\0')))return 'failed'
    const requestId=randomBytes(16).toString('hex')
    const preview=await runtimePrivateAction(JSON.stringify({command:'preview-selected-copy-reader',
      request_id:requestId,site_id:siteId,launch_id:launchId,directory,manifest_path:manifestPath})+'\n',
      'selected-copy-reader-preview',requestId,15000,msg=>{
        if(msg.status!=='prepared')return 'failed'
        const p=msg.preview
        if(!p||Object.keys(p).sort().join(',')!=='digest,directory,manifest_path,manifest_sha256,origin_binding,site_id'||
          p.directory!==directory||p.manifest_path!==manifestPath||!canonicalSite(p.site_id)||
          ![p.digest,p.manifest_sha256,p.origin_binding].every(x=>typeof x==='string'&&/^[0-9a-f]{64}$/.test(x)))
          throw new Error('Invalid selected copy reader preview')
        return Object.freeze({digest:p.digest,siteId:p.site_id,directory:p.directory,manifestSha256:p.manifest_sha256,
          originBinding:p.origin_binding,selection:Object.freeze({directory,manifest_path:manifestPath})})
      })
    if(typeof preview==='string')return preview
    let used=false
    return Object.freeze({...preview,confirm:()=>{
      if(used||shutdown.requested()||actionPending||actionUncertain||protocolFailure||childExited)return false
      used=true
      copyReaderScope=preview
      return true
    }})
  }
  async function prepareSelectedStoppedCopy(backupParent) {
    if (!selectedStoppedCopy || copyReadonly || !isAbsolute(backupParent) || backupParent.includes('\0')
        || backupParent.length > 2048) return 'failed'
    const prepareId=randomBytes(16).toString('hex')
    const prepared=await runtimePrivateAction(JSON.stringify({
      command:'prepare-selected-stopped-copy',request_id:prepareId,site_id:siteId,launch_id:launchId,backup_parent:backupParent,
    })+'\n','selected-stopped-copy-prepare',prepareId,15000,msg=>{
      if(msg.status!=='prepared') return 'failed'
      if(typeof msg.target!=='string'||!isAbsolute(msg.target)||msg.target.includes('\0')||msg.target.length>2048)
        throw new Error('Invalid selected copy destination')
      return msg.target
    })
    if (['failed','unconfirmed'].includes(prepared)) return prepared
    let used=false
    return Object.freeze({target:prepared,run:async()=>{
      if(used||copyRequest||configUpgradeRequest||actionPending||actionUncertain||shutdown.requested()||childExited||protocolFailure)
        return 'failed'
      used=true
      const requestId=randomBytes(16).toString('hex')
      copyRequest={requestId,status:undefined}
      return new Promise(resolve=>{
        const settle=status=>{clearTimeout(timer);child.removeListener('close',onClose);resolve(status)}
        const onClose=(code,signal)=>settle(code===0&&signal===null&&closedEvent&&!protocolFailure&&buffered.length===0
          ? copyRequest.status??'unconfirmed':'unconfirmed')
        const timer=setTimeout(()=>settle('unconfirmed'),30*60*1000);timer.unref()
        child.once('close',onClose)
        shutdown.request({command:'stop-and-copy-selected-site',request_id:requestId,prepare_id:prepareId,site_id:siteId,launch_id:launchId})
      })
    }})
  }
  async function prepareConfigSchemaUpgrade(backupParent, capability='CONFIG_SNAPSHOT_SCHEMA_V1') {
    if (!(capability==='MR_SWITCH_HISTORY_SCHEMA_V1'?mrSwitchHistorySchemaUpgrade:
          capability==='QUICK_PING_HISTORY_SCHEMA_V1'?quickPingHistorySchemaUpgrade:
          capability==='MR_MESH_LINK_CURRENT_SCHEMA_V1'?mrMeshLinkCurrentSchemaUpgrade:
          capability==='MR_ONLINE_SESSION_SCHEMA_V1'?mrOnlineSessionSchemaUpgrade:
          capability==='MR_RADIO_STATISTICS_SCHEMA_V1'?mrRadioStatisticsSchemaUpgrade:
          capability==='SYSLOG_REPORTER_ROLE_SCHEMA_V1'?syslogReporterRoleSchemaUpgrade:
          capability==='VEHICLE_QUALITY_EXPORT_SCHEMA_V1'?vehicleQualityExportSchemaUpgrade:
          capability==='AC_MESH_LINK_HISTORY_SCHEMA_V1'?acMeshLinkHistorySchemaUpgrade:
          capability==='CONFIG_SAVE_FORCE_SCHEMA_V1'?configSaveForceSchemaUpgrade:
          capability==='DEVICE_DIAGNOSTIC_SCHEMA_V1'?deviceDiagnosticSchemaUpgrade:
          capability==='CONFIG_SNAPSHOT_SCHEMA_V1'&&configSchemaUpgrade) || copyReadonly || !isAbsolute(backupParent) || backupParent.includes('\0')
        || backupParent.length > 2048) return 'failed'
    const prepareId = randomBytes(16).toString('hex')
    const prepared = await runtimePrivateAction(JSON.stringify({
      command:'prepare-config-schema-upgrade',request_id:prepareId,site_id:siteId,launch_id:launchId,backup_parent:backupParent,
      ...(capability==='CONFIG_SNAPSHOT_SCHEMA_V1'?{}:{capability}),
    })+'\n','config-schema-prepare',prepareId,15000,msg=>{
      if (msg.status!=='prepared') return 'failed'
      if (typeof msg.target!=='string'||!isAbsolute(msg.target)||msg.target.includes('\0')||msg.target.length>2048)
        throw new Error('Invalid configuration backup destination')
      return msg.target
    })
    if (['failed','unconfirmed'].includes(prepared)) return prepared
    // A second private prepare replaces the old action in the child. The
    // trusted Main must explicitly confirm this exact displayed target.
    let used=false
    return Object.freeze({target:prepared,run:async()=>{
      if (used||configUpgradeRequest||copyRequest||actionPending||actionUncertain||shutdown.requested()||childExited||protocolFailure)
        return 'failed'
      used=true
      const requestId=randomBytes(16).toString('hex')
      configUpgradeRequest={requestId,status:undefined}
      return new Promise(resolve=>{
        const settle=status=>{clearTimeout(timer);child.removeListener('close',onClose);resolve(status)}
        const onClose=(code,signal)=>settle(code===0&&signal===null&&closedEvent&&!protocolFailure&&buffered.length===0
          ? configUpgradeRequest.status??'unconfirmed':'unconfirmed')
        const timer=setTimeout(()=>settle('unconfirmed'),30*60*1000);timer.unref()
        child.once('close',onClose)
        shutdown.request({command:'stop-and-upgrade-config-schema',request_id:requestId,prepare_id:prepareId,site_id:siteId,launch_id:launchId})
      })
    }})
  }
  function settleAction(status) {
    if (!actionPending) return
    const { timer, resolve } = actionPending
    actionPending = undefined
    clearTimeout(timer)
    resolve(status)
  }

  function runAction(command, event, args, timeout) {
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
      actionPending = { requestId, timer, resolve, event }
      child.stdin.write(JSON.stringify({
        command, request_id: requestId, launch_id: launchId, site_id: wireId(siteId), ...args,
      }) + '\n', error => {
        if (error) {
          actionUncertain = true
          settleAction('unconfirmed')
        }
      })
    })
  }
  const selectedPath = path => typeof path === 'string' && /^[A-Za-z]:\\/.test(path) && path.length <= 2048 && !path.includes('\0')
  const exportSelectedStatic = path => selectedStaticExport && selectedPath(path)
    ? runAction('export-selected-static', 'static-selected-export', { path }, 30000) : Promise.resolve('failed')
  const previewSelectedStatic = path => selectedStaticImport && selectedPath(path)
    ? runAction('preview-selected-static', 'static-selected-preview', { path }, 30000) : Promise.resolve('failed')
  const importSelectedStatic = previewId => selectedStaticImport && /^[0-9a-f]{32}$/.test(previewId)
    ? runAction('import-selected-static', 'static-selected-import', { preview_id: previewId }, 60000) : Promise.resolve('failed')
  const exportSelectedStaticUpgrade = (basePath,path) => selectedStaticUpgrade && selectedPath(basePath) && selectedPath(path)
    ? runAction('export-selected-static-upgrade','static-upgrade-export',{base_path:basePath,path},30000) : Promise.resolve('failed')
  const previewSelectedStaticUpgrade = path => selectedStaticUpgrade && selectedPath(path)
    ? runAction('preview-selected-static-upgrade','static-upgrade-preview',{path},30000) : Promise.resolve('failed')
  const applySelectedStaticUpgrade = previewId => selectedStaticUpgrade && /^[0-9a-f]{32}$/.test(previewId)
    ? runAction('apply-selected-static-upgrade','static-upgrade-apply',{preview_id:previewId},60000) : Promise.resolve('failed')
  const exportStaticSnapshot = filename => exportDirectory && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-static', 'static-export', { filename }, 10000) : Promise.resolve('failed')
  const importStaticSnapshot = () => importSiteId && importPreview ? runAction('import-static', 'static-import', {}, 30000) : Promise.resolve('failed')
  const exportMachineTransfer = filename => machineTransferSourceId && machineTransferGenerationId
    && exportDirectory && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-machine-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const exportMachineReturn = filename => machineReturnCollectionResults && machineTransferSourceId
    && machineTransferGenerationId && exportDirectory && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-machine-transfer', 'machine-transfer-export', { filename, include_collection_results: true }, 30000)
    : Promise.resolve('failed')
  const exportMachineLldpReturn = filename => machineReturnLldpResults && machineTransferSourceId
    && machineTransferGenerationId && exportDirectory && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-machine-transfer', 'machine-transfer-export', { filename, include_lldp_results: true }, 30000)
    : Promise.resolve('failed')
  const exportMachineOpticalReturn = filename => machineReturnOpticalResults && machineTransferSourceId
    && machineTransferGenerationId && exportDirectory && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-machine-transfer', 'machine-transfer-export', { filename, include_optical_results: true }, 30000)
    : Promise.resolve('failed')
  const exportMachineHeartbeatReturn = filename => machineRuntimeHeartbeatReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-heartbeat-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineHeartbeatReturn = filename => machineRuntimeHeartbeatReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-heartbeat-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportMachineQuickPingReturn = filename => machineRuntimeQuickPingReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-quick-ping-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineQuickPingReturn = filename => machineRuntimeQuickPingReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-quick-ping-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportMachineSyslogReturn = filename => machineRuntimeSyslogReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-syslog-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineSyslogReturn = filename => machineRuntimeSyslogReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-syslog-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportMachineMrMeshReturn = filename => machineRuntimeMrMeshReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-mr-mesh-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineMrMeshReturn = filename => machineRuntimeMrMeshReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-mr-mesh-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportMachineAcMeshReturn = filename => machineRuntimeAcMeshReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-ac-mesh-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineAcMeshReturn = filename => machineRuntimeAcMeshReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-ac-mesh-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportMachineRuntimeLldpReturn = filename => machineRuntimeLldpReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-lldp-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineRuntimeLldpReturn = filename => machineRuntimeLldpReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-lldp-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportMachineRuntimeOpticalReturn = filename => machineRuntimeOpticalReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-optical-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineRuntimeOpticalReturn = filename => machineRuntimeOpticalReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-optical-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportMachineRuntimeBaseReturn = filename => machineRuntimeBaseReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('export-base-collection-transfer', 'machine-transfer-export', { filename }, 30000) : Promise.resolve('failed')
  const importMachineRuntimeBaseReturn = filename => machineRuntimeBaseReturn && exportDirectory
    && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-base-collection-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const importMachineTransfer = filename => machineTransferSourceId && machineTransferGenerationId
    && exportDirectory && typeof filename === 'string' && filename.length <= 101
    ? runAction('import-machine-transfer', 'machine-transfer-import', { filename }, 60000) : Promise.resolve('failed')
  const exportTracksideApWorkbook = filename => tracksideApExport && exportDirectory && typeof filename === 'string'
    && /^[A-Za-z0-9_-][A-Za-z0-9_ -]{0,95}\.xlsx$/.test(filename)
    && !/^(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.xlsx$/i.test(filename)
    ? runAction('export-trackside-ap', 'trackside-ap-export', { filename }, 60000) : Promise.resolve('failed')
  function credentialActions(operation, getScope) {
    let provided = false, accepted = false, dispatchId, collectionRequested = false
    const provide = credentials => {
      const scope = getScope()
      if (!scope || provided || actionPending || actionUncertain
          || shutdown.requested() || childExited || protocolFailure) return Promise.resolve('failed')
      const requestId = randomBytes(16).toString('hex')
      let line
      try { line = buildFitApCredentialCommand(scope, requestId, credentials, operation) }
      catch { return Promise.resolve('failed') }
      // Only a single private submission per launch; never automatically retry a
      // write whose outcome is uncertain. No secrets enter stdout or argv.
      provided = true
      return new Promise(resolve => {
        const timer = setTimeout(() => {
          actionUncertain = true
          settleAction('unconfirmed')
        }, 5000)
        timer.unref()
        actionPending = { requestId, timer, resolve: status => {
          accepted = status === 'accepted'
          if (accepted) dispatchId = requestId
          resolve(status)
        }, event: `${operation}-credential` }
        try {
          child.stdin.write(line, error => {
            if (error) { actionUncertain = true; settleAction('unconfirmed') }
          })
        } catch { actionUncertain = true; settleAction('unconfirmed') }
        finally { line = undefined }
      })
    }
    const collect = async () => {
      const scope = getScope()
      if (!accepted || collectionRequested || shutdown.requested() || childExited
          || protocolFailure || actionPending || actionUncertain || !scope) return 'failed'
      collectionRequested = true
      try {
        return await collectApprovedFitApOptical(
          `http://127.0.0.1:${announced}`, token, scope, dispatchId, fetch, operation,
        )
      } catch { return 'unconfirmed' }
      finally { dispatchId = undefined }
    }
    return { provide, collect }
  }
  function runtimePrivateAction(line, event, requestId, timeout = 10000, validate = status => status, unconfirmed = 'unconfirmed', opticalAction) {
    const recoveringExactPreparation = opticalAction?.recovery && actionUncertain?.opticalDispatch === opticalAction.dispatchId
    if (actionPending || (actionUncertain && !recoveringExactPreparation) || shutdown.requested() || childExited || protocolFailure || launchId === undefined) {
      return Promise.resolve('failed')
    }
    const unconfirmedResult = () => typeof unconfirmed === 'function' ? unconfirmed() : unconfirmed
    return new Promise(resolve => {
      const markUnconfirmed = () => {
        if (actionPending !== action) return
        actionUncertain = opticalAction ? { opticalDispatch: opticalAction.dispatchId } : true
        settleAction(unconfirmedResult())
      }
      const timer = setTimeout(markUnconfirmed, timeout)
      timer.unref()
      const action = { requestId, timer, resolve, event, validate }
      actionPending = action
      try {
        child.stdin.write(line, error => {
          if (error) markUnconfirmed()
        })
      } catch {
        markUnconfirmed()
      }
      finally { line = undefined }
    })
  }
  async function localSshAction(command, deviceId, addressId, fields = {}, opticalAction) {
    if (!localSshConfiguration || !canonicalSite(deviceId) || !canonicalSite(addressId)) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    return runtimePrivateAction(JSON.stringify({
      command, request_id: requestId, site_id: siteId, launch_id: launchId,
      device_id: deviceId, address_id: addressId, ...fields,
    }) + '\n', command, requestId, 15000, msg => {
      if (command !== 'local-ssh-status' || msg.status !== 'accepted') return msg.status
      const v = msg.credential
      if (!v || Object.keys(v).sort().join(',') !== 'address,address_id,configured,device_id,role,scope_key,site_id,unreadable'
        || v.site_id !== siteId || v.device_id !== deviceId || v.address_id !== addressId
        || typeof v.configured !== 'boolean' || typeof v.unreadable !== 'boolean' || (v.configured && v.unreadable) || !['PRIMARY','BACKUP'].includes(v.role)
        || typeof v.scope_key !== 'string' || !/^[a-f0-9]{64}$/.test(v.scope_key)
        || typeof v.address !== 'string' || !/^[0-9a-fA-F:.]+$/.test(v.address)) {
        throw new Error('Invalid private local SSH target scope')
      }
      return Object.freeze(v)
    }, 'unconfirmed', opticalAction)
  }
  async function prepareRuntimeTerminal(deviceId, addressId, protocol) {
    if (!runtimeTerminalEnabled || !canonicalSite(deviceId) || !canonicalSite(addressId) || !['SSH','TELNET'].includes(protocol)) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    const context = { request_id: requestId, site_id: siteId, launch_id: launchId }
    const prepared = await runtimePrivateAction(JSON.stringify({
      command: 'prepare-runtime-terminal', ...context, device_id: deviceId, address_id: addressId, protocol,
    }) + '\n', 'runtime-terminal-prepare', requestId, 15000, msg => {
      if (msg.status !== 'prepared') return msg.status
      const scope = msg.scope
      if (!scope || Object.keys(scope).length !== 7 || scope.site_id !== siteId || scope.launch_id !== launchId
        || scope.device_id !== deviceId || scope.address_id !== addressId || scope.protocol !== protocol
        || !['PRIMARY','BACKUP'].includes(scope.role) || typeof scope.address !== 'string' || !isIP(scope.address)) {
        throw new Error('Invalid native terminal selection')
      }
      return Object.freeze({...scope})
    })
    if (typeof prepared === 'string') return prepared
    let consumed = false
    const exactId = value => typeof value === 'string' ? canonicalSite(value)
      : Number.isSafeInteger(value) && canonicalSite(String(value))
    const validateOpen = msg => {
      if (msg.status === 'failed') return msg.status
      const session = msg.session
      const state = msg.status === 'opened' ? 'OPEN' : 'DRAIN_UNCONFIRMED'
      if (!session || Object.keys(session).length !== 7 || !exactId(session.session_handle)
        || !exactId(session.device_id) || String(session.device_id) !== deviceId
        || !exactId(session.address_id) || String(session.address_id) !== addressId
        || (msg.status === 'opened' ? session.protocol !== protocol : !['SSH', 'TELNET'].includes(session.protocol))
        || session.role !== prepared.role || session.address !== prepared.address || session.state !== state)
        throw new Error('Native terminal open differs from exact selected target')
      return Object.freeze({...session})
    }
    const sendOpen = async line => {
      const pending = runtimePrivateAction(line, 'runtime-terminal-open', requestId, 45000, validateOpen)
      line = undefined
      const result = await pending
      if (typeof result === 'string' || result.state === 'OPEN') return result
      if (shutdown.requested() || childExited || protocolFailure) return 'unconfirmed'
      const query = new URLSearchParams({ site_id: prepared.site_id, requested_launch_id: prepared.launch_id })
      try {
        const response = await fetch(`http://127.0.0.1:${announced}/api/v2/integer/terminal/sessions/${result.session_handle}?${query}`, {
          method: 'DELETE', redirect: 'error', signal: AbortSignal.timeout(5000),
          headers: { 'X-NetConsole-Session': token },
        })
        if (response.status === 200 && response.headers.get('cache-control') === 'no-store') {
          const proof = await response.json()
          if (Object.keys(proof).length === 3 && proof.site_id === prepared.site_id
              && proof.launch_id === prepared.launch_id && proof.status === 'closed') return 'failed'
        } else {
          await response.body?.cancel()
        }
      } catch { /* The child still owns the exact handle until drain is confirmed. */ }
      if (shutdown.requested() || childExited || protocolFailure) return 'unconfirmed'
      const drain = Object.freeze({
        ...result, session_handle: String(result.session_handle), device_id: deviceId, address_id: addressId,
        site_id: prepared.site_id, launch_id: prepared.launch_id,
      })
      return Object.freeze({ status: 'unconfirmed', drain })
    }
    return {
      scope: prepared,
      provide: async credentials => {
        if (consumed || !credentials || Object.keys(credentials).length !== 3
          || !Number.isInteger(credentials.port) || credentials.port<1 || credentials.port>65535
          || typeof credentials.username !== 'string' || credentials.username.length>255
          || (protocol==='SSH' && !credentials.username.length) || credentials.username.includes('\0')
          || typeof credentials.password !== 'string' || !credentials.password.length || credentials.password.length>1024
          || credentials.password.includes('\0')) return 'failed'
        consumed=true
        let line=JSON.stringify({command:'provide-runtime-terminal-credential',request_id:requestId,scope:prepared,
          port:credentials.port,username:credentials.username,password:credentials.password,cols:120,rows:32})+'\n'
        const result = sendOpen(line)
        line=undefined
        return result
      },
      useSaved: async scopeKey=>{
        if (consumed || protocol!=='SSH' || !localSshConfiguration || typeof scopeKey!=='string' || !/^[a-f0-9]{64}$/.test(scopeKey)) return 'failed'
        consumed=true
        return sendOpen(JSON.stringify({command:'runtime-terminal-use-saved',request_id:requestId,
          scope:prepared,scope_key:scopeKey,cols:120,rows:32})+'\n')
      },
      cancel: async () => {
        if (consumed) return 'unconfirmed'
        consumed=true
        return runtimePrivateAction(JSON.stringify({command:'cancel-runtime-terminal',...context})+'\n',
          'runtime-terminal-cancel',requestId,15000,msg=>msg.status)
      },
    }
  }

  async function prepareConfigSaveForce(deviceId, addressId) {
    if (!configSaveForceEnabled || !canonicalSite(deviceId) || !canonicalSite(addressId)) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    const current = () => !shutdown.requested() && !childExited && !protocolFailure && launchId !== undefined
    const send = (command, id, fields, validate) => runtimePrivateAction(JSON.stringify({
      command, request_id: id, site_id: siteId, launch_id: launchId, device_id: deviceId, address_id: addressId, ...fields,
    }) + '\n', command, id, 15000, validate)
    return previewConfigSaveForce({
      siteId, launchId, deviceId, addressId, requestId, send, current,
      saved: localSshConfiguration,
      run: (prepared, dispatchId) => executeConfigSaveForce(baseUrl, token, prepared, dispatchId),
    })
  }

  async function startOpticalBatch(targets) {
    if (!runtimeCollectionOperations.includes('fit-ap') || !localSshConfiguration || !Array.isArray(targets)
      || !targets.length || targets.length > 1000) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    const line = JSON.stringify({ command:'start-fit-ap-batch', request_id:requestId, site_id:siteId, launch_id:launchId, targets }) + '\n'
    if (line.length > 256 * 1024) return 'failed'
    const result = await runtimePrivateAction(line,'start-fit-ap-batch',requestId,15000,msg => {
      return msg.status === 'accepted' ? Object.freeze({status:'accepted',batchId:requestId}) : msg.status
    })
    // An uncertain acknowledgement still belongs to this exact private
    // request. Never recover by adopting whichever older group is visible.
    return result === 'unconfirmed' ? Object.freeze({status:'unconfirmed',batchId:requestId}) : result
  }
  async function startMeshCycle(request) {
    const radioScoped = ['mr-channel-busy', 'mr-radio-statistics'].includes(request.operation)
    if (!meshCycleAvailable || !localSshConfiguration || !runtimeCollectionOperations.includes(request.operation) ||
      (radioScoped && (!request.target || request.targets !== undefined || ![1, 2, 3].includes(request.target.radio)))) return 'failed'
    const requestId=randomBytes(16).toString('hex')
    const line=JSON.stringify({command:'start-mesh-cycle',request_id:requestId,site_id:siteId,launch_id:launchId,
      operation:request.operation,...(request.targets?{targets:request.targets}:{target:request.target}),period_seconds:request.periodSeconds})+'\n'
    if(line.length>2048)return 'failed'
    return runtimePrivateAction(line,'mesh-cycle-start',requestId,15000,msg=>{
      if(!['accepted','failed'].includes(msg.status))throw new Error('Invalid Mesh-Link cycle start response')
      return msg.status==='accepted'?Object.freeze({status:'accepted',cycleId:requestId}):'failed'
    })
  }
  async function startConfigBatch(targets) {
    if (!runtimeCollectionOperations.includes('config-snapshot') || !localSshConfiguration || !Array.isArray(targets)
      || !targets.length || targets.length > 64) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    const line = JSON.stringify({ command:'start-config-batch', request_id:requestId, site_id:siteId, launch_id:launchId, targets }) + '\n'
    if (line.length > 32 * 1024) return 'failed'
    return runtimePrivateAction(line,'config-batch-start',requestId,15000,msg => {
      return msg.status === 'accepted' ? Object.freeze({status:'accepted',batchId:requestId}) : msg.status
    })
  }
  async function startAcResourceBatch(targets) {
    if (!runtimeCollectionOperations.includes('ac-fit-ap-resources') || !localSshConfiguration || !Array.isArray(targets)
      || !targets.length || targets.length > 1000) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    const line = JSON.stringify({ command:'start-ac-resource-batch', request_id:requestId, site_id:siteId, launch_id:launchId, targets }) + '\n'
    if (line.length > 256 * 1024) return 'failed'
    return runtimePrivateAction(line,'ac-resource-batch-start',requestId,15000,msg => {
      return validateAcResourceBatchStartResponse(msg, requestId)
    }, () => unconfirmedAcResourceBatchStart(requestId))
  }
  async function prepareRuntimeSftpDirectory(handle,directory,name) {
    if(!runtimeTerminalEnabled||!canonicalSite(handle)||typeof directory!=='string'||typeof name!=='string') return 'failed'
    const requestId=randomBytes(16).toString('hex')
    const scope=await runtimePrivateAction(JSON.stringify({command:'prepare-runtime-sftp-directory',
      request_id:requestId,site_id:siteId,launch_id:launchId,handle,directory,name})+'\n',
      'runtime-sftp-directory-prepare',requestId,10000,msg=>{
        if(msg.status!=='prepared')return msg.status
        if(!msg.scope||typeof msg.scope.target!=='string'||!msg.scope.session||String(msg.scope.session.session_handle)!==handle)
          throw new Error('Invalid native SFTP directory scope')
        return Object.freeze(msg.scope)
      })
    return typeof scope==='string'?scope:Object.freeze({requestId,scope})
  }
  async function prepareRuntimeSftpRename(handle,source,name) {
    if(!runtimeTerminalEnabled||!canonicalSite(handle)||typeof source!=='string'||typeof name!=='string') return 'failed'
    const requestId=randomBytes(16).toString('hex')
    const scope=await runtimePrivateAction(JSON.stringify({command:'prepare-runtime-sftp-rename',
      request_id:requestId,site_id:siteId,launch_id:launchId,handle,source,name})+'\n',
      'runtime-sftp-rename-prepare',requestId,10000,msg=>{
        if(msg.status!=='prepared')return msg.status
        if(!msg.scope||typeof msg.scope.target!=='string'||msg.scope.source!==source||!msg.scope.session||String(msg.scope.session.session_handle)!==handle)
          throw new Error('Invalid native SFTP source scope')
        return Object.freeze(msg.scope)
      })
    return typeof scope==='string'?scope:Object.freeze({requestId,scope})
  }
  async function prepareRuntimeSftpDelete(handle,source) {
    if(!runtimeTerminalEnabled||!canonicalSite(handle)||typeof source!=='string') return 'failed'
    const requestId=randomBytes(16).toString('hex')
    const scope=await runtimePrivateAction(JSON.stringify({command:'prepare-runtime-sftp-delete',
      request_id:requestId,site_id:siteId,launch_id:launchId,handle,source})+'\n',
      'runtime-sftp-delete-prepare',requestId,10000,msg=>{
        if(msg.status!=='prepared')return msg.status
        if(!msg.scope||msg.scope.source!==source||!msg.scope.session||String(msg.scope.session.session_handle)!==handle)
          throw new Error('Invalid native SFTP source scope')
        return Object.freeze(msg.scope)
      })
    return typeof scope==='string'?scope:Object.freeze({requestId,scope})
  }
  async function prepareRuntimeSftpUpload(handle,directory,name,length,digest) {
    if(!runtimeTerminalEnabled||!canonicalSite(handle)||typeof directory!=='string'||typeof name!=='string'
        ||!Number.isSafeInteger(length)||length<0||length>16*1024*1024||typeof digest!=='string'||!/^[a-f0-9]{64}$/.test(digest)) return 'failed'
    const requestId=randomBytes(16).toString('hex')
    const scope=await runtimePrivateAction(JSON.stringify({command:'prepare-runtime-sftp-upload',
      request_id:requestId,site_id:siteId,launch_id:launchId,handle,directory,name,length,digest})+'\n',
      'runtime-sftp-upload-prepare',requestId,10000,msg=>{
        if(msg.status!=='prepared')return msg.status
        if(!msg.scope||typeof msg.scope.target!=='string'||!msg.scope.session||String(msg.scope.session.session_handle)!==handle)
          throw new Error('Invalid native SFTP upload scope')
        return Object.freeze(msg.scope)
      })
    return typeof scope==='string'?scope:Object.freeze({requestId,scope})
  }
  async function prepareRuntimeCollection(operation, deviceId, addressId, radio, bindOpticalRecovery, opticalSelection) {
    if (!runtimeCollectionOperations.includes(operation) || !canonicalSite(deviceId) || !canonicalSite(addressId)) return 'failed'
    if (['mr-channel-busy', 'mr-radio-statistics'].includes(operation) ? ![1, 2, 3].includes(radio) : radio !== undefined) return 'failed'
    if (operation === 'fit-ap' ? !isFitApOpticalSelection(opticalSelection) : opticalSelection !== undefined) return 'failed'
    const requestId = randomBytes(16).toString('hex')
    const context = { operation, request_id: requestId, site_id: siteId, launch_id: launchId }
    const opticalAction = operation === 'fit-ap' ? { dispatchId: requestId } : undefined
    let requested = false, cancelled = false
    let recoverCapture
    if (opticalAction && bindOpticalRecovery) bindOpticalRecovery(async () => {
      if (requested) return (await recoverCapture?.()) === true
      const probeId = randomBytes(16).toString('hex')
      const status = await runtimePrivateAction(JSON.stringify({
        command: 'recover-fit-ap-preparation', ...context, request_id: probeId, dispatch_id: requestId,
        device_id: deviceId, address_id: addressId,
      }) + '\n', 'fit-ap-preparation-recovery', probeId, 10000, msg => {
        if (msg.status === 'cancelled' && actionUncertain?.opticalDispatch === requestId) actionUncertain = false
        return msg.status
      }, 'unconfirmed', { ...opticalAction, recovery: true })
      if (status !== 'cancelled') return false
      cancelled = true
      return true
    })
    const prepared = await runtimePrivateAction(JSON.stringify({
      command: 'prepare-runtime-collection', ...context, device_id: deviceId, address_id: addressId,
      ...(['mr-channel-busy', 'mr-radio-statistics'].includes(operation) ? { radio } : {}),
      ...(opticalSelection ? { optical_selection: opticalSelection } : {}),
    }) + '\n', 'runtime-collection-prepare', requestId, 15000, msg => {
      if (msg.status !== 'prepared') return msg.status
      const scope = validateFitApCredentialScope(msg.scope, siteId, launchId, operation)
      const selected = 'fit_ap_id' in scope ? scope.fit_ap_id : 'device_id' in scope ? scope.device_id : scope.ac_id
      if (selected !== deviceId || scope.address_id !== addressId || (opticalSelection
        && (scope.ac_id !== opticalSelection.ac_id || scope.role !== opticalSelection.role || scope.address !== opticalSelection.address))) {
        throw new Error('Runtime finite scope differs from selected target')
      }
      return scope
    }, 'unconfirmed', opticalAction)
    if (typeof prepared === 'string') return prepared
    const scope = prepared
    let provided = false, accepted = false
    const actions = {
      scope,
      ...(opticalAction && localSshConfiguration ? { localSshStatus: () => localSshAction('local-ssh-status', deviceId, addressId, {}, opticalAction) } : {}),
      provide: async credentials => {
        if (provided || cancelled) return 'failed'
        let line
        try { line = buildFitApCredentialCommand(scope, requestId, credentials, operation) }
        catch { return 'failed' }
        provided = true
        const status = await runtimePrivateAction(line, operation + '-credential', requestId, 5000, msg => msg.status, 'unconfirmed', opticalAction)
        line = undefined
        accepted = status === 'accepted'
        return status
      },
      provideSaved: async saved => {
        if (!localSshConfiguration || provided || cancelled || saved.configured !== true
            || saved.device_id !== deviceId || saved.address_id !== addressId || saved.site_id !== siteId
            || saved.role !== scope.role || saved.address !== scope.address) return 'failed'
        provided = true
        const status = await runtimePrivateAction(JSON.stringify({
          command:'local-ssh-use-prepared',request_id:requestId,site_id:siteId,launch_id:launchId,
          device_id:deviceId,address_id:addressId,scope_key:saved.scope_key,operation,scope,
        })+'\n','local-ssh-use-prepared',requestId,10000,msg=>msg.status,'unconfirmed',opticalAction)
        accepted = status === 'accepted'
        return status
      },
      collect: async () => {
        if (!accepted || requested || cancelled || shutdown.requested() || childExited || protocolFailure || actionPending || actionUncertain) return { status: 'failed' }
        requested = true
        try { return await collectApprovedFitApOptical(`http://127.0.0.1:${announced}`, token, scope, requestId, fetch, operation, radio) }
        catch { return { status: 'unconfirmed' } }
      },
      ...(['fit-ap','switch-lldp','switch-port-inventory','ac-fit-ap-resources','mr-mesh-link','mr-mesh-switch-history','mr-channel-busy','mr-radio-statistics','ac-mesh-link'].includes(operation) ? {recover:async(allowPrepared=false)=>{
        const meshPrepared=allowPrepared===true&&['mr-mesh-link','mr-mesh-switch-history','mr-channel-busy','mr-radio-statistics','ac-mesh-link'].includes(operation)
        if((!requested&&!meshPrepared)||shutdown.requested()||childExited||protocolFailure)return false
        const optical=operation==='fit-ap'
        const acResources=operation==='ac-fit-ap-resources'
        const targetKey=optical?'fit_ap_id':acResources?'ac_id':'device_id'
        const port=operation==='switch-port-inventory'
        const mesh=operation==='mr-mesh-link'||operation==='mr-mesh-switch-history'||operation==='mr-channel-busy'||operation==='mr-radio-statistics'||operation==='ac-mesh-link'
        const path=mesh?`${operation}/collect/recover`:optical?'fit-ap-optical/recover':acResources?'ac-fit-ap-resources/collect/recover':port?'switch-port-inventory/collect/recover':'switch-lldp/collect/recover'
        const requestHeader=mesh?(operation==='mr-mesh-link'?'X-NetConsole-MR-Mesh-Request':operation==='mr-mesh-switch-history'?'X-NetConsole-MR-Switch-History-Request':operation==='mr-channel-busy'?'X-NetConsole-MR-Channel-Busy-Request':operation==='mr-radio-statistics'?'X-NetConsole-MR-Radio-Statistics-Request':'X-NetConsole-AC-Mesh-Request'):optical?'X-NetConsole-Optical-Request':acResources?'X-NetConsole-AC-Resource-Request':port?'X-NetConsole-Switch-Port-Request':'X-NetConsole-Switch-Request'
        const query=new URLSearchParams({site_id:siteId,requested_launch_id:launchId,[targetKey]:deviceId,address_id:addressId})
        if (radio !== undefined) query.set('radio', String(radio))
        try {
          const response=await fetch(`http://127.0.0.1:${announced}/api/v2/integer/catalog/${path}?`+query,{
            method:'POST',redirect:'error',signal:AbortSignal.timeout(10000),
            headers:{'X-NetConsole-Session':token,[requestHeader]:requestId},
          })
          if(!response.ok||response.headers.get('cache-control')!=='no-store')return false
          const result=await readBoundBody(response)
          const drained=result?.site_id===siteId&&result?.launch_id===launchId&&result?.[targetKey]===deviceId
            &&result?.address_id===addressId&&(radio===undefined||result.radio===radio)&&result?.status==='drained'
          if(drained&&!requested)cancelled=true
          return drained
        }catch{return false}
      }} : {}),
      ...(['switch-lldp','switch-port-inventory'].includes(operation) ? {stop:async()=>{
        if(shutdown.requested()||childExited||protocolFailure)return undefined
        cancelled=true
        const port=operation==='switch-port-inventory'
        const query=new URLSearchParams({site_id:siteId,requested_launch_id:launchId,device_id:deviceId,address_id:addressId})
        try{
          const response=await fetch(`http://127.0.0.1:${announced}/api/v2/integer/catalog/${operation}/collect/stop?`+query,{
            method:'POST',redirect:'error',signal:AbortSignal.timeout(10000),
            headers:{'X-NetConsole-Session':token,[port?'X-NetConsole-Switch-Port-Request':'X-NetConsole-Switch-Request']:requestId},
          })
          if(![200,202].includes(response.status)||response.headers.get('cache-control')!=='no-store')return undefined
          const proof=await readBoundBody(response)
          if(String(proof?.site_id)!==siteId||proof.launch_id!==launchId||String(proof.device_id)!==deviceId
            ||String(proof.address_id)!==addressId||proof.operation!==(port?'SWITCH_PORT_INVENTORY':'SWITCH_LLDP')
            ||!canonicalSite(String(proof.task_id))||!canonicalSite(String(proof.session_id))
            ||!['ADMITTED','DISPATCH_CLAIMED','RUNNING','COMPLETED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(proof.state)
            ||!(proof.outcome===null||['OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(proof.outcome))
            ||!(proof.fact_count===null||Number.isSafeInteger(proof.fact_count)&&proof.fact_count>=0)
            ||!(proof.raw_receipt_sha256===null||typeof proof.raw_receipt_sha256==='string'&&/^[a-f0-9]{64}$/.test(proof.raw_receipt_sha256))
            ||proof.drain!==(response.status===200?'DRAINED':'DRAIN_PENDING')
            ||proof.drain==='DRAINED'&&!['COMPLETED','RAW_ONLY','FAILED','CANCELLED'].includes(proof.state))return undefined
          return Object.freeze({task_id:String(proof.task_id),session_id:String(proof.session_id),state:proof.state,outcome:proof.outcome,
            fact_count:proof.fact_count,raw_receipt_sha256:proof.raw_receipt_sha256,drain:proof.drain})
        }catch{return undefined}
      }} : {}),
      cancel: async () => {
        if (cancelled || requested) return 'unconfirmed'
        cancelled = true
        return runtimePrivateAction(JSON.stringify({ command: 'cancel-runtime-collection', ...context }) + '\n',
          'runtime-collection-cancel', requestId, 10000, msg => msg.status, 'unconfirmed', opticalAction)
      },
    }
    recoverCapture = actions.recover
    return actions
  }
  const fitApActions = credentialActions('fit-ap', () => fitApCredentialScope)
  const switchActions = credentialActions('switch-lldp', () => switchCredentialScope)
  const switchPortInventoryActions = credentialActions(
    'switch-port-inventory', () => switchPortInventoryCredentialScope,
  )
  const acResourceActions = credentialActions('ac-fit-ap-resources', () => acResourceCredentialScope)
  const mrMeshActions = credentialActions('mr-mesh-link', () => mrMeshCredentialScope)
  const acMeshActions = credentialActions('ac-mesh-link', () => acMeshCredentialScope)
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
        if (startupReason !== undefined) throw new Error('Unexpected output after Catalog startup refusal')
        if (msg?.event === 'startup-blocked' && surface === 'product' && !copyReadonly
            && announced === undefined && Object.keys(msg).length === 2
            && ['DATABASE_BUSY', 'DATABASE_SIDECARS_REQUIRE_REVIEW'].includes(msg.reason)) {
          startupReason = msg.reason
        } else if (msg?.event === 'listening' && Number.isInteger(msg.port) && announced === undefined
          && (fixedSelection ? canonicalSite(msg.site_id) : msg.site_id === undefined)) {
          const splitKeys = ['event', 'launch_id', 'port', 'requested_launch_id', 'site_choices', 'site_id']
          splitListeningCompatible = splitKeys.every(key => Object.hasOwn(msg, key))
            && Object.keys(msg).every(key => splitKeys.includes(key) || key === 'backend_build'
              && packagedSelection && readBackendBuildAnnouncement(msg.backend_build).status === 'VERIFIED')
          launchId = resolveCatalogListeningLaunchId(surface, requestedLaunchId, msg)
          if (surface === 'product' && packagedSelection && !copyReadonly) {
            backendBuild = readBackendBuildAnnouncement(msg.backend_build)
          }
          if (msg.config_save_force_schema_upgrade !== undefined) {
            if (surface !== 'product' || !fixedSelection || copyReadonly || msg.config_save_force_schema_upgrade !== true
                || msg.config_save_force_enabled !== undefined) {
              throw new Error('Invalid controlled configuration write schema upgrade capability')
            }
            configSaveForceSchemaUpgrade = true
          }
          if (msg.device_diagnostic_schema_upgrade !== undefined) {
            if (surface !== 'product' || !fixedSelection || copyReadonly || msg.device_diagnostic_schema_upgrade !== true) {
              throw new Error('Invalid device diagnostic schema upgrade capability')
            }
            deviceDiagnosticSchemaUpgrade = true
          }
          if (copyReadonly) {
            if (msg.stopped_copy_readonly !== true || msg.launch_id !== requestedLaunchId
                || msg.copy_reader_scope !== undefined || msg.export_directory !== undefined
                || msg.trackside_ap_export !== undefined || msg.stopped_site_copy_target !== undefined || msg.selected_stopped_copy !== undefined || msg.config_schema_upgrade !== undefined || msg.mr_switch_history_schema_upgrade !== undefined || msg.quick_ping_history_schema_upgrade !== undefined || msg.vehicle_quality_export_schema_upgrade !== undefined
                 || msg.import_site_id !== undefined || msg.import_preview !== undefined || msg.fit_ap_credential_scope !== undefined
                 || msg.switch_lldp_credential_scope !== undefined
                 || msg.switch_port_inventory_credential_scope !== undefined
                 || msg.ac_fit_ap_resources_credential_scope !== undefined
                 || msg.machine_transfer_source_id !== undefined
                 || msg.machine_transfer_generation_id !== undefined
                 || msg.machine_return_collection_results !== undefined || msg.machine_return_lldp_results !== undefined || msg.machine_return_optical_results !== undefined || msg.machine_runtime_heartbeat_return !== undefined || msg.machine_runtime_quick_ping_return !== undefined || msg.machine_runtime_syslog_return !== undefined || msg.machine_runtime_mr_mesh_return !== undefined || msg.machine_runtime_ac_mesh_return !== undefined || msg.machine_runtime_lldp_return !== undefined || msg.machine_runtime_optical_return !== undefined || msg.machine_runtime_base_return !== undefined || msg.selected_static_export !== undefined || msg.selected_static_import !== undefined || msg.selected_static_upgrade !== undefined) throw new Error('Invalid isolated copy reader surface')
          } else if (msg.stopped_copy_readonly !== undefined) {
            throw new Error('Unexpected stopped-copy selection')
          }
          announced = msg.port
          if (fixedSelection) {
            siteId = msg.site_id
            const choices = msg.site_choices ?? [siteId]
            if (requestedSiteId !== undefined && siteId !== requestedSiteId
                || !Array.isArray(choices) || choices.length < 1 || choices.length > 9
                || !choices.every(canonicalSite) || !choices.includes(siteId)
                || new Set(choices).size !== choices.length) throw new Error('Invalid owned Catalog roster')
            if (copyReadonly && (choices.length !== 1 || choices[0] !== siteId)) {
              throw new Error('Stopped copy cannot expose source roster')
            }
            siteChoices = choices
            if(msg.site_labels!==undefined){
              if(!msg.site_labels||typeof msg.site_labels!=='object'||Array.isArray(msg.site_labels)||
                Object.entries(msg.site_labels).some(([id,name])=>!siteChoices.includes(id)||!siteLabelValid(name)))
                throw new Error('Invalid verified native site labels')
              siteLabels=Object.freeze({...msg.site_labels})
            }
            if (msg.copy_reader_scope !== undefined) {
              const candidate = msg.copy_reader_scope
              if (surface !== 'product' || !candidate || Object.keys(candidate).sort().join(',') !== 'digest,directory,origin_binding,site_id'
                  || typeof candidate.digest !== 'string' || !/^[0-9a-f]{64}$/.test(candidate.digest)
                  || typeof candidate.origin_binding !== 'string' || !/^[0-9a-f]{64}$/.test(candidate.origin_binding)
                  || !canonicalSite(candidate.site_id) || typeof candidate.directory !== 'string'
                  || !isAbsolute(candidate.directory) || candidate.directory.includes('\0')
                  || candidate.directory.length > 2048) throw new Error('Invalid independently approved copy reader')
              copyReaderScope = Object.freeze({ digest: candidate.digest, siteId: candidate.site_id, directory: candidate.directory,
                originBinding: candidate.origin_binding })
            }
            if (msg.selected_static_export !== undefined) {
              if (msg.selected_static_export !== true || surface !== 'product' || copyReadonly) throw new Error('Invalid selected Static product scope')
              selectedStaticExport = true
            }
            if (msg.selected_static_import !== undefined) {
              if (msg.selected_static_import !== true || !selectedStaticExport || surface !== 'product' || copyReadonly) throw new Error('Invalid selected Static import scope')
              selectedStaticImport = true
            }
            if (msg.selected_static_upgrade !== undefined) {
              if (msg.selected_static_upgrade !== true || !selectedStaticExport || surface !== 'product' || copyReadonly) throw new Error('Invalid selected Static upgrade scope')
              selectedStaticUpgrade = true
            }
            if (msg.export_directory !== undefined) {
              if (typeof msg.export_directory !== 'string' || !isAbsolute(msg.export_directory)
                  || msg.export_directory.includes('\0') || msg.export_directory.length > 2048) {
                throw new Error('Invalid approved Static export folder')
              }
              exportDirectory = msg.export_directory
            }
            if (msg.trackside_ap_export !== undefined) {
              if (msg.trackside_ap_export !== true || !exportDirectory) throw new Error('Invalid approved trackside AP export scope')
              tracksideApExport = true
            }
            if (msg.stopped_site_copy_target !== undefined) {
              if (surface !== 'product' || typeof msg.stopped_site_copy_target !== 'string'
                  || !isAbsolute(msg.stopped_site_copy_target) || msg.stopped_site_copy_target.includes('\0')
                  || msg.stopped_site_copy_target.length > 2048) throw new Error('Invalid approved stopped-site copy target')
              stoppedSiteCopyTarget = msg.stopped_site_copy_target
            }
            if(msg.selected_stopped_copy!==undefined){
              if(surface!=='product'||msg.selected_stopped_copy!==true||copyReadonly)throw new Error('Invalid selected stopped-copy capability')
              selectedStoppedCopy=true
            }
            if (msg.config_schema_upgrade !== undefined) {
              if (surface !== 'product' || msg.config_schema_upgrade !== true) throw new Error('Invalid configuration upgrade capability')
              configSchemaUpgrade=true
            }
            if (msg.config_save_force_enabled !== undefined) {
              if (surface !== 'product' || copyReadonly || msg.config_save_force_enabled !== true) {
                throw new Error('Invalid controlled configuration write capability')
              }
              configSaveForceEnabled = true
            }
            if (msg.mr_switch_history_schema_upgrade !== undefined) {
              if(surface!=='product'||msg.mr_switch_history_schema_upgrade!==true||copyReadonly) throw new Error('Invalid MR switch history upgrade capability')
              mrSwitchHistorySchemaUpgrade=true
            }
            if (msg.quick_ping_history_schema_upgrade !== undefined) {
              if(surface!=='product'||msg.quick_ping_history_schema_upgrade!==true||copyReadonly) throw new Error('Invalid Quick Ping history upgrade capability')
              quickPingHistorySchemaUpgrade=true
            }
            if (msg.mr_mesh_link_current_schema_upgrade !== undefined) {
              if(surface!=='product'||msg.mr_mesh_link_current_schema_upgrade!==true||copyReadonly) throw new Error('Invalid MR Mesh-Link Current upgrade capability')
              mrMeshLinkCurrentSchemaUpgrade=true
            }
            if (msg.mr_radio_statistics_schema_upgrade !== undefined) {
              if (surface !== 'product' || msg.mr_radio_statistics_schema_upgrade !== true || copyReadonly) throw new Error('Invalid MR radio statistics upgrade capability')
              mrRadioStatisticsSchemaUpgrade = true
            }
            if (msg.mr_online_session_schema_upgrade !== undefined) {
              if(surface!=='product'||msg.mr_online_session_schema_upgrade!==true||copyReadonly) throw new Error('Invalid Online MR session upgrade capability')
              mrOnlineSessionSchemaUpgrade=true
            }
            if (msg.syslog_reporter_role_schema_upgrade !== undefined) {
              if(surface!=='product'||msg.syslog_reporter_role_schema_upgrade!==true||copyReadonly) throw new Error('Invalid Syslog reporter role upgrade capability')
              syslogReporterRoleSchemaUpgrade=true
            }
            if (msg.vehicle_quality_export_schema_upgrade !== undefined) {
              if (surface !== 'product' || msg.vehicle_quality_export_schema_upgrade !== true || copyReadonly) {
                throw new Error('Invalid vehicle quality export upgrade capability')
              }
              vehicleQualityExportSchemaUpgrade = true
            }
            if (msg.ac_mesh_link_history_schema_upgrade !== undefined) {
              if (surface !== 'product' || msg.ac_mesh_link_history_schema_upgrade !== true || copyReadonly) {
                throw new Error('Invalid AC Mesh-Link History upgrade capability')
              }
              acMeshLinkHistorySchemaUpgrade = true
            }
            if (msg.fit_ap_credential_scope !== undefined) {
              if (surface !== 'product') throw new Error('Unexpected optical credential scope')
              fitApCredentialScope = validateFitApCredentialScope(msg.fit_ap_credential_scope, siteId, launchId)
            }
            if (msg.switch_lldp_credential_scope !== undefined) {
              if (surface !== 'product') throw new Error('Unexpected switch credential scope')
              switchCredentialScope = validateFitApCredentialScope(msg.switch_lldp_credential_scope, siteId, launchId, 'switch-lldp')
            }
            if (msg.switch_port_inventory_credential_scope !== undefined) {
              if (surface !== 'product') throw new Error('Unexpected switch port credential scope')
              switchPortInventoryCredentialScope = validateFitApCredentialScope(
                msg.switch_port_inventory_credential_scope, siteId, launchId, 'switch-port-inventory',
              )
            }
            if (msg.ac_fit_ap_resources_credential_scope !== undefined) {
              if (surface !== 'product') throw new Error('Unexpected AC resource credential scope')
              acResourceCredentialScope = validateFitApCredentialScope(
                msg.ac_fit_ap_resources_credential_scope, siteId, launchId, 'ac-fit-ap-resources',
              )
            }
            if (msg.mr_mesh_link_credential_scope !== undefined) {
              if (surface !== 'product') throw new Error('Unexpected MR Mesh-Link credential scope')
              mrMeshCredentialScope = validateFitApCredentialScope(msg.mr_mesh_link_credential_scope, siteId, launchId, 'mr-mesh-link')
            }
            if (msg.ac_mesh_link_credential_scope !== undefined) {
              if (surface !== 'product') throw new Error('Unexpected AC Mesh-Link credential scope')
              acMeshCredentialScope = validateFitApCredentialScope(msg.ac_mesh_link_credential_scope, siteId, launchId, 'ac-mesh-link')
            }
            if (msg.local_ssh_configuration !== undefined) {
              if (surface !== 'product' || copyReadonly || msg.local_ssh_configuration !== true) throw new Error('Invalid local SSH configuration capability')
              localSshConfiguration = true
            }
            if (msg.runtime_terminal_enabled !== undefined) {
              if (surface !== "product" || copyReadonly || msg.runtime_terminal_enabled !== true) throw new Error("Invalid native terminal capability")
              runtimeTerminalEnabled = true
            }
            if (msg.runtime_collection_operations !== undefined) {
              const operations = msg.runtime_collection_operations
              if (surface !== 'product' || copyReadonly || !Array.isArray(operations)
                || new Set(operations).size !== operations.length
                || operations.some(operation => !['fit-ap','switch-lldp','switch-port-inventory','ac-fit-ap-resources','mr-mesh-link','mr-mesh-switch-history','mr-channel-busy','mr-radio-statistics','ac-mesh-link','config-snapshot','device-diagnostic'].includes(operation))) {
                throw new Error('Invalid trusted runtime finite operations')
              }
              runtimeCollectionOperations = Object.freeze([...operations])
            }
            if (msg.runtime_mesh_cycle !== undefined) {
              if (surface!=='product'||copyReadonly||msg.runtime_mesh_cycle!==true||!localSshConfiguration||
                !runtimeCollectionOperations.some(operation=>['mr-mesh-link','ac-mesh-link','mr-channel-busy','mr-radio-statistics'].includes(operation))) throw new Error('Invalid trusted native cycle capability')
              meshCycleAvailable=true
            }
            if (msg.import_site_id !== undefined || msg.import_preview !== undefined) {
              if (!canonicalSite(msg.import_site_id) || choices.includes(msg.import_site_id)) {
                throw new Error('Invalid approved Static import target')
              }
              importPreview = validateStaticImportPreview(msg.import_preview, msg.import_site_id)
              importSiteId = msg.import_site_id
            }
            if (msg.machine_transfer_source_id !== undefined || msg.machine_transfer_generation_id !== undefined) {
              if (!canonicalSite(msg.machine_transfer_source_id)
                  || !canonicalSite(msg.machine_transfer_generation_id)) {
                throw new Error('Invalid approved machine transfer scope')
              }
              machineTransferSourceId = msg.machine_transfer_source_id
              machineTransferGenerationId = msg.machine_transfer_generation_id
            }
            if (msg.machine_return_collection_results !== undefined) {
              if (msg.machine_return_collection_results !== true || !machineTransferSourceId
                  || !machineTransferGenerationId || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid independently approved machine return scope')
              }
              machineReturnCollectionResults = true
            }
            if (msg.machine_return_lldp_results !== undefined) {
              if (msg.machine_return_lldp_results !== true || !machineTransferSourceId
                  || !machineTransferGenerationId || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid independently approved LLDP return scope')
              }
              machineReturnLldpResults = true
            }
            if (msg.machine_runtime_heartbeat_return !== undefined) {
              if (msg.machine_runtime_heartbeat_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime Heartbeat return scope')
              }
              machineRuntimeHeartbeatReturn = true
            }
            if (msg.machine_runtime_quick_ping_return !== undefined) {
              if (msg.machine_runtime_quick_ping_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime Quick Ping return scope')
              }
              machineRuntimeQuickPingReturn = true
            }
            if (msg.machine_runtime_syslog_return !== undefined) {
              if (msg.machine_runtime_syslog_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime Syslog return scope')
              }
              machineRuntimeSyslogReturn = true
            }
            if (msg.machine_runtime_mr_mesh_return !== undefined) {
              if (msg.machine_runtime_mr_mesh_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime MrMesh return scope')
              }
              machineRuntimeMrMeshReturn = true
            }
            if (msg.machine_runtime_ac_mesh_return !== undefined) {
              if (msg.machine_runtime_ac_mesh_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime AcMesh return scope')
              }
              machineRuntimeAcMeshReturn = true
            }
            if (msg.machine_runtime_lldp_return !== undefined) {
              if (msg.machine_runtime_lldp_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime Lldp return scope')
              }
              machineRuntimeLldpReturn = true
            }
            if (msg.machine_runtime_optical_return !== undefined) {
              if (msg.machine_runtime_optical_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime Optical return scope')
              }
              machineRuntimeOpticalReturn = true
            }
            if (msg.machine_runtime_base_return !== undefined) {
              if (msg.machine_runtime_base_return !== true || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid enrolled runtime Base return scope')
              }
              machineRuntimeBaseReturn = true
            }
            if (msg.machine_return_optical_results !== undefined) {
              if (msg.machine_return_optical_results !== true || !machineTransferSourceId
                  || !machineTransferGenerationId || !exportDirectory || surface !== 'product') {
                throw new Error('Invalid independently approved optical return scope')
              }
              machineReturnOpticalResults = true
            }
          }
        } else if(msg?.event==='site-label-updated'){
          if(surface!=='product'||copyReadonly||announced===undefined||Object.keys(msg).sort().join(',')!=='event,launch_id,name,site_id'||
              msg.site_id!==siteId||msg.launch_id!==launchId||!siteLabelValid(msg.name))throw new Error('Invalid verified site label update')
          siteLabels=Object.freeze({...siteLabels,[siteId]:msg.name})
          for(const listener of siteLabelListeners){try{listener(siteLabels)}catch{/* UI listener cannot change owner */}}
        } else if (msg?.event === 'static-upgrade-preview') {
          if (actionPending && msg.event === actionPending.event && msg.request_id === actionPending.requestId) {
            if (msg.status==='preview' && msg.preview_id===actionPending.requestId && Object.keys(msg).length===5) {
              const p=msg.preview
              const allowed=['organizations','devices','management_addresses','ports','fit_ap_ac','rail_segments','fit_ap_segments','vehicles','vehicle_device_address_assignments','device_metadata','device_renames','device_retirements','device_replacements','organization_renames','organization_retirements','unattended_plan_changes','site_renames','device_metadata_confirmations','device_metadata_updates','fit_ap_ac_confirmations','fit_ap_segment_confirmations','fit_ap_controller_reassignments']
              if (!p || !['base_snapshot_sha256,counts,site_id,target_snapshot_sha256','base_snapshot_sha256,counts,review,site_id,target_snapshot_sha256'].includes(Object.keys(p).sort().join(',')) ||
                  p.site_id!==siteId || !/^[0-9a-f]{64}$/.test(p.base_snapshot_sha256) || !/^[0-9a-f]{64}$/.test(p.target_snapshot_sha256) ||
                  p.base_snapshot_sha256===p.target_snapshot_sha256 || !p.counts || Array.isArray(p.counts) ||
                  Object.keys(p.counts).length===0 || Object.keys(p.counts).some(k=>!allowed.includes(k) || !Number.isSafeInteger(p.counts[k]) || p.counts[k]<1) ||
                  Object.values(p.counts).reduce((a,b)=>a+b,0)>50000 || (p.review!==undefined&&(!Array.isArray(p.review)||p.review.length>8||p.review.some(r=>!Array.isArray(r)||r.length!==3||!['device_replacements','device_renames','device_retirements','organization_renames','organization_retirements','unattended_plan_changes','site_renames','device_metadata_confirmations','device_metadata_updates','fit_ap_ac_confirmations','fit_ap_segment_confirmations','fit_ap_controller_reassignments'].includes(r[0])||!r.slice(1).every(n=>typeof n==='string'&&[...n].length<=255))))) throw new Error('Invalid selected Static upgrade preview')
              settleAction(Object.freeze({previewId:msg.preview_id,preview:Object.freeze({...p,counts:Object.freeze({...p.counts})})}))
            } else if (['exists','failed','unchanged'].includes(msg.status)&&Object.keys(msg).length===3) settleAction(msg.status)
            else protocolFailure=true
          } else if (!actionUncertain) protocolFailure=true
        } else if (msg?.event === 'static-selected-preview') {
          if (actionPending && msg.event === actionPending.event && msg.request_id === actionPending.requestId) {
            if (msg.status === 'preview' && msg.preview_id === actionPending.requestId && Object.keys(msg).length === 5) {
              const preview = validateStaticImportPreview(msg.preview, msg.preview?.site_id)
              if (siteChoices.includes(preview.site_id)) throw new Error('Selected import targets existing site')
              settleAction(Object.freeze({ previewId: msg.preview_id, preview }))
            } else if (['exists', 'failed'].includes(msg.status) && Object.keys(msg).length === 3) settleAction(msg.status)
            else protocolFailure = true
          } else if (!actionUncertain) protocolFailure = true
        } else if (msg?.event === 'static-selected-import' || msg?.event === 'static-import') {
          const statuses = msg.event === 'static-selected-import' ? ['imported', 'exists', 'failed', 'unconfirmed']
            : ['imported', 'exists', 'failed']
          if (actionPending && msg.event === actionPending.event && msg.request_id === actionPending.requestId
              && Object.keys(msg).length === 3 && statuses.includes(msg.status)) {
            settleAction(msg.status)
          } else if (!actionUncertain) protocolFailure = true
        } else if (msg?.event === 'fit-ap-preparation-recovery') {
          if (actionPending?.event === msg.event && actionPending.requestId === msg.request_id
              && Object.keys(msg).length === 3 && ['cancelled', 'unconfirmed', 'failed'].includes(msg.status)) {
            settleAction(actionPending.validate(msg))
          } else if (!actionUncertain) protocolFailure = true
        } else if (['static-export', 'static-selected-export', 'static-upgrade-export','static-upgrade-apply','trackside-ap-export', 'machine-transfer-export',
          'machine-transfer-import', 'fit-ap-credential', 'switch-lldp-credential',
          'switch-port-inventory-credential', 'ac-fit-ap-resources-credential', 'mr-mesh-link-credential', 'mr-mesh-switch-history-credential', 'mr-channel-busy-credential', 'mr-radio-statistics-credential', 'ac-mesh-link-credential', 'config-snapshot-credential',
          'runtime-collection-prepare', 'runtime-collection-cancel', 'config-schema-prepare', 'selected-stopped-copy-prepare', 'selected-copy-reader-preview','copy-recovery-preview','copy-recovery-apply', 'runtime-terminal-prepare', 'runtime-terminal-open', 'runtime-terminal-cancel', 'runtime-sftp-upload-prepare', 'runtime-sftp-directory-prepare','runtime-sftp-rename-prepare','runtime-sftp-delete-prepare', 'local-ssh-status', 'local-ssh-save', 'local-ssh-reset','local-ssh-use-prepared', 'start-fit-ap-batch', 'config-batch-start', 'mesh-cycle-start', ...configSaveForceEvents].includes(msg?.event)) {
          const success = ['static-export', 'static-selected-export', 'static-upgrade-export', 'trackside-ap-export', 'machine-transfer-export'].includes(msg.event)
            ? 'saved' : ['static-upgrade-apply', 'machine-transfer-import'].includes(msg.event) ? 'imported' : 'accepted'
          const runtimeStatuses = configSaveForceEvents.has(msg.event) ? (msg.event === 'preview-config-save-force' ? ['previewed','failed']
            : msg.event === 'confirm-config-save-force' ? ['prepared','failed']
              : ['cancel-config-save-force','recover-config-save-force'].includes(msg.event) ? ['drained','unconfirmed','failed'] : ['accepted','failed'])
            : msg.event==='copy-recovery-preview'?['prepared','exists','failed']:msg.event==='copy-recovery-apply'?['saved','exists','failed','unconfirmed']:['runtime-sftp-upload-prepare','runtime-sftp-directory-prepare','runtime-sftp-rename-prepare','runtime-sftp-delete-prepare'].includes(msg.event)?['prepared','exists','failed']:['runtime-collection-prepare','runtime-terminal-prepare','config-schema-prepare','selected-stopped-copy-prepare','selected-copy-reader-preview'].includes(msg.event) ? ['prepared','failed']
            : ['runtime-collection-cancel','runtime-terminal-cancel'].includes(msg.event) ? ['cancelled','unconfirmed','failed']
              : msg.event === 'runtime-terminal-open' ? ['opened','unconfirmed','failed'] : null
          if (actionPending && msg.event === actionPending.event && msg.request_id === actionPending.requestId
              && (runtimeStatuses || (msg.event.endsWith('-credential') ? [success, 'failed']
                : [success, 'exists', ...(['static-upgrade-apply','static-upgrade-export','static-selected-export'].includes(msg.event) ? ['unconfirmed'] : msg.event === 'machine-transfer-export' ? ['unchanged', 'recovered', 'unsupported_static_extension', 'unconfirmed'] : msg.event === 'machine-transfer-import' ? ['metadata_upgrade_required', 'metadata_conflict', 'unconfirmed'] : []), 'failed'])).includes(msg.status)) {
            if (actionPending.validate) {
              const expectedKeys = (msg.event === 'preview-config-save-force' && msg.status === 'previewed') ? 4
                : (msg.event === 'confirm-config-save-force' && msg.status === 'prepared') ? 6
                  : (['runtime-collection-prepare','runtime-terminal-prepare','config-schema-prepare','runtime-sftp-upload-prepare','runtime-sftp-directory-prepare','runtime-sftp-rename-prepare','runtime-sftp-delete-prepare','selected-stopped-copy-prepare','selected-copy-reader-preview','copy-recovery-preview'].includes(msg.event) && msg.status === 'prepared')
                || (msg.event === 'runtime-terminal-open' && ['opened', 'unconfirmed'].includes(msg.status)) || (msg.event==='local-ssh-status' && msg.status==='accepted') ? 4 : 3
              if (Object.keys(msg).length !== expectedKeys) throw new Error('Unexpected private runtime response')
              settleAction(actionPending.validate(msg))
            } else settleAction(msg.status)
          } else if (!actionUncertain) protocolFailure = true
        } else if (msg?.event === 'ac-resource-batch-start') {
          if (actionPending && msg.request_id === actionPending.requestId) {
            try {
              settleAction(actionPending.validate(msg))
            } catch { protocolFailure = true }
          } else if (!actionUncertain) protocolFailure = true
        } else if (msg?.event === 'config-schema-upgrade') {
          if (!configUpgradeRequest || configUpgradeRequest.status!==undefined || msg.request_id!==configUpgradeRequest.requestId
              || Object.keys(msg).length!==3 || !['upgraded','rolled_back','failed','unconfirmed'].includes(msg.status)) protocolFailure=true
          else configUpgradeRequest.status=msg.status
        } else if (msg?.event === 'stopped-site-copy') {
          if (!copyRequest || copyRequest.status !== undefined || msg.request_id !== copyRequest.requestId
              || Object.keys(msg).length !== 3 || !['saved', 'exists', 'failed', 'unconfirmed'].includes(msg.status)) {
            protocolFailure = true
          } else copyRequest.status = msg.status
        } else if (msg?.event === 'closed' && shutdown.requested() && !closedEvent
            && Object.keys(msg).length === 1) closedEvent = true
        else protocolFailure = true
      } catch { protocolFailure = true }
    }
  })
  const statusListeners = new Set()
  const acceptsHealthProbe = () => !childExited && !protocolFailure && !shutdown.requested()
  const readOwnedReadiness = signal => readCatalogReadiness({
    port: announced, token, launchId, siteId, signal, copyReadonly,
  })
  const getCatalogReadCapability = async () => {
    if (!acceptsHealthProbe()) throw new Error('Catalog child no longer current')
    const { catalogReadCapability } = await readOwnedReadiness(AbortSignal.timeout(2000))
    if (!acceptsHealthProbe()) throw new Error('Catalog child no longer current')
    if (!catalogReadCapability || !splitListeningCompatible) throw new Error('Catalog split read capability changed')
    return catalogReadCapability
  }
  const getBackendStatus = async () => {
    if (childExited && childExitClean && closedEvent && !protocolFailure && (!copyReadonly || buffered.length === 0)) return { state: 'stopped' }
    if (!acceptsHealthProbe() || announced === undefined || launchId === undefined) {
      return { state: 'failed' }
    }
    try {
      const { baseUrl } = await readOwnedReadiness(AbortSignal.timeout(2000))
      return acceptsHealthProbe() ? { state: 'ready', baseUrl } : { state: 'failed' }
    } catch { return { state: 'failed' } }
  }
  const getBackendBuild = async () => {
    if (backendBuild === unknownBackendBuild) return unknownBackendBuild
    const status = await getBackendStatus()
    return status.state === 'ready' && acceptsHealthProbe() ? backendBuild : unknownBackendBuild
  }
  const observeStablePrimaryWriter = onStable => {
    const controller = new AbortController()
    const { signal } = controller
    const active = () => !signal.aborted && acceptsHealthProbe() && !copyRequest && !configUpgradeRequest
    let consecutive = 0
    let timer
    const schedule = () => {
      if (active()) timer = setTimeout(check, 10_000).unref()
    }
    async function check() {
      if (!active()) return
      try {
        const readiness = await readOwnedReadiness(AbortSignal.any([signal, AbortSignal.timeout(2000)]))
        consecutive = readiness.primaryWriter ? consecutive + 1 : 0
      } catch { consecutive = 0 }
      // Refill one restart after a sustained writable period on this exact child.
      if (active() && consecutive === 3) onStable()
      else schedule()
    }
    schedule()
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }
  const onBackendStatusChanged = listener => {
    statusListeners.add(listener)
    return () => statusListeners.delete(listener)
  }
  let unexpectedExit = false
  child.once(copyReadonly ? 'close' : 'exit', (code, signal) => {
    childExited = true
    childExitClean = code === 0 && signal === null
    startupRefusalExited = code === 1 && signal === null
    unexpectedExit = !shutdown.requested() && !protocolFailure && !copyRequest && !configUpgradeRequest
    for (const listener of statusListeners) {
      try { listener({ state: childExitClean && closedEvent && !protocolFailure && (!copyReadonly || buffered.length === 0) ? 'stopped' : 'failed' }) } catch { /* owner closed */ }
    }
    statusListeners.clear()
    if (actionPending) actionUncertain = true
    settleAction('unconfirmed')
  })
  try {
    child.stdin.write(JSON.stringify({
      schema: 1, profile, ...selectionWire, session_token: token, launch_id: requestedLaunchId,
    }) + '\n')
    const deadline = AbortSignal.timeout(timeoutMs)
    while (!deadline.aborted && !protocolFailure && !childExited && startupReason === undefined) {
      if (announced !== undefined && siteId !== undefined && launchId !== undefined) {
        try {
          const { baseUrl, primaryWriter, catalogReadCapability } = await readOwnedReadiness(deadline)
          if (catalogReadCapability && !splitListeningCompatible) throw new Error('Catalog split listening capabilities conflict')
          if (!protocolFailure && !childExited) return Object.freeze({
            baseUrl, launchId, siteId, token, siteChoices: Object.freeze([...siteChoices]),
            ...(surface === 'product' && catalogReadCapability ? { getCatalogReadCapability } : {}),
            get siteLabels(){return siteLabels},onSiteLabelsChanged,
            getBackendStatus, getBackendBuild, onBackendStatusChanged, copyReadonly,
            ...(surface === 'product' && primaryWriter && !copyReadonly
              ? { interruptedWriterExited: () => unexpectedExit, observeStablePrimaryWriter } : {}),
            get copyReaderScope(){return copyReaderScope},
            ...(selectedStaticExport ? { exportSelectedStatic } : {}),
            ...(selectedStaticImport ? { previewSelectedStatic, importSelectedStatic } : {}),
            ...(selectedStaticUpgrade ? {exportSelectedStaticUpgrade,previewSelectedStaticUpgrade,applySelectedStaticUpgrade} : {}),
            ...(exportDirectory ? { exportDirectory, exportStaticSnapshot } : {}),
            ...(machineTransferSourceId && machineTransferGenerationId && exportDirectory ? {
              machineTransferDirectory: exportDirectory, machineTransferSourceId, machineTransferGenerationId,
              exportMachineTransfer, importMachineTransfer,
              ...(machineReturnCollectionResults ? { exportMachineReturn } : {}),
              ...(machineReturnLldpResults ? { exportMachineLldpReturn } : {}),
              ...(machineReturnOpticalResults ? { exportMachineOpticalReturn } : {}),
            } : {}),
            ...(machineRuntimeHeartbeatReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineHeartbeatReturn, importMachineHeartbeatReturn,
            } : {}),
            ...(machineRuntimeQuickPingReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineQuickPingReturn, importMachineQuickPingReturn,
            } : {}),
            ...(machineRuntimeSyslogReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineSyslogReturn, importMachineSyslogReturn,
            } : {}),
            ...(machineRuntimeMrMeshReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineMrMeshReturn, importMachineMrMeshReturn,
            } : {}),
            ...(machineRuntimeAcMeshReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineAcMeshReturn, importMachineAcMeshReturn,
            } : {}),
            ...(machineRuntimeLldpReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineRuntimeLldpReturn, importMachineRuntimeLldpReturn,
            } : {}),
            ...(machineRuntimeOpticalReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineRuntimeOpticalReturn, importMachineRuntimeOpticalReturn,
            } : {}),
            ...(machineRuntimeBaseReturn && exportDirectory ? {
              machineTransferDirectory: exportDirectory, exportMachineRuntimeBaseReturn, importMachineRuntimeBaseReturn,
            } : {}),
            ...(tracksideApExport ? { exportTracksideApWorkbook } : {}),
            ...(stoppedSiteCopyTarget ? { stoppedSiteCopyTarget, copyStoppedSite } : {}),
            ...(selectedStoppedCopy ? {prepareSelectedStoppedCopy,previewSelectedCopyReader,prepareCopyRecovery} : {}),
            ...(configSchemaUpgrade ? {prepareConfigSchemaUpgrade} : {}),
            ...(configSaveForceSchemaUpgrade ? {prepareConfigSaveForceSchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'CONFIG_SAVE_FORCE_SCHEMA_V1')} : {}),
            ...(deviceDiagnosticSchemaUpgrade ? {prepareDeviceDiagnosticSchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'DEVICE_DIAGNOSTIC_SCHEMA_V1')} : {}),
            ...(mrSwitchHistorySchemaUpgrade ? {prepareMrSwitchHistorySchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'MR_SWITCH_HISTORY_SCHEMA_V1')} : {}),
            ...(quickPingHistorySchemaUpgrade ? {prepareQuickPingHistorySchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'QUICK_PING_HISTORY_SCHEMA_V1')} : {}),
            ...(mrMeshLinkCurrentSchemaUpgrade ? {prepareMrMeshLinkCurrentSchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'MR_MESH_LINK_CURRENT_SCHEMA_V1')} : {}),
            ...(mrRadioStatisticsSchemaUpgrade ? {prepareMrRadioStatisticsSchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'MR_RADIO_STATISTICS_SCHEMA_V1')} : {}),
            ...(mrOnlineSessionSchemaUpgrade ? {prepareMrOnlineSessionSchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'MR_ONLINE_SESSION_SCHEMA_V1')} : {}),
            ...(syslogReporterRoleSchemaUpgrade ? {prepareSyslogReporterRoleSchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'SYSLOG_REPORTER_ROLE_SCHEMA_V1')} : {}),
            ...(vehicleQualityExportSchemaUpgrade ? {prepareVehicleQualityExportSchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'VEHICLE_QUALITY_EXPORT_SCHEMA_V1')} : {}),
            ...(acMeshLinkHistorySchemaUpgrade ? {prepareAcMeshLinkHistorySchemaUpgrade:parent=>prepareConfigSchemaUpgrade(parent,'AC_MESH_LINK_HISTORY_SCHEMA_V1')} : {}),
            get configSchemaUpgradeConfirmed() {return (configSchemaUpgrade||configSaveForceSchemaUpgrade||deviceDiagnosticSchemaUpgrade||mrSwitchHistorySchemaUpgrade||quickPingHistorySchemaUpgrade||mrMeshLinkCurrentSchemaUpgrade||mrOnlineSessionSchemaUpgrade||mrRadioStatisticsSchemaUpgrade||syslogReporterRoleSchemaUpgrade||vehicleQualityExportSchemaUpgrade||acMeshLinkHistorySchemaUpgrade)&&configUpgradeRequest?.status==='upgraded'&&childExited&&childExitClean&&closedEvent&&!protocolFailure},


            ...(importSiteId && importPreview ? { importSiteId, importPreview, importStaticSnapshot } : {}),
            ...(fitApCredentialScope ? { fitApCredentialScope, provideFitApCredential: fitApActions.provide,
              collectFitApOptical: fitApActions.collect } : {}),
            ...(switchCredentialScope ? { switchCredentialScope, provideSwitchCredential: switchActions.provide,
              collectSwitchLldp: switchActions.collect } : {}),
            ...(switchPortInventoryCredentialScope ? {
              switchPortInventoryCredentialScope,
              provideSwitchPortInventoryCredential: switchPortInventoryActions.provide,
              collectSwitchPortInventory: switchPortInventoryActions.collect,
            } : {}),
            ...(acResourceCredentialScope ? { acResourceCredentialScope, provideAcResourceCredential: acResourceActions.provide,
              collectAcResource: acResourceActions.collect } : {}),
            ...(mrMeshCredentialScope ? { mrMeshCredentialScope, provideMrMeshCredential: mrMeshActions.provide,
              collectMrMesh: mrMeshActions.collect } : {}),
            ...(acMeshCredentialScope ? { acMeshCredentialScope, provideAcMeshCredential: acMeshActions.provide,
              collectAcMesh: acMeshActions.collect } : {}),
            ...(runtimeCollectionOperations.length ? { runtimeCollectionOperations, prepareRuntimeCollection } : {}),
            ...(configSaveForceEnabled ? { configSaveForceEnabled: true, prepareConfigSaveForce } : {}),
            ...(localSshConfiguration && runtimeCollectionOperations.includes('fit-ap') ? { startOpticalBatch } : {}),
            ...(localSshConfiguration && runtimeCollectionOperations.includes('ac-fit-ap-resources') ? { startAcResourceBatch } : {}),
            ...(localSshConfiguration && runtimeCollectionOperations.includes('config-snapshot') ? { startConfigBatch } : {}),
            ...(meshCycleAvailable ? { startMeshCycle } : {}),
            ...(localSshConfiguration ? {
              localSshStatus: (deviceId,addressId) => localSshAction('local-ssh-status',deviceId,addressId),
              saveLocalSsh: (scope,credentials) => localSshAction('local-ssh-save',scope.device_id,scope.address_id,{
                scope_key:scope.scope_key,replace_existing:scope.configured || scope.unreadable,port:credentials.port,username:credentials.username,password:credentials.password,
              }),
              resetLocalSsh: scope => localSshAction('local-ssh-reset',scope.device_id,scope.address_id,{scope_key:scope.scope_key}),
            } : {}),
            ...(runtimeTerminalEnabled ? { runtimeTerminalEnabled, prepareRuntimeTerminal, prepareRuntimeSftpUpload,prepareRuntimeSftpDirectory,prepareRuntimeSftpRename,prepareRuntimeSftpDelete } : {}), close: shutdown.close,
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
    try { await shutdown.closeUnpresented(startupReason !== undefined); childClosed = true } catch { /* No force-kill or new owner. */ }
    throw Object.assign(new Error('Persistent V2 Catalog start unconfirmed'), {
      childClosed, ...(!childClosed ? { retryClose: shutdown.closeUnpresented } : {}),
      ...(childClosed && startupRefusalExited && !protocolFailure && buffered.length === 0 && startupReason !== undefined ? { startupReason } : {}),
    })
  }
}
