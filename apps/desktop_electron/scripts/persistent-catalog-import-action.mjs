const counts = ['organizations', 'devices', 'management_addresses', 'ports', 'fit_ap_ac', 'rail_segments', 'fit_ap_segments', 'vehicles']
const keys = ['site_id', 'display_name', 'filename', 'snapshot_schema', 'snapshot_sha256', 'has_syslog_settings', ...counts]
const schemaKeys = value => [...keys,
  ...(value.snapshot_schema === 5 || value.snapshot_schema === 6 ? ['device_metadata'] : []),
  ...(value.snapshot_schema === 6 ? ['organization_retirements'] : []),
  ...(value.snapshot_schema === 7 ? ['unattended_plan_options','unattended_plan_targets',
    ...(Object.hasOwn(value,'device_metadata')?['device_metadata']:[]),
    ...(Object.hasOwn(value,'organization_retirements')?['organization_retirements']:[])] : []),
  ...(value.snapshot_schema === 8 ? ['device_engineering_attributes',
    ...(Object.hasOwn(value,'device_metadata')?['device_metadata']:[]),
    ...(Object.hasOwn(value,'organization_retirements')?['organization_retirements']:[]),
    ...(Object.hasOwn(value,'unattended_plan_options')?['unattended_plan_options','unattended_plan_targets']:[])] : []),
  ...(value.snapshot_schema === 9 ? ['vehicle_device_address_assignments',
    ...['device_metadata', 'organization_retirements', 'device_engineering_attributes'].filter(key => Object.hasOwn(value, key)),
    ...(Object.hasOwn(value, 'unattended_plan_options') ? ['unattended_plan_options', 'unattended_plan_targets'] : [])] : []),
  ...([10, 11].includes(value.snapshot_schema) ? [
    ...['device_metadata', 'organization_retirements', 'device_engineering_attributes',
      'vehicle_device_address_assignments'].filter(key => Object.hasOwn(value, key)),
    ...(Object.hasOwn(value, 'unattended_plan_options') ? ['unattended_plan_options', 'unattended_plan_targets'] : [])] : []),
  ...(value.snapshot_schema === 12 ? ['device_replacements',
    ...['device_metadata', 'organization_retirements', 'device_engineering_attributes',
      'vehicle_device_address_assignments'].filter(key => Object.hasOwn(value, key)),
    ...(Object.hasOwn(value,'unattended_plan_options')?['unattended_plan_options','unattended_plan_targets']:[])] : []),
  ...(value.snapshot_schema === 13 ? ['unattended_plan_options', 'unattended_plan_targets', 'unattended_plan_ac_targets',
    ...['device_metadata', 'organization_retirements', 'device_engineering_attributes', 'device_replacements',
      'vehicle_device_address_assignments'].filter(key => Object.hasOwn(value, key))] : []),
  ...(value.snapshot_schema === 14 ? ['fit_ap_assignment_periods',
    ...['device_metadata', 'organization_retirements', 'device_engineering_attributes', 'device_replacements',
      'vehicle_device_address_assignments', 'unattended_plan_ac_targets'].filter(key => Object.hasOwn(value, key)),
    ...(Object.hasOwn(value, 'unattended_plan_options') ? ['unattended_plan_options', 'unattended_plan_targets'] : [])] : []),
  ...(value.snapshot_schema >= 15 && value.snapshot_schema <= 20 ? [
    ...(value.snapshot_schema === 15 ? ['unattended_plan_options', 'unattended_plan_targets', 'unattended_plan_switch_targets'] : [
      ...(value.snapshot_schema === 16 || Object.hasOwn(value, 'fit_ap_segment_assignment_periods') ? ['fit_ap_segment_assignment_periods'] : []),
      ...(Object.hasOwn(value, 'unattended_plan_options') ? ['unattended_plan_options', 'unattended_plan_targets'] : []),
      ...(Object.hasOwn(value, 'unattended_plan_switch_targets') ? ['unattended_plan_switch_targets'] : []),
    ]),
    ...(value.snapshot_schema === 17 || value.snapshot_schema >= 18 && Object.hasOwn(value, 'management_address_periods')
      ? ['management_address_periods'] : []),
    ...(value.snapshot_schema >= 18 ? ['fit_ap_point_metadata'] : []),
    ...(value.snapshot_schema >= 19 ? ['fit_ap_station_overrides'] : []),
    ...(value.snapshot_schema === 20 ? ['fit_ap_point_directions'] : []),
    ...['device_metadata', 'organization_retirements', 'device_engineering_attributes', 'device_replacements',
      'vehicle_device_address_assignments', 'unattended_plan_ac_targets', 'fit_ap_assignment_periods'].filter(key => Object.hasOwn(value, key))] : [])
].sort().join(',')
const importResults = new Set(['imported', 'exists', 'failed', 'unconfirmed'])

/** Main must not treat an untyped child response as a successful import. */
export function normalizeStaticImportResult(value) {
  return typeof value === 'string' && importResults.has(value) ? value : 'unconfirmed'
}

/** Private child-to-Main summary only. It never provides authority or an input path. */
export function validateStaticImportPreview(value, siteId) {
  if ([21, 22, 23, 24, 25, 29].includes(value?.snapshot_schema)) {
    const {base_snapshot_schema: baseSchema, vehicle_operating_stations: stations,
      vehicle_operating_segments: segments, device_organization_periods: organizationPeriods,
      fit_ap_controller_transitions: controllerTransitions,
      unattended_plan_dedicated_targets: dedicatedTargets, fit_ap_mac_periods: macPeriods,
      unattended_plan_radio_targets: radioTargets, ...base} = value
    validateBaseStaticImportPreview({...base, snapshot_schema: baseSchema}, siteId, true)
    const baseCount = Object.entries(base).reduce((sum, [key, item]) => sum + (Number.isSafeInteger(item)
      && !['snapshot_schema', 'fit_ap_station_overrides', 'fit_ap_point_directions'].includes(key) ? item : 0), 0)
    const schema = value.snapshot_schema
    const hasVehicleScope = Object.hasOwn(value, 'vehicle_operating_stations') || Object.hasOwn(value, 'vehicle_operating_segments')
    const hasOrganizationPeriods = Object.hasOwn(value, 'device_organization_periods')
    const hasControllerTransitions = Object.hasOwn(value, 'fit_ap_controller_transitions')
    const hasDedicatedTargets = Object.hasOwn(value, 'unattended_plan_dedicated_targets')
    const hasMacPeriods = Object.hasOwn(value, 'fit_ap_mac_periods')
    const hasRadioTargets = Object.hasOwn(value, 'unattended_plan_radio_targets')
    if ((schema === 21 || hasVehicleScope) && (
          !Number.isSafeInteger(stations) || stations < 0 || stations > Math.min(5000, base.organizations * base.vehicles)
          || !Number.isSafeInteger(segments) || segments < 0 || segments > Math.min(5000, base.rail_segments * base.vehicles))
        || schema === 21 && hasOrganizationPeriods
        || (schema === 22 || hasOrganizationPeriods) && (!Number.isSafeInteger(organizationPeriods) || organizationPeriods < 1 || base.devices < 1)
        || schema < 23 && hasControllerTransitions
        || (schema === 23 || hasControllerTransitions) && (!Number.isSafeInteger(controllerTransitions) || controllerTransitions < 1 || base.fit_ap_ac < 1)
        || schema === 24 && !hasDedicatedTargets || schema < 24 && hasDedicatedTargets
        || schema === 25 && !hasMacPeriods || schema < 25 && hasMacPeriods
        || hasMacPeriods && (!Number.isSafeInteger(macPeriods) || macPeriods < 1 || base.fit_ap_ac < 1)
        || hasDedicatedTargets && (base.unattended_plan_options === undefined || !Number.isSafeInteger(dedicatedTargets)
          || dedicatedTargets < 0 || dedicatedTargets > Math.min(32, base.devices)
          || base.unattended_plan_options === 0 && dedicatedTargets !== 0)
        || (schema === 29) !== hasRadioTargets
        || hasRadioTargets && (base.unattended_plan_options === undefined || !Number.isSafeInteger(radioTargets)
          || radioTargets < 0 || radioTargets > Math.min(1, base.devices, base.management_addresses)
          || radioTargets === 1 && (base.unattended_plan_options !== 1 || base.unattended_plan_targets !== 0
            || (base.unattended_plan_ac_targets ?? 0) !== 0 || (base.unattended_plan_switch_targets ?? 0) !== 0
            || (dedicatedTargets ?? 0) !== 0))
        || baseCount + (stations ?? 0) + (segments ?? 0) + (organizationPeriods ?? 0)
          + (controllerTransitions ?? 0) + (dedicatedTargets ?? 0) + (macPeriods ?? 0) + (radioTargets ?? 0) > 50000) {
      throw new Error('Invalid approved Static import preview')
    }
    return Object.freeze({...value})
  }
  return validateBaseStaticImportPreview(value, siteId)
}

function validateBaseStaticImportPreview(value, siteId, scoped = false) {
  if (!value || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).sort().join(',') !== schemaKeys(value) || value.site_id !== siteId
      || typeof siteId !== 'string' || !/^[1-9][0-9]{0,18}$/.test(siteId) || BigInt(siteId) > 9223372036854775807n
      || typeof value.display_name !== 'string' || [...value.display_name].length < 1
      || [...value.display_name].length > 255 || /\p{C}/u.test(value.display_name)
      || typeof value.filename !== 'string' || !/^[A-Za-z0-9_\u3400-\u4dbf\u4e00-\u9fff-](?:[A-Za-z0-9_\u3400-\u4dbf\u4e00-\u9fff -]{0,94}[A-Za-z0-9_\u3400-\u4dbf\u4e00-\u9fff-])?\.json$/u.test(value.filename)
      || /^(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.json$/i.test(value.filename)
      || (![3, 4, 5, 6, 7, 8, 9, 12, 13, 14, 15, 16, 17, 18, 19, 20].includes(value.snapshot_schema)
        && !(scoped && [10, 11].includes(value.snapshot_schema))) || typeof value.snapshot_sha256 !== 'string'
      || !/^[0-9a-f]{64}$/.test(value.snapshot_sha256)
      || typeof value.has_syslog_settings !== 'boolean' || (value.snapshot_schema === 3 && value.has_syslog_settings)
      || !counts.every(key => Number.isSafeInteger(value[key]) && value[key] >= 0 && value[key] <= 50000)
      || ((value.snapshot_schema===5 || value.snapshot_schema===6 || Object.hasOwn(value,"device_metadata")) && (!Number.isSafeInteger(value.device_metadata) || value.device_metadata<0 || value.device_metadata>value.devices || !value.has_syslog_settings))
      || ((value.snapshot_schema===6 || Object.hasOwn(value,"organization_retirements")) && (!Object.hasOwn(value,"device_metadata") || !Number.isSafeInteger(value.organization_retirements) || value.organization_retirements<0 || value.organization_retirements>value.organizations))
      || ((value.snapshot_schema===7 || Object.hasOwn(value,'unattended_plan_options')) && (!value.has_syslog_settings || !Number.isSafeInteger(value.unattended_plan_options)
        || value.unattended_plan_options<0 || value.unattended_plan_options>1 || !Number.isSafeInteger(value.unattended_plan_targets)
        || value.unattended_plan_targets<0 || value.unattended_plan_targets>128 || (value.unattended_plan_options===0&&value.unattended_plan_targets!==0)))
      || ((value.snapshot_schema===8 || Object.hasOwn(value,'device_engineering_attributes')) && (!Number.isSafeInteger(value.device_engineering_attributes) || value.device_engineering_attributes<0 || value.device_engineering_attributes>value.devices))
      || (Object.hasOwn(value, 'device_replacements') && (!Number.isSafeInteger(value.device_replacements) || value.device_replacements < 0 || value.device_replacements > Math.max(0, value.devices - 1)))
      || (Object.hasOwn(value, 'unattended_plan_ac_targets') && (!Object.hasOwn(value, 'unattended_plan_options')
        || !Number.isSafeInteger(value.unattended_plan_ac_targets)
        || value.unattended_plan_ac_targets < 0 || value.unattended_plan_ac_targets > Math.min(64, value.devices)
        || (value.unattended_plan_options === 0 && value.unattended_plan_ac_targets !== 0)))
      || (Object.hasOwn(value, 'unattended_plan_switch_targets') && (!Object.hasOwn(value, 'unattended_plan_options')
        || !Number.isSafeInteger(value.unattended_plan_switch_targets)
        || value.unattended_plan_switch_targets < 0
        || value.unattended_plan_switch_targets > Math.min(4, 2 * value.devices, 2 * value.management_addresses)
        || (value.unattended_plan_options === 0 && value.unattended_plan_switch_targets !== 0)))
      || (Object.hasOwn(value, 'fit_ap_assignment_periods') && (!Number.isSafeInteger(value.fit_ap_assignment_periods)
        || value.fit_ap_assignment_periods < 1 || value.fit_ap_assignment_periods > value.fit_ap_ac))
      || (Object.hasOwn(value, 'fit_ap_segment_assignment_periods') && (!Number.isSafeInteger(value.fit_ap_segment_assignment_periods)
        || value.fit_ap_segment_assignment_periods < 1 || value.devices < 1 || value.rail_segments < 1))
      || (Object.hasOwn(value, 'management_address_periods') && (!Number.isSafeInteger(value.management_address_periods)
        || value.management_address_periods < 2 || value.management_address_periods > value.management_addresses))
      || (Object.hasOwn(value, 'fit_ap_point_metadata') && (!Number.isSafeInteger(value.fit_ap_point_metadata)
        || value.fit_ap_point_metadata < 1 || value.fit_ap_point_metadata > value.devices))
      || (value.snapshot_schema >= 19 && (!Number.isSafeInteger(value.fit_ap_station_overrides)
        || value.fit_ap_station_overrides < 0 || value.fit_ap_station_overrides > value.fit_ap_point_metadata
        || (value.fit_ap_station_overrides > 0 && value.organizations === 0)))
      || (value.snapshot_schema === 20 && (!Number.isSafeInteger(value.fit_ap_point_directions)
        || value.fit_ap_point_directions < 0 || value.fit_ap_point_directions > value.fit_ap_point_metadata))
      || (Object.hasOwn(value, 'vehicle_device_address_assignments') && (!Number.isSafeInteger(value.vehicle_device_address_assignments) || value.vehicle_device_address_assignments < 0))
      || counts.reduce((sum, key) => sum + value[key], (value.device_metadata ?? 0) + (value.organization_retirements ?? 0) + (value.unattended_plan_options ?? 0) + (value.unattended_plan_targets ?? 0) + (value.unattended_plan_ac_targets ?? 0) + (value.unattended_plan_switch_targets ?? 0) + (value.device_engineering_attributes ?? 0) + (value.device_replacements ?? 0) + (value.vehicle_device_address_assignments ?? 0) + (value.fit_ap_assignment_periods ?? 0) + (value.fit_ap_segment_assignment_periods ?? 0) + (value.management_address_periods ?? 0) + (value.fit_ap_point_metadata ?? 0)) > 50000) {
    throw new Error('Invalid approved Static import preview')
  }
  return Object.freeze({ ...value })
}

/** Only the main-owned native confirmation can invoke the preapproved action. */
export async function runStaticCatalogImport({ owned, isCurrent, confirm }) {
  const { importSiteId, importPreview, importStaticSnapshot } = owned
  if (!importSiteId || !importPreview || !importStaticSnapshot || !isCurrent()) return 'unavailable'
  let preview
  try { preview = validateStaticImportPreview(importPreview, importSiteId) }
  catch { return 'unavailable' }
  if (!await confirm(preview)) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  try { return normalizeStaticImportResult(await importStaticSnapshot()) }
  catch { return 'unconfirmed' }
}

/** Native chooser → backend exact preview → explicit confirmation → one-use apply. */
export async function runSelectedStaticImport({ owned, isCurrent, choose, confirm }) {
  if (!owned.previewSelectedStatic || !owned.importSelectedStatic || !isCurrent()) return 'unavailable'
  const selected = await choose()
  if (selected.canceled || selected.filePaths?.length !== 1) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  const path = selected.filePaths[0]
  if (typeof path !== 'string' || !/^[A-Za-z]:\\/.test(path) || path.includes('\0') || path.split('\\').includes('..')) return 'failed'
  const reviewed = await owned.previewSelectedStatic(path)
  if (typeof reviewed === 'string') return normalizeStaticImportResult(reviewed)
  let preview
  try {
    if (!reviewed || !/^[0-9a-f]{32}$/.test(reviewed.previewId)) return 'failed'
    preview = validateStaticImportPreview(reviewed.preview, reviewed.preview.site_id)
    if (owned.siteChoices.includes(preview.site_id)) return 'exists'
  } catch { return 'failed' }
  if (!isCurrent()) return 'unavailable'
  if (!await confirm(preview)) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  try { return normalizeStaticImportResult(await owned.importSelectedStatic(reviewed.previewId)) }
  catch { return 'unconfirmed' }
}
