import { afterEach, expect, it, vi } from 'vitest'

const apiRequestMock=vi.hoisted(()=>vi.fn())
vi.mock('./client',()=>({apiRequest:apiRequestMock}))

import { readExactSwitchHistory, type PersistedTaskRow } from './v2PersistentTaskHistory'

const scope={siteId:'11',launchId:'a'.repeat(32)}
const row:PersistedTaskRow={
  task_id:'9007199254741031',session_id:'9007199254741032',operation:'SWITCH_PORT_INVENTORY',state:'COMPLETED',device_id:'9007199254741021',address_id:'9007199254741022',
  role:'PRIMARY',device_name:'SW-1',current_address:'192.0.2.1',admitted_at_ns:'100',completed_at_ns:'101',
  outcome:'OBSERVED',fact_count:1,raw_receipt_sha256:'b'.repeat(64),quick_ping_fact_evidence:null,
  first_probe_received_at:null,last_probe_received_at:null,
}
function response(items:Record<string,string|null>[]){return {
  site_id:scope.siteId,launch_id:scope.launchId,task_id:row.task_id,session_id:row.session_id,device_id:row.device_id,address_id:row.address_id,
  role:row.role,observed_at_ns:row.completed_at_ns,receipt_sha256:row.raw_receipt_sha256,
  captured_address:'192.0.2.1',vendor:'H3C',evidence:'NATIVE_RAW_REPARSED_COMMITTED_FACTS',items,
}}

afterEach(()=>apiRequestMock.mockReset())

it('accepts nullable fields in receipt-bound switch port history',async()=>{
  const result=response([{interface_name:'GE1/0/1',link_status:'UP',rx_power:null,neighbor_sysname:null}])
  apiRequestMock.mockResolvedValueOnce(result)
  await expect(readExactSwitchHistory(scope,row,new AbortController().signal)).resolves.toEqual(result)
})

it('rejects unrecognized or non-text switch port evidence fields',async()=>{
  apiRequestMock.mockResolvedValueOnce(response([{interface_name:'GE1/0/1',inferred_online:'yes'}]))
  await expect(readExactSwitchHistory(scope,row,new AbortController().signal)).rejects.toThrow('交换机历史 Facts 与所选任务不一致')
  apiRequestMock.mockResolvedValueOnce(response([{interface_name:'GE1/0/1',rx_power:2 as unknown as string}]))
  await expect(readExactSwitchHistory(scope,row,new AbortController().signal)).rejects.toThrow('交换机历史 Facts 与所选任务不一致')
})
