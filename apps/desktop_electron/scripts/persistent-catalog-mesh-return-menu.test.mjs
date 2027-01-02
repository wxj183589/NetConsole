import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const source = await readFile(new URL('../src/main/persistent-catalog-entry.ts', import.meta.url), 'utf8')
const start = source.indexOf("for (const kind of ['base', 'lldp', 'optical', 'mrMesh', 'acMesh'])")
const end = source.indexOf("  for (const kind of ['heartbeat','quickPing'", start)
const menuBlock = source.slice(start, end)

test('persistent catalog exposes approved MR/AC Mesh-Link return menu actions', () => {
  assert.ok(start >= 0)
  assert.ok(end > start)
  assert.match(menuBlock, /kind === 'mrMesh' \? owned\.exportMachineMrMeshReturn/)
  assert.match(menuBlock, /kind === 'acMesh' \? owned\.exportMachineAcMeshReturn/)
  assert.match(menuBlock, /mrMesh: kind === 'mrMesh'/)
  assert.match(menuBlock, /acMesh: kind === 'acMesh'/)
  assert.match(menuBlock, /导出 V2 MR Mesh-Link 回传包/)
  assert.match(menuBlock, /导出 V2 AC Mesh-Link 回传包/)
})

test('runtime Mesh menu is not duplicated when the approved catalog menu is available', () => {
  assert.match(source, /if \(\(mrMesh \|\| acMesh\) && surface === 'product' && owned\.machineTransferDirectory && owned\.exportMachineTransfer && owned\.importMachineTransfer\) continue/)
})
