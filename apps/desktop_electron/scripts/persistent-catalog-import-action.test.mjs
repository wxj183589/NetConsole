import assert from 'node:assert/strict'
import { test } from 'node:test'
import { normalizeStaticImportResult, runSelectedStaticImport, runStaticCatalogImport, validateStaticImportPreview } from './persistent-catalog-import-action.mjs'

const summary = {
  site_id: '9007199254740993', display_name: '合成新线路', filename: 'NetConsole V2.json', snapshot_schema: 4,
  snapshot_sha256: 'a'.repeat(64), has_syslog_settings: true, organizations: 38, devices: 800,
  management_addresses: 200, ports: 1076, fit_ap_ac: 683, rail_segments: 7, fit_ap_segments: 14, vehicles: 20,
}

test('Static scope import preserves earlier schema checks and requires both exact operating counts', () => {
  const scoped = {...summary, snapshot_schema: 21, base_snapshot_schema: 4,
    vehicle_operating_stations: 8, vehicle_operating_segments: 9}
  assert.deepEqual(validateStaticImportPreview(scoped, summary.site_id), scoped)
  const direction = {...scoped, base_snapshot_schema: 20,
    fit_ap_point_metadata: 2, fit_ap_station_overrides: 1, fit_ap_point_directions: 0}
  assert.deepEqual(validateStaticImportPreview(direction, summary.site_id), direction)
  const {vehicle_operating_stations, ...missingStations} = scoped
  const {fit_ap_point_directions, ...missingDirection} = direction
  for (const invalid of [missingStations, missingDirection, {...scoped, base_snapshot_schema: 21},
    {...scoped, vehicle_operating_segments: -1}, {...scoped, vehicle_operating_segments: 141},
    {...scoped, rail_segments: 0}, {...scoped, vehicles: 0}, {...scoped, base_snapshot_schema: 3}]) {
    assert.throws(() => validateStaticImportPreview(invalid, summary.site_id), /Invalid approved/)
  }
})

test('Static preview preserves exact organization and FIT-AP controller history counts', () => {
  const organization = {...summary, snapshot_schema: 22, base_snapshot_schema: 4, device_organization_periods: 4}
  const controllers = {...summary, snapshot_schema: 23, base_snapshot_schema: 14,
    fit_ap_assignment_periods: 1, fit_ap_controller_transitions: 2}
  const together = {...controllers, device_organization_periods: 4,
    vehicle_operating_stations: 8, vehicle_operating_segments: 9}
  for (const valid of [organization, controllers, together]) {
    assert.deepEqual(validateStaticImportPreview(valid, summary.site_id), valid)
  }
  const {fit_ap_controller_transitions: _transitions, ...missingTransitions} = controllers
  for (const invalid of [missingTransitions, {...organization, device_organization_periods: 0},
    {...organization, fit_ap_controller_transitions: 1}, {...controllers, fit_ap_controller_transitions: 0},
    {...controllers, fit_ap_ac: 0}, {...controllers, fit_ap_controller_transitions: 49000},
    {...controllers, device_organization_periods: undefined}, {...controllers, vehicle_operating_stations: 1}]) {
    assert.throws(() => validateStaticImportPreview(invalid, summary.site_id), /Invalid approved/)
  }
})

test('Static preview requires verified FIT-AP MAC periods for schema 25', () => {
  const mac = {...summary, snapshot_schema: 25, base_snapshot_schema: 4, fit_ap_mac_periods: 4}
  const dedicated = {...mac, base_snapshot_schema: 7, unattended_plan_options: 1, unattended_plan_targets: 0, unattended_plan_dedicated_targets: 1}
  for (const valid of [mac, dedicated]) {
    assert.deepEqual(validateStaticImportPreview(valid, summary.site_id), valid)
  }
  for (const invalid of [{...mac, fit_ap_mac_periods: 0}, {...mac, fit_ap_mac_periods: undefined},
    {...mac, fit_ap_mac_periods: 50000}, {...mac, fit_ap_ac: 0}, {...mac, snapshot_schema: 24}]) {
    assert.throws(() => validateStaticImportPreview(invalid, summary.site_id), /Invalid approved/)
  }
})

test('Static schema 29 confirms the exact standalone MR radio plan count', () => {
  const radio = {...summary, snapshot_schema:29, base_snapshot_schema:7, unattended_plan_options:1,
    unattended_plan_targets:0, unattended_plan_radio_targets:1}
  const {unattended_plan_radio_targets, ...missingRadio} = radio
  for (const valid of [radio, {...radio, unattended_plan_options:0, unattended_plan_radio_targets:0},
    {...radio, fit_ap_mac_periods:4, unattended_plan_dedicated_targets:0}]) {
    assert.deepEqual(validateStaticImportPreview(valid, summary.site_id), valid)
  }
  for (const invalid of [missingRadio, {...radio, snapshot_schema:24, unattended_plan_dedicated_targets:0},
    {...radio, unattended_plan_options:0}, {...radio, unattended_plan_dedicated_targets:1},
    {...radio, unattended_plan_targets:1}, {...radio, unattended_plan_radio_targets:2}]) {
    assert.throws(() => validateStaticImportPreview(invalid, summary.site_id), /Invalid approved/)
  }
})

test('native confirmation receives exact verified preview; cancel and stale cannot write', async () => {
  const seen = []
  const owned = { importSiteId: summary.site_id, importPreview: summary, importStaticSnapshot: async (...args) => {
    seen.push(args)
    return 'imported'
  } }
  let current = true
  assert.equal(await runStaticCatalogImport({
    owned, isCurrent: () => current, confirm: async () => false,
  }), 'cancelled')
  assert.equal(await runStaticCatalogImport({
    owned, isCurrent: () => current, confirm: async () => { current = false; return true },
  }), 'unavailable')
  assert.deepEqual(seen, [])
  current = true
  assert.equal(await runStaticCatalogImport({
    owned, isCurrent: () => current, confirm: async preview => {
      assert.deepEqual(preview, summary)
      assert.ok(Object.isFrozen(preview))
      return true
    },
  }), 'imported')
  assert.deepEqual(seen, [[]])
})

test('absent, mismatched, injected or altered summaries never offer an import operation', async () => {
  for (const bad of [undefined, {...summary, site_id:'2'}, {...summary, filename:'../Static.json'},
    {...summary, snapshot_sha256:'wrong'}, {...summary, devices:50001}, {...summary, path:'private'},
    {...summary, display_name:'unsafe\u202Ename'}, {...summary, snapshot_schema:3}]) {
    assert.throws(() => validateStaticImportPreview(bad, summary.site_id), /Invalid/)
    assert.equal(await runStaticCatalogImport({
      owned: {importSiteId:summary.site_id, importPreview:bad, importStaticSnapshot:async () => assert.fail('unsafe import')},
      isCurrent: () => true, confirm: async () => assert.fail('unverified confirmation'),
    }), 'unavailable')
  }
})

test('transport failure after an approved action is unconfirmed, not an invitation to retry', async () => {
  assert.equal(await runStaticCatalogImport({
    owned: {importSiteId:summary.site_id, importPreview:summary, importStaticSnapshot:async () => {throw new Error('lost response')}},
    isCurrent: () => true, confirm: async () => true,
  }), 'unconfirmed')
})

test('does not promote an untyped child result into a successful import', async () => {
  assert.equal(normalizeStaticImportResult('imported'), 'imported')
  assert.equal(normalizeStaticImportResult('exists'), 'exists')
  assert.equal(normalizeStaticImportResult({status: 'imported'}), 'unconfirmed')
  assert.equal(await runStaticCatalogImport({
    owned: {importSiteId:summary.site_id, importPreview:summary, importStaticSnapshot:async () => ({status:'imported'})},
    isCurrent: () => true, confirm: async () => true,
  }), 'unconfirmed')
})

test('ordinary chooser preview requires exact confirmation and current session; sends only one-use token', async () => {
  const calls = []
  const path = 'D:\\Downloads\\Static.json'
  const previewId = 'b'.repeat(32)
  const owned = { siteChoices: ['1'], previewSelectedStatic: async selected => {
    calls.push(selected); return { previewId, preview: summary }
  }, importSelectedStatic: async token => { calls.push(token); return 'imported' } }
  const choose = async () => ({ canceled: false, filePaths: [path] })
  assert.equal(await runSelectedStaticImport({ owned, choose, isCurrent: () => true, confirm: async () => false }), 'cancelled')
  assert.deepEqual(calls, [path])
  assert.equal(await runSelectedStaticImport({ owned, choose, isCurrent: () => true, confirm: async preview => {
    assert.deepEqual(preview, summary); return true
  } }), 'imported')
  assert.deepEqual(calls, [path, path, previewId])
  let current = true
  assert.equal(await runSelectedStaticImport({ owned, choose, isCurrent: () => current,
    confirm: async () => { current = false; return true } }), 'unavailable')
  assert.deepEqual(calls, [path, path, previewId, path])
})

test('schema-5 full Static preview explicitly counts confirmed device metadata; legacy preview stays exact',()=>{
  const complete={...summary,snapshot_schema:5,device_metadata:3}
  assert.equal(validateStaticImportPreview(complete,summary.site_id).device_metadata,3)
  assert.throws(()=>validateStaticImportPreview({...summary,snapshot_schema:5},summary.site_id))
  assert.throws(()=>validateStaticImportPreview({...complete,device_metadata:complete.devices+1},summary.site_id))
  assert.throws(()=>validateStaticImportPreview({...summary,device_metadata:3},summary.site_id))
  assert.equal(validateStaticImportPreview(summary,summary.site_id).snapshot_schema,4)
})

test('schema-6 full Static preview explicitly retains organization retirement count and exact fields',()=>{
  const complete={...summary,snapshot_schema:6,device_metadata:2,organization_retirements:1}
  assert.equal(validateStaticImportPreview(complete,summary.site_id).organization_retirements,1)
  assert.throws(()=>validateStaticImportPreview({...complete,organization_retirements:summary.organizations+1},summary.site_id))
  const {organization_retirements,...missing}=complete
  assert.throws(()=>validateStaticImportPreview(missing,summary.site_id))
  assert.throws(()=>validateStaticImportPreview({...complete,snapshot_schema:5},summary.site_id))
})

test('schema-7 exact native plan preview retains optional prior extensions and safe Chinese filename',()=>{
  const plan={...summary,snapshot_schema:7,filename:'杭州9号线-无人值守.json',unattended_plan_options:1,unattended_plan_targets:128}
  for(const valid of [plan,{...plan,device_metadata:2},{...plan,device_metadata:2,organization_retirements:1},
    {...plan,unattended_plan_targets:0},{...plan,unattended_plan_targets:0,unattended_plan_options:0}]){
    assert.deepEqual(validateStaticImportPreview(valid,summary.site_id),valid)
  }
  for(const bad of [{...plan,unattended_plan_targets:129},{...plan,unattended_plan_options:0},
    {...plan,organization_retirements:1},{...plan,filename:'../杭州.json'},
    {...plan,filename:'CON.json'},{...plan,filename:'杭州.json '},{...plan,filename:'杭州:foo.json'}]){
    assert.throws(()=>validateStaticImportPreview(bad,summary.site_id),/Invalid/)
  }
})

test('schema-8 full Static preview requires bounded device engineering attributes',()=>{
  const complete={...summary,snapshot_schema:8,device_metadata:2,organization_retirements:1,device_engineering_attributes:2}
  assert.equal(validateStaticImportPreview(complete,summary.site_id).device_engineering_attributes,2)
  assert.throws(()=>validateStaticImportPreview({...complete,device_engineering_attributes:summary.devices+1},summary.site_id))
  const {device_engineering_attributes,...missing}=complete
  assert.throws(()=>validateStaticImportPreview(missing,summary.site_id))
  assert.throws(()=>validateStaticImportPreview({...complete,snapshot_schema:7},summary.site_id))
})

test('schema-9 preview preserves vehicle assignments and earlier optional Static extensions only', () => {
  const preview = { ...summary, snapshot_schema: 9, vehicle_device_address_assignments: 1 }
  const extended = { ...preview, device_metadata: 2, organization_retirements: 1,
    device_engineering_attributes: 1, unattended_plan_options: 1, unattended_plan_targets: 0 }
  for (const valid of [preview, extended, { ...preview, vehicle_device_address_assignments: 0 }]) {
    assert.deepEqual(validateStaticImportPreview(valid, summary.site_id), valid)
  }
  const { vehicle_device_address_assignments, ...missing } = preview
  for (const bad of [missing, { ...preview, vehicle_device_address_assignments: -1 },
    { ...preview, vehicle_device_address_assignments: 1.5 }, { ...preview, vehicle_device_address_assignments: 50000 },
    { ...preview, site_id: '2' }, { ...preview, path: 'unapproved' }, { ...preview, unattended_plan_targets: 1 },
    { ...preview, unattended_plan_options: 1 }, { ...preview, organization_retirements: 1 },
    { ...preview, unattended_plan_mesh_targets: 1 }, { ...preview, device_engineering_reasons: 1 },
    { ...preview, snapshot_schema: 10 }, { ...preview, snapshot_schema: 11 }]) {
    assert.throws(() => validateStaticImportPreview(bad, summary.site_id), /Invalid/)
  }
})

test('schema-12 Static preview preserves the exact replacement count', () => {
  const { device_replacements, ...missing } = { ...summary, snapshot_schema: 12, device_replacements: 2 }
  const full = { ...missing, device_replacements, vehicle_device_address_assignments: 2 }
  assert.deepEqual(validateStaticImportPreview(full, summary.site_id), full)
  assert.throws(() => validateStaticImportPreview(missing, summary.site_id), /Invalid/)
  assert.throws(() => validateStaticImportPreview({ ...full, device_replacements: summary.devices }, summary.site_id), /Invalid/)
})


test('schema-13 Static preview reports exact AC resource counts and prior extensions', () => {
  const preview = {...summary, snapshot_schema:13, devices:4, unattended_plan_options:1,
    unattended_plan_targets:0, unattended_plan_ac_targets:2, device_replacements:1}
  assert.deepEqual(validateStaticImportPreview(preview, summary.site_id), preview)
  const {unattended_plan_ac_targets, ...missing} = preview
  for (const bad of [missing, {...preview, unattended_plan_ac_targets:5},
    {...preview, unattended_plan_ac_targets:-1}, {...preview, unattended_plan_options:0},
    {...preview, snapshot_schema:12}]) {
    assert.throws(() => validateStaticImportPreview(bad, summary.site_id))
  }
})

test('schema-14 Static preview validates assignment periods before confirmed selected import', async () => {
  const previewId = 'b'.repeat(32)
  const preview = { ...summary, snapshot_schema: 14, fit_ap_assignment_periods: 1,
    device_metadata: 1, organization_retirements: 1 }
  const withPlan = { ...preview, unattended_plan_options: 1, unattended_plan_targets: 0,
    unattended_plan_ac_targets: 1 }
  assert.deepEqual(validateStaticImportPreview(withPlan, summary.site_id), withPlan)
  const { fit_ap_assignment_periods, ...missing } = preview
  for (const bad of [missing, { ...preview, fit_ap_assignment_periods: 0 },
    { ...preview, fit_ap_assignment_periods: preview.fit_ap_ac + 1 },
    { ...preview, unattended_plan_ac_targets: 0 }]) {
    assert.throws(() => validateStaticImportPreview(bad, summary.site_id), /Invalid/)
  }
  assert.equal(await runSelectedStaticImport({
    owned: { siteChoices: ['1'], previewSelectedStatic: async () => ({ previewId, preview }),
      importSelectedStatic: async id => { assert.equal(id, previewId); return 'imported' } },
    choose: async () => ({ canceled: false, filePaths: ['C:\\Fixture\\Static.json'] }),
    isCurrent: () => true,
    confirm: async value => { assert.deepEqual(value, preview); return true },
  }), 'imported')
})


test('schema-15 Static confirmation preserves bounded switch, AC and FIT-AP period counts', async () => {
  const preview = {...summary, snapshot_schema:15, unattended_plan_options:1, unattended_plan_targets:0,
    unattended_plan_switch_targets:4, unattended_plan_ac_targets:2, fit_ap_assignment_periods:1}
  assert.equal(await runStaticCatalogImport({
    owned: { importSiteId: preview.site_id, importPreview: preview, importStaticSnapshot: async () => 'imported' },
    isCurrent: () => true,
    confirm: async confirmed => { assert.deepEqual(confirmed, preview); return true },
  }), 'imported')
  const {unattended_plan_switch_targets, unattended_plan_ac_targets, fit_ap_assignment_periods, ...base} = preview
  assert.deepEqual(validateStaticImportPreview({...base, unattended_plan_switch_targets}, summary.site_id),
    {...base, unattended_plan_switch_targets})
  for (const bad of [base, {...preview, unattended_plan_switch_targets:5}, {...preview, unattended_plan_switch_targets:1.5},
    {...preview, management_addresses:1}, {...preview, unattended_plan_options:0},
    {...preview, unattended_plan_ac_targets:-1}, {...preview, fit_ap_assignment_periods:0},
    {...preview, fit_ap_assignment_periods:preview.fit_ap_ac + 1}, {...preview, snapshot_schema:14}]) {
    assert.throws(() => validateStaticImportPreview(bad, summary.site_id), /Invalid/)
  }
})

test('schema-16 Static import confirms closed FIT-AP segment periods and optional complete extensions', async () => {
  const preview = { ...summary, snapshot_schema: 16, fit_ap_segments: 0, fit_ap_segment_assignment_periods: 19 }
  assert.deepEqual(validateStaticImportPreview(preview, summary.site_id), preview)
  const withPlan = { ...preview, unattended_plan_options: 1, unattended_plan_targets: 0,
    unattended_plan_switch_targets: 4, unattended_plan_ac_targets: 2, fit_ap_assignment_periods: 1 }
  assert.deepEqual(validateStaticImportPreview(withPlan, summary.site_id), withPlan)
  const { fit_ap_segment_assignment_periods, ...missing } = preview
  for (const bad of [missing, { ...preview, fit_ap_segment_assignment_periods: 0 },
    { ...preview, fit_ap_segment_assignment_periods: 1.5 }, { ...preview, fit_ap_segment_assignment_periods: 49000 },
    { ...preview, snapshot_schema: 15 }, { ...preview, unattended_plan_targets: 0 },
    { ...preview, unattended_plan_options: 1 }, { ...preview, unattended_plan_switch_targets: 0 },
    { ...preview, unattended_plan_ac_targets: 0 }, { ...withPlan, unattended_plan_switch_targets: 5 }]) {
    assert.throws(() => validateStaticImportPreview(bad, summary.site_id), /Invalid/)
  }
  const previewId = 'b'.repeat(32)
  assert.equal(await runSelectedStaticImport({
    owned: { siteChoices: ['1'], previewSelectedStatic: async () => ({ previewId, preview }),
      importSelectedStatic: async token => { assert.equal(token, previewId); return 'imported' } },
    isCurrent: () => true,
    choose: async () => ({ canceled: false, filePaths: ['D:\\Downloads\\Static.json'] }),
    confirm: async confirmed => { assert.deepEqual(confirmed, preview); return true },
  }), 'imported')
})

test('schemas 17 through 20 require exact bounded Static extension counts', async () => {
  const address = { ...summary, snapshot_schema: 17, management_address_periods: 2, fit_ap_segment_assignment_periods: 3 }
  const point = { ...summary, snapshot_schema: 18, fit_ap_point_metadata: 2 }
  const combined = { ...address, ...point, fit_ap_segment_assignment_periods: 3, management_address_periods: 2 }
  assert.deepEqual(validateStaticImportPreview(address, summary.site_id), address)
  assert.deepEqual(validateStaticImportPreview(point, summary.site_id), point)
  assert.deepEqual(validateStaticImportPreview(combined, summary.site_id), combined)
  const override = { ...combined, snapshot_schema: 19, fit_ap_station_overrides: 1 }
  const { fit_ap_station_overrides, ...missingOverride } = override
  const direction = { ...override, snapshot_schema: 20, fit_ap_point_directions: 1 }
  const { fit_ap_point_directions, ...missingDirection } = direction
  assert.deepEqual(validateStaticImportPreview(direction, summary.site_id), direction)
  assert.deepEqual(validateStaticImportPreview({ ...direction, fit_ap_point_directions: 0 }, summary.site_id),
    { ...direction, fit_ap_point_directions: 0 })
  assert.deepEqual(validateStaticImportPreview(override, summary.site_id), override)
  assert.deepEqual(validateStaticImportPreview({ ...override, fit_ap_station_overrides: 0 }, summary.site_id),
    { ...override, fit_ap_station_overrides: 0 })
  const { management_address_periods, ...noAddress } = address
  const { fit_ap_point_metadata, ...noPoint } = combined
  for (const invalid of [noAddress, noPoint, { ...address, management_address_periods: 1 },
    { ...address, management_address_periods: summary.management_addresses + 1 },
    { ...combined, fit_ap_point_metadata: 0 }, { ...combined, fit_ap_point_metadata: 1.5 },
    { ...combined, fit_ap_point_metadata: summary.devices + 1 },
    { ...point, fit_ap_segment_assignment_periods: 0 }, { ...combined, snapshot_schema: 16 },
    missingOverride, { ...override, fit_ap_station_overrides: -1 }, { ...override, fit_ap_station_overrides: 3 },
    { ...override, fit_ap_station_overrides: 0.5 }, { ...override, snapshot_schema: 18 },
    missingDirection, { ...direction, fit_ap_point_directions: -1 }, { ...direction, fit_ap_point_directions: 3 },
    { ...direction, fit_ap_point_directions: 0.5 }, { ...direction, snapshot_schema: 19 }]) {
    assert.throws(() => validateStaticImportPreview(invalid, summary.site_id), /Invalid/)
  }
  const previewId = 'c'.repeat(32)
  for (const preview of [address, combined, override, direction]) {
    assert.equal(await runSelectedStaticImport({
      owned: { siteChoices: ['1'], previewSelectedStatic: async () => ({ previewId, preview }),
        importSelectedStatic: async token => { assert.equal(token, previewId); return 'imported' } },
      isCurrent: () => true,
      choose: async () => ({ canceled: false, filePaths: ['D:\\Downloads\\Static.json'] }),
      confirm: async confirmed => { assert.deepEqual(confirmed, preview); return true },
    }), 'imported')
  }
})
