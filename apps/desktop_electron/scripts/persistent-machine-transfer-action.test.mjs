import assert from 'node:assert/strict'
import test from 'node:test'
import { runMachineTransferExport, runMachineTransferImport } from './persistent-machine-transfer-action.mjs'

const owned = {
  siteId: '501', machineTransferDirectory: 'D:\\exchange',
  exportMachineTransfer: async name => `exported:${name}`,
  importMachineTransfer: async name => `imported:${name}`,
}

test('machine export stays in the approved directory', async () => {
  const calls = []
  const result = await runMachineTransferExport({
    owned, isCurrent: () => true,
    choose: async suggested => { calls.push(suggested); return { canceled: false, filePath: 'D:\\exchange\\return.zip' } },
  })
  assert.equal(result, 'exported:return.zip')
  assert.deepEqual(calls, ['D:\\exchange\\NetConsole-V2-Machine-501.zip'])
  assert.equal(await runMachineTransferExport({
    owned, isCurrent: () => true,
    choose: async () => ({ canceled: false, filePath: 'D:\\other\\return.zip' }),
  }), 'outside')
})

test('machine import confirms only a basename from the approved directory', async () => {
  let confirmed
  assert.equal(await runMachineTransferImport({
    owned, isCurrent: () => true,
    choose: async options => {
      assert.equal(options.defaultPath, 'D:\\exchange')
      return { canceled: false, filePaths: ['D:\\exchange\\slave-return.zip'] }
    },
    confirm: async name => { confirmed = name; return true },
  }), 'imported:slave-return.zip')
  assert.equal(confirmed, 'slave-return.zip')
})
