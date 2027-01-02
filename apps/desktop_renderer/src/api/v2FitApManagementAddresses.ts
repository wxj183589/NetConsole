import { apiRequest } from './client'
import { integerQuickPingIdText as id, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'
import type { FitApCatalogScope } from './v2FitApCatalog'
export interface FitApManagementAddresses {
 site_id:IntegerWireId; launch_id:string; entity_kind:'FIT_AP'; ac_id:IntegerWireId; fit_ap_id:IntegerWireId
 items:{entity_kind:'FIT_AP';address_id:IntegerWireId;role:'PRIMARY'|'BACKUP';address:string}[]
}
export async function getFitApManagementAddresses(requested:FitApCatalogScope, fitApId:string, signal:AbortSignal):Promise<FitApManagementAddresses>{
 const scope={...requested}
 if(![scope.siteId,scope.acId,fitApId].every(value=>typeof value==='string'&&validIntegerId(value))||!/^[a-f0-9]{32}$/.test(scope.launchId))throw Error('FIT-AP 管理地址范围无效')
 const query=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
 const page=await apiRequest<FitApManagementAddresses>(
  `/api/v2/integer/catalog/acs/${scope.acId}/fit-aps/${fitApId}/management-addresses?${query}`,{signal,coalesce:false})
 signal.throwIfAborted()
 if(!page||page.entity_kind!=='FIT_AP'||id(page.site_id)!==scope.siteId||page.launch_id!==scope.launchId||id(page.ac_id)!==scope.acId||id(page.fit_ap_id)!==fitApId||'device_id' in page||!Array.isArray(page.items)||page.items.length>2)throw Error('FIT-AP 管理地址响应范围无效')
 const roles=new Set<string>(),ids=new Set<string>()
 for(const row of page.items){
  const addressId=id(row.address_id)
  if(row.entity_kind!=='FIT_AP'||!addressId||ids.has(addressId)||!['PRIMARY','BACKUP'].includes(row.role)||roles.has(row.role)||typeof row.address!=='string'||!row.address.length||row.address.length>45||!/^[0-9a-fA-F:.]+$/.test(row.address)||'device_id' in row)throw Error('FIT-AP 管理地址记录无效')
  roles.add(row.role);ids.add(addressId)
 }
 return page
}
