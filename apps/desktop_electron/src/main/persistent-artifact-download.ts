import type { BackendDownloadRequest } from '../shared/bridge'
import { validateBackendDownloadRequest, v2LocalMeshRawDownloadPath, v2LocalMeshReportDownloadPath, v2MrAcRawDownloadPath, v2SwitchHistoryReportDownloadPath, v2VehicleQualityExportPath } from '../shared/validation'
const paths=new Set([
  '/api/v2/integer/catalog/devices/batch-create/template',
  '/api/v2/integer/catalog/device-archive/export',
  '/api/v2/integer/catalog/rail-base-data/export',
  '/api/v2/integer/catalog/fit-ap-inventory/export',
  '/api/v2/integer/catalog/trackside-ap/export',
  '/api/v2/integer/catalog/switch-port-inventory/optical-history/export',
  '/api/v2/integer/catalog/ac-fit-ap-resources/export',
  '/api/v2/integer/unattended/history/export',
  '/api/v2/integer/history-index/wmesh-event-export',
  '/api/v2/integer/history-index/syslog-unassociated-export',
  '/api/v2/integer/history-index/mesh-observation-export',
  '/api/v2/integer/heartbeat/history',
  '/api/v2/integer/local-diagnostic/wireless-export',
])
export function validatePersistentArtifactRequest(value:unknown,scope:{siteId:string;launchId:string}):BackendDownloadRequest{
  if(!value||typeof value!=='object')
    throw new TypeError('Native V2 export requires an independent Save dialog')
  const request=validateBackendDownloadRequest(value)
  const quickPingRaw=/^\/api\/v2\/integer\/quick-ping\/history\/[1-9][0-9]{0,18}\/raw$/.test(request.apiPath)
  const syslogRaw=request.apiPath==='/api/v2/integer/syslog/history/raw'
  const syslogFactRaw=request.apiPath==='/api/v2/integer/history-index/syslog-facts'
  const localMeshReport=v2LocalMeshReportDownloadPath.test(request.apiPath)
  const localMeshRaw=v2LocalMeshRawDownloadPath.test(request.apiPath)
  const vehicleQualityExport=v2VehicleQualityExportPath.test(request.apiPath)
  const allowedKeys=['apiPath','query','suggestedName','filters']
  if(syslogFactRaw||localMeshReport||localMeshRaw||vehicleQualityExport)allowedKeys.push('expectedSizeBytes','expectedSha256')
  if(vehicleQualityExport)allowedKeys.push('destinationPath')
  if(Object.keys(value).some(key=>!allowedKeys.includes(key)))
    throw new TypeError('Native V2 export requires an independent Save dialog')
  if(!paths.has(request.apiPath)&&!/^\/api\/v2\/integer\/collection-history\/[1-9][0-9]{0,18}\/raw$/.test(request.apiPath)
    &&!/^\/api\/v2\/integer\/tasks\/history\/[1-9][0-9]{0,18}\/raw$/.test(request.apiPath)
    &&!quickPingRaw
    &&!syslogRaw
    &&!syslogFactRaw
    &&!localMeshReport
    &&!localMeshRaw
    &&!vehicleQualityExport
    &&!v2SwitchHistoryReportDownloadPath.test(request.apiPath)
    &&!v2MrAcRawDownloadPath.test(request.apiPath))
    throw new TypeError('Unapproved native V2 export route')
  const heartbeatRaw = request.apiPath === '/api/v2/integer/heartbeat/history'
  if(request.query?.site_id!==scope.siteId
    ||(heartbeatRaw||quickPingRaw ? request.query?.launch_id!==scope.launchId : request.query?.requested_launch_id!==scope.launchId))
    throw new TypeError('Native V2 export scope changed')
  if(syslogRaw){
    const query=request.query??{}
    const expectedKeys=['capture_launch_id','raw_sha256','raw_stream_id','requested_launch_id','run_id','segment_id','session_id','site_id']
    const keys=Object.keys(query).sort()
    if(keys.length!==expectedKeys.length||expectedKeys.some((key,index)=>keys[index]!==key)
      ||!/^\d+$/.test(query.run_id??'')||BigInt(query.run_id??'0')<=0n||BigInt(query.run_id??'0')>9223372036854775807n
      ||!/^\d+$/.test(query.session_id??'')||BigInt(query.session_id??'0')<=0n||BigInt(query.session_id??'0')>9223372036854775807n
      ||!/^\d+$/.test(query.raw_stream_id??'')||BigInt(query.raw_stream_id??'0')<=0n||BigInt(query.raw_stream_id??'0')>9223372036854775807n
      ||!/^\d+$/.test(query.segment_id??'')||BigInt(query.segment_id??'0')<=0n||BigInt(query.segment_id??'0')>9223372036854775807n
      ||!/^([a-f0-9]{32})$/.test(query.capture_launch_id??'')
      ||! /^[a-f0-9]{64}$/.test(query.raw_sha256??'')
      ||!request.suggestedName.toLowerCase().endsWith('.raw'))
      throw new TypeError('Syslog Raw requires exact sealed segment identity and digest')
  }
  if (heartbeatRaw && !request.suggestedName.toLowerCase().endsWith('.raw')) throw new TypeError('Heartbeat Raw requires .raw file')
  if(quickPingRaw){
    const query=request.query??{}
    const keys=Object.keys(query).sort()
    const required=['launch_id','probe_sequence','receipt_sha256','session_id','site_id']
    const expectedKeys=query.prior_launch_id===undefined?required:[...required,'prior_launch_id'].sort()
    if(keys.length!==expectedKeys.length||expectedKeys.some((key,index)=>keys[index]!==key)
      ||!/^\d+$/.test(query.session_id??'')||BigInt(query.session_id??'0')<=0n||BigInt(query.session_id??'0')>9223372036854775807n
      ||!['0','1','2'].includes(query.probe_sequence??'')||! /^[a-f0-9]{64}$/.test(query.receipt_sha256??'')
      ||query.prior_launch_id!==undefined&&(!/^[a-f0-9]{32}$/.test(query.prior_launch_id)||query.prior_launch_id===query.launch_id)
      ||!request.suggestedName.toLowerCase().endsWith('.raw'))
      throw new TypeError('Quick Ping Raw requires exact approved probe identity and receipt')
  }
  return request
}
