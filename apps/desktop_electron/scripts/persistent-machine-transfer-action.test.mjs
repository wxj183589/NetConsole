import assert from 'node:assert/strict'
import test from 'node:test'
import { runMachineReturnExport, runMachineTransferExport, runMachineTransferImport } from './persistent-machine-transfer-action.mjs'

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

test('return history requires a separate approved capability and explicit confirmation', async () => {
  const calls = []
  const choose = async () => ({ canceled: false, filePath: 'D:\\exchange\\return.zip' })
  const confirm = async () => { calls.push('confirm'); return true }
  assert.equal(await runMachineReturnExport({ owned, isCurrent: () => true, choose, confirm }), 'unavailable')
  assert.deepEqual(calls, [])
  const returning = { ...owned, exportMachineReturn: async name => { calls.push(name); return 'saved' } }
  assert.equal(await runMachineReturnExport({ owned: returning, isCurrent: () => true, choose,
    confirm: async () => false }), 'cancelled')
  assert.deepEqual(calls, [])
  assert.equal(await runMachineReturnExport({ owned: returning, isCurrent: () => true, choose, confirm }), 'saved')
  assert.deepEqual(calls, ['confirm', 'return.zip'])
  assert.equal(await runMachineReturnExport({ owned: returning, isCurrent: () => true, confirm,
    choose: async () => ({ canceled: false, filePath: 'D:\\other\\return.zip' }) }), 'outside')
  assert.deepEqual(calls, ['confirm', 'return.zip', 'confirm'])
})

test('LLDP requires its own independently announced native return action', async () => {
  const calls = []
  const choose = async suggested => {
    calls.push(suggested)
    return { canceled: false, filePath: 'D:\\exchange\\lldp.zip' }
  }
  const confirm = async () => true
  const base = { ...owned, exportMachineReturn: async () => assert.fail('base authority widened') }
  assert.equal(await runMachineReturnExport({ owned: base, isCurrent: () => true, choose, confirm, lldp: true }), 'unavailable')
  assert.deepEqual(calls, [])
  const lldp = { ...base, exportMachineLldpReturn: async name => { calls.push(name); return 'saved' } }
  assert.equal(await runMachineReturnExport({ owned: lldp, isCurrent: () => true, choose, confirm, lldp: true }), 'saved')
  assert.deepEqual(calls, ['D:\\exchange\\NetConsole-V2-LLDP-Return-501.zip', 'lldp.zip'])
})

test('optical return uses independent action, not prior LLDP grant', async () => {
  const calls = []
  const base = { siteId: '501', machineTransferDirectory: 'D:\\exchange',
    exportMachineLldpReturn: async () => { throw new Error('wrong authority') } }
  const choose = async suggested => { calls.push(suggested); return { canceled: false, filePath: 'D:\\exchange\\optical.zip' } }
  const confirm = async () => true
  assert.equal(await runMachineReturnExport({ owned: base, isCurrent: () => true, choose, confirm, optical: true }), 'unavailable')
  const owned = { ...base, exportMachineOpticalReturn: async name => { calls.push(name); return 'saved' } }
  assert.equal(await runMachineReturnExport({ owned, isCurrent: () => true, choose, confirm, optical: true, lldp: true }), 'unavailable')
  assert.equal(await runMachineReturnExport({ owned, isCurrent: () => true, choose, confirm, optical: true }), 'saved')
  assert.deepEqual(calls, ['D:\\exchange\\NetConsole-V2-Optical-Return-501.zip', 'optical.zip'])
})

test('runtime Heartbeat transfer uses explicit scope-specific actions and refuses stale dialogs', async () => {
  const calls = []
  const hb = { ...owned, exportMachineHeartbeatReturn: async name => { calls.push(name); return 'saved' },
    importMachineHeartbeatReturn: async name => { calls.push(name); return 'imported' } }
  const choose = async suggested => {
    assert.match(suggested, /Heartbeat-Return-501\.zip$/)
    return { canceled: false, filePath: 'D:\\exchange\\heartbeat.zip' }
  }
  const confirm = async () => true
  assert.equal(await runMachineReturnExport({ owned, isCurrent: () => true, choose, confirm, heartbeat: true }), 'unavailable')
  assert.equal(await runMachineReturnExport({ owned:hb, isCurrent: () => true, choose, confirm, heartbeat: true, optical:true }), 'unavailable')
  assert.equal(await runMachineReturnExport({ owned:hb, isCurrent: () => true, choose, confirm, heartbeat: true }), 'saved')
  const chooseImport = async () => ({ canceled:false,filePaths:['D:\\exchange\\heartbeat.zip'] })
  assert.equal(await runMachineTransferImport({ owned:hb,isCurrent:()=>true,choose:chooseImport,confirm:async()=>false,heartbeat:true }), 'cancelled')
  let current=true
  assert.equal(await runMachineTransferImport({ owned:hb,isCurrent:()=>current,choose:chooseImport,confirm:async()=>{current=false;return true},heartbeat:true }), 'unavailable')
  assert.equal(await runMachineTransferImport({ owned:hb,isCurrent:()=>true,choose:chooseImport,confirm,heartbeat:true }), 'imported')
  assert.deepEqual(calls,['heartbeat.zip','heartbeat.zip'])
})


test('Quick Ping return does not reuse Heartbeat permission or broaden import scope', async () => {
  const calls = []
  const hb = { ...owned, exportMachineHeartbeatReturn: async()=>assert.fail('wrong exporter'),
    importMachineHeartbeatReturn: async()=>assert.fail('wrong importer') }
  const choose = async suggested=>({canceled:false,filePath:'D:\\exchange\\quick.zip'})
  const select = async()=>({canceled:false,filePaths:['D:\\exchange\\quick.zip']})
  const confirm=async()=>true
  assert.equal(await runMachineReturnExport({owned:hb,isCurrent:()=>true,choose,confirm,quickPing:true}),'unavailable')
  const qp={...hb,exportMachineQuickPingReturn:async name=>{calls.push(name);return 'saved'},importMachineQuickPingReturn:async name=>{calls.push(name);return 'imported'}}
  assert.equal(await runMachineReturnExport({owned:qp,isCurrent:()=>true,choose,confirm,quickPing:true}),'saved')
  assert.equal(await runMachineTransferImport({owned:qp,isCurrent:()=>true,choose:select,confirm,quickPing:true,heartbeat:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned:qp,isCurrent:()=>true,choose:select,confirm,quickPing:true}),'imported')
  assert.deepEqual(calls,['quick.zip','quick.zip'])
})


test('Syslog return selects only the confirmed Syslog action', async () => {
  const calls=[]
  const qp={...owned, exportMachineQuickPingReturn:async()=>assert.fail('wrong exporter'),importMachineQuickPingReturn:async()=>assert.fail('wrong importer')}
  const choose=async()=>({canceled:false,filePath:'D:\\exchange\\syslog.zip'})
  const select=async()=>({canceled:false,filePaths:['D:\\exchange\\syslog.zip']})
  const confirm=async()=>true
  assert.equal(await runMachineReturnExport({owned:qp,isCurrent:()=>true,choose,confirm,syslog:true}),'unavailable')
  const logs={...qp,exportMachineSyslogReturn:async name=>{calls.push(name);return 'saved'},importMachineSyslogReturn:async name=>{calls.push(name);return 'imported'}}
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,syslog:true,quickPing:true}),'unavailable')
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,syslog:true}),'saved')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,syslog:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,confirm,syslog:true}),'imported')
  assert.deepEqual(calls,['syslog.zip','syslog.zip'])
})

test('MrMesh return selects only the confirmed MrMesh action', async () => {
  const calls=[]
  const qp={...owned, exportMachineQuickPingReturn:async()=>assert.fail('wrong exporter'),importMachineQuickPingReturn:async()=>assert.fail('wrong importer')}
  const choose=async()=>({canceled:false,filePath:'D:\\exchange\\mrMesh.zip'})
  const select=async()=>({canceled:false,filePaths:['D:\\exchange\\mrMesh.zip']})
  const confirm=async()=>true
  assert.equal(await runMachineReturnExport({owned:qp,isCurrent:()=>true,choose,confirm,mrMesh:true}),'unavailable')
  const logs={...qp,exportMachineMrMeshReturn:async name=>{calls.push(name);return 'saved'},importMachineMrMeshReturn:async name=>{calls.push(name);return 'imported'}}
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,mrMesh:true,quickPing:true}),'unavailable')
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,mrMesh:true}),'saved')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,mrMesh:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,confirm,mrMesh:true}),'imported')
  assert.deepEqual(calls,['mrMesh.zip','mrMesh.zip'])
})

test('AcMesh return selects only the confirmed AcMesh action', async () => {
  const calls=[]
  const qp={...owned, exportMachineQuickPingReturn:async()=>assert.fail('wrong exporter'),importMachineQuickPingReturn:async()=>assert.fail('wrong importer')}
  const choose=async()=>({canceled:false,filePath:'D:\\exchange\\acMesh.zip'})
  const select=async()=>({canceled:false,filePaths:['D:\\exchange\\acMesh.zip']})
  const confirm=async()=>true
  assert.equal(await runMachineReturnExport({owned:qp,isCurrent:()=>true,choose,confirm,acMesh:true}),'unavailable')
  const logs={...qp,exportMachineAcMeshReturn:async name=>{calls.push(name);return 'saved'},importMachineAcMeshReturn:async name=>{calls.push(name);return 'imported'}}
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,acMesh:true,quickPing:true}),'unavailable')
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,acMesh:true}),'saved')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,acMesh:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,confirm,acMesh:true}),'imported')
  assert.deepEqual(calls,['acMesh.zip','acMesh.zip'])
})

test('RuntimeLldp return selects only the confirmed RuntimeLldp action', async () => {
  const calls=[]
  const qp={...owned, exportMachineQuickPingReturn:async()=>assert.fail('wrong exporter'),importMachineQuickPingReturn:async()=>assert.fail('wrong importer')}
  const choose=async()=>({canceled:false,filePath:'D:\\exchange\\runtimeLldp.zip'})
  const select=async()=>({canceled:false,filePaths:['D:\\exchange\\runtimeLldp.zip']})
  const confirm=async()=>true
  assert.equal(await runMachineReturnExport({owned:qp,isCurrent:()=>true,choose,confirm,runtimeLldp:true}),'unavailable')
  const logs={...qp,exportMachineRuntimeLldpReturn:async name=>{calls.push(name);return 'saved'},importMachineRuntimeLldpReturn:async name=>{calls.push(name);return 'imported'}}
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,runtimeLldp:true,quickPing:true}),'unavailable')
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,runtimeLldp:true}),'saved')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,runtimeLldp:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,confirm,runtimeLldp:true}),'imported')
  assert.deepEqual(calls,['runtimeLldp.zip','runtimeLldp.zip'])
})

test('RuntimeOptical return selects only the confirmed RuntimeOptical action', async () => {
  const calls=[]
  const qp={...owned, exportMachineQuickPingReturn:async()=>assert.fail('wrong exporter'),importMachineQuickPingReturn:async()=>assert.fail('wrong importer')}
  const choose=async()=>({canceled:false,filePath:'D:\\exchange\\runtimeOptical.zip'})
  const select=async()=>({canceled:false,filePaths:['D:\\exchange\\runtimeOptical.zip']})
  const confirm=async()=>true
  assert.equal(await runMachineReturnExport({owned:qp,isCurrent:()=>true,choose,confirm,runtimeOptical:true}),'unavailable')
  const logs={...qp,exportMachineRuntimeOpticalReturn:async name=>{calls.push(name);return 'saved'},importMachineRuntimeOpticalReturn:async name=>{calls.push(name);return 'imported'}}
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,runtimeOptical:true,quickPing:true}),'unavailable')
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,runtimeOptical:true}),'saved')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,runtimeOptical:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,confirm,runtimeOptical:true}),'imported')
  assert.deepEqual(calls,['runtimeOptical.zip','runtimeOptical.zip'])
})

test('RuntimeBase return selects only the confirmed RuntimeBase action', async () => {
  const calls=[]
  const qp={...owned, exportMachineQuickPingReturn:async()=>assert.fail('wrong exporter'),importMachineQuickPingReturn:async()=>assert.fail('wrong importer')}
  const choose=async()=>({canceled:false,filePath:'D:\\exchange\\runtimeBase.zip'})
  const select=async()=>({canceled:false,filePaths:['D:\\exchange\\runtimeBase.zip']})
  const confirm=async()=>true
  assert.equal(await runMachineReturnExport({owned:qp,isCurrent:()=>true,choose,confirm,runtimeBase:true}),'unavailable')
  const logs={...qp,exportMachineRuntimeBaseReturn:async name=>{calls.push(name);return 'saved'},importMachineRuntimeBaseReturn:async name=>{calls.push(name);return 'imported'}}
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,runtimeBase:true,quickPing:true}),'unavailable')
  assert.equal(await runMachineReturnExport({owned:logs,isCurrent:()=>true,choose,confirm,runtimeBase:true}),'saved')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,runtimeBase:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned:logs,isCurrent:()=>true,choose:select,confirm,runtimeBase:true}),'imported')
  assert.deepEqual(calls,['runtimeBase.zip','runtimeBase.zip'])
})

test('MR switch-history transfer is independently selected and never falls back to MR snapshots', async()=>{
  const calls=[]
  const choose=async()=>({canceled:false,filePath:'D:\\exchange\\switch.zip'})
  const select=async()=>({canceled:false,filePaths:['D:\\exchange\\switch.zip']})
  const confirm=async()=>true
  const owned={siteId:'8',machineTransferDirectory:'D:\\exchange',
    exportMachineMrMeshReturn:async()=>{throw new Error('not the selected operation')},
    importMachineMrMeshReturn:async()=>{throw new Error('not the selected operation')}}
  assert.equal(await runMachineReturnExport({owned,isCurrent:()=>true,choose,confirm,mrSwitchHistory:true}),'unavailable')
  Object.assign(owned,{exportMachineMrSwitchHistoryReturn:async name=>{calls.push(name);return 'saved'},
    importMachineMrSwitchHistoryReturn:async name=>{calls.push(name);return 'imported'}})
  assert.equal(await runMachineReturnExport({owned,isCurrent:()=>true,choose,confirm,mrSwitchHistory:true,mrMesh:true}),'unavailable')
  assert.equal(await runMachineReturnExport({owned,isCurrent:()=>true,choose,confirm,mrSwitchHistory:true}),'saved')
  assert.equal(await runMachineTransferImport({owned,isCurrent:()=>true,choose:select,mrSwitchHistory:true}),'unavailable')
  assert.equal(await runMachineTransferImport({owned,isCurrent:()=>true,choose:select,confirm,mrSwitchHistory:true}),'imported')
  assert.deepEqual(calls,['switch.zip','switch.zip'])
})

test('native import notice names only the confirmed file, site and chosen business scope; no invented counts', async () => {
  const { runMachineTransferImportWithNotice } = await import('./persistent-machine-transfer-action.mjs')
  const calls = []
  const opts = {
    owned: { ...owned, importMachineRuntimeOpticalReturn: async name => {calls.push(name);return 'imported'} },
    isCurrent: () => true, choose: async () => ({canceled:false,filePaths:['D:\\exchange\\field-optical.zip']}),
    confirm: async () => true, runtimeOptical: true, siteLabel: '杭州9号线', operationLabel: 'FIT-AP 光衰',
  }
  const notice = await runMachineTransferImportWithNotice(opts)
  assert.deepEqual(calls,['field-optical.zip'])
  assert.equal(notice.type,'info')
  assert.match(notice.detail,/当前选定局点：杭州9号线/)
  assert.match(notice.detail,/所选导入入口：FIT-AP 光衰/)
  assert.match(notice.detail,/确认的文件：field-optical\.zip/)
  assert.match(notice.detail,/未区分首次导入与重复核对/)
  assert.match(notice.detail,/未报告记录数/)
  assert.doesNotMatch(notice.detail,/D:\\exchange/)
  assert.equal(await runMachineTransferImportWithNotice({...opts,confirm:async()=>false}),undefined)
  assert.deepEqual(calls,['field-optical.zip'])
  const multiple=await runMachineTransferImportWithNotice({...opts,choose:async()=>({canceled:false,filePaths:['D:\\exchange\\one.zip','D:\\exchange\\two.zip']})})
  assert.equal(multiple.type,'warning')
  assert.match(multiple.detail,/没有提交导入/)
  assert.doesNotMatch(multiple.detail,/确认的文件/)
  assert.deepEqual(calls,['field-optical.zip'])
})

test('native import notice retains exact original file on unknown result, not a false failure or success', async () => {
  const { runMachineTransferImportWithNotice } = await import('./persistent-machine-transfer-action.mjs')
  let current=true
  const opts={
    owned:{...owned,importMachineHeartbeatReturn:async()=>{throw Error('lost acknowledgement')}},
    isCurrent:()=>current,choose:async()=>({canceled:false,filePaths:['D:\\exchange\\heartbeat.zip']}),
    confirm:async()=>true,heartbeat:true,siteLabel:'杭州10号线',operationLabel:'Heartbeat',
  }
  const notice=await runMachineTransferImportWithNotice(opts)
  assert.equal(notice.type,'warning')
  assert.match(notice.message,/不能认定成功或失败/)
  assert.match(notice.detail,/确认的文件：heartbeat\.zip/)
  assert.match(notice.detail,/保留所选原始文件和现有检查点/)
  assert.match(notice.detail,/不要换包、修改原文件、删除检查点或盲目重试/)
  assert.equal(await runMachineTransferImportWithNotice({...opts,owned:{...opts.owned,importMachineHeartbeatReturn:async()=>{current=false;return 'imported'}}}),undefined)
})
